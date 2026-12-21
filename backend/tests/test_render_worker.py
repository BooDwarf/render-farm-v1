import ast
import io
import os
import zipfile
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_render_provider, get_storage_provider
from app.core.config import Settings, get_settings
from app.core.security import generate_access_token, hash_token
from app.db.models import FrameStatus, JobStatus, RenderJob
from app.db.repositories import FrameRepository, JobRepository
from app.db.session import get_db_session
from app.main import create_app
from app.providers.render.base import RenderProvider, WorkerRenderPayload
from app.providers.render.local import build_sanitized_worker_env
from app.providers.storage.local import LocalStorageProvider
from app.services.job_service import JobService
from app.services.state_machine import transition_job
from worker.render_worker import (
    BlenderFrameRunResult,
    build_render_command,
    device_fallback_chain,
    execute_worker_payload,
)
from worker.watermark import create_watermarked_preview


class CapturingRenderProvider(RenderProvider):
    provider_name = "local"

    def __init__(self) -> None:
        self.submitted_payloads: list[WorkerRenderPayload] = []

    async def submit_render(self, payload: WorkerRenderPayload) -> str:
        self.submitted_payloads.append(payload)
        return f"mock-{len(self.submitted_payloads)}"


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        app_env="test",
        app_base_url="http://testserver",
        storage_provider="local",
        local_storage_dir=str(tmp_path / "storage"),
        secret_key="worker-test-secret-key-32-chars!!",
        blender_executable="blender",
        blender_cycles_device="OPTIX",
        preview_timeout_seconds=180,
        fixed_overhead_sec=20.0,
        budget_cap_multiplier=1.35,
    )


def _create_sample_png(path: Path, color: tuple[int, int, int] = (40, 120, 200)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (1920, 1080), color=color)
    img.save(path, format="PNG")
    return path


def test_worker_modules_never_import_app_db_or_cloud_sdks() -> None:
    """Enforce strict worker isolation via AST static inspection."""
    worker_dir = Path(__file__).resolve().parents[1] / "worker"
    forbidden_roots = {"app", "sqlalchemy", "boto3", "botocore", "asyncpg", "alembic"}

    for py_file in worker_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root not in forbidden_roots, f"{py_file.name} imports forbidden '{root}'"
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                assert root not in forbidden_roots, f"{py_file.name} imports forbidden '{root}'"


def test_sanitized_worker_env_strips_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    monkeypatch.setenv("SECRET_KEY", "super-secret")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "r2-master-secret")
    monkeypatch.setenv("MERCADOPAGO_ACCESS_TOKEN", "mp-secret")

    env = build_sanitized_worker_env()
    assert "DATABASE_URL" not in env
    assert "SECRET_KEY" not in env
    assert "R2_SECRET_ACCESS_KEY" not in env
    assert "MERCADOPAGO_ACCESS_TOKEN" not in env
    assert "PYTHONPATH" in env
    assert os.environ.get("DATABASE_URL") == "postgresql://secret"


def test_build_render_command_enforces_security_flags(tmp_path: Path) -> None:
    cmd = build_render_command(
        blender_executable=r"C:\Blender 5.3\blender.exe",
        blend_path=tmp_path / "input.blend",
        config_script_path=tmp_path / "configure_cycles.py",
        output_pattern=tmp_path / "frame_######",
        frame_number=10,
        device="OPTIX",
        output_format="PNG",
    )
    assert "--background" in cmd
    assert "--factory-startup" in cmd
    assert "--disable-autoexec" in cmd
    assert "--render-frame" in cmd
    assert "10" in cmd
    assert device_fallback_chain("OPTIX") == ["OPTIX", "CUDA", "CPU"]
    assert device_fallback_chain("CUDA") == ["CUDA", "CPU"]


def test_watermark_resizes_and_creates_jpeg_preview(tmp_path: Path) -> None:
    src = _create_sample_png(tmp_path / "frame_000001.png")
    dst = tmp_path / "preview_000001.jpg"
    create_watermarked_preview(src, dst, max_width=1280)

    assert dst.is_file()
    with Image.open(dst) as wm_img:
        assert wm_img.format == "JPEG"
        assert wm_img.size == (1280, 720)


async def _seed_inspected_job(
    db_session: AsyncSession,
    storage: LocalStorageProvider,
    *,
    frame_start: int = 1,
    frame_end: int = 5,
) -> tuple[RenderJob, str]:
    raw_token = generate_access_token()
    total_frames = frame_end - frame_start + 1
    job = RenderJob(
        customer_email="cliente@estudio.com.br",
        access_token_hash=hash_token(raw_token),
        status=JobStatus.INSPECTED.value,
        original_filename="animacao.blend",
        file_size_bytes=512,
        r2_input_key="jobs/seed/input.blend",
        frame_start=frame_start,
        frame_end=frame_end,
        inspection_json={
            "render_engine": "CYCLES",
            "frame_start": frame_start,
            "frame_end": frame_end,
            "frame_step": 1,
            "total_frames": total_frames,
            "effective_output_format": "PNG",
        },
    )
    db_session.add(job)
    await db_session.commit()

    blend_tmp = storage.resolve_safe_path("jobs/seed/input.blend")
    blend_tmp.parent.mkdir(parents=True, exist_ok=True)
    blend_tmp.write_bytes(b"BLENDER17-01v0503" + b"\x00" * 64)
    return job, raw_token


def test_preview_and_full_render_reuse_frames_and_gpu_fallback(tmp_path: Path) -> None:
    """Full sync TestClient integration testing preview -> reuse -> ZIP + OPTIX->CUDA fallback."""
    import asyncio

    settings = _make_settings(tmp_path)
    storage = LocalStorageProvider(settings)
    capturing_provider = CapturingRenderProvider()

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.db.base import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    async def _init_and_seed() -> tuple[Any, str]:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        async with session_factory() as session:
            job, token = await _seed_inspected_job(session, storage, frame_start=1, frame_end=5)
            return job.id, token

    job_id, access_token = asyncio.run(_init_and_seed())
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage
    app.dependency_overrides[get_render_provider] = lambda: capturing_provider

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db

    with TestClient(app) as client:
        # 1. Start preview via public API (frames 1..5 -> sample frames [1, 3, 5])
        prev_resp = client.post(
            f"/jobs/{job_id}/preview",
            headers={"X-Job-Token": access_token},
        )
        assert prev_resp.status_code == 202
        assert prev_resp.json()["sample_frames"] == [1, 3, 5]
        assert len(capturing_provider.submitted_payloads) == 1
        preview_payload = capturing_provider.submitted_payloads[0].to_dict()

        # Verify worker callback rejects unauthorized requests
        unauth_cb = client.post(
            f"/api/v1/internal/jobs/{job_id}/stage",
            json={"stage": "RENDERING"},
        )
        assert unauth_cb.status_code == 401
        bad_cb = client.post(
            f"/api/v1/internal/jobs/{job_id}/stage",
            json={"stage": "RENDERING"},
            headers={"Authorization": "Bearer wrong.token.sig"},
        )
        assert bad_cb.status_code == 403

        # 2. Execute isolated worker in preview mode:
        # Simulate OPTIX VRAM OOM on first attempt -> automatic fallback to CUDA!
        preview_calls: list[tuple[int, str]] = []

        def fake_preview_blender(
            cmd: list[str],
            _timeout: float,
            output_dir: Path,
            frame_number: int,
        ) -> BlenderFrameRunResult:
            device = cmd[cmd.index("--device") + 1]
            preview_calls.append((frame_number, device))
            if frame_number == 1 and device == "OPTIX":
                return BlenderFrameRunResult(
                    returncode=1,
                    stdout="",
                    stderr="CUDA_ERROR_OUT_OF_MEMORY in OptiX kernel",
                    wall_sec=0.5,
                    timed_out=False,
                    output_file=None,
                )
            out = _create_sample_png(output_dir / f"frame_{frame_number:06d}.png")
            stdout = (
                f"Fra:{frame_number} Mem:50M | Time:00:02.00 | Scene | Building BVH\n"
                f"Fra:{frame_number} Mem:50M | Time:00:12.00 | Scene | Finished\n"
                "Time: 00:12.30 (Saving: 00:00.30)\n"
            )
            return BlenderFrameRunResult(
                returncode=0,
                stdout=stdout,
                stderr="",
                wall_sec=12.5,
                timed_out=False,
                output_file=out,
            )

        preview_result = execute_worker_payload(
            preview_payload,
            http_client=client,
            blender_runner=fake_preview_blender,
        )
        assert preview_result["outcome"] == "COMPLETED"
        assert preview_result["device_used"] == "CUDA"
        # Frame 1 tried OPTIX -> fell back to CUDA; frames 3 & 5 went directly to CUDA!
        assert preview_calls == [(1, "OPTIX"), (1, "CUDA"), (3, "CUDA"), (5, "CUDA")]

        # 3. Verify job transitioned to AWAITING_PAYMENT with pure 10.0s/frame quote
        detail = client.get(f"/jobs/{job_id}", headers={"X-Job-Token": access_token}).json()
        assert detail["status"] == JobStatus.AWAITING_PAYMENT.value
        assert detail["pure_render_sec_per_frame"] == pytest.approx(10.0)
        assert detail["quoted_price_cents"] >= 490
        assert detail["max_budget_sec"] > 0

        rendered_samples = [
            f for f in detail["frames"] if f["status"] == FrameStatus.RENDERED.value
        ]
        assert [f["frame_number"] for f in rendered_samples] == [1, 3, 5]
        assert all(f["watermarked_url"] for f in rendered_samples)

        # 4. Simulate payment confirmation (AWAITING_PAYMENT -> PAID) and dispatch full render
        async def _mark_paid_and_dispatch() -> None:
            async with session_factory() as session:
                repo = JobRepository(session)
                job_row = await repo.get_by_id(job_id)
                assert job_row is not None
                transition_job(job_row, JobStatus.PAID)
                await session.commit()
                svc = JobService(
                    session=session,
                    storage=storage,
                    settings=settings,
                    render_provider=capturing_provider,
                )
                await svc.dispatch_full_render(job_row)

        asyncio.run(_mark_paid_and_dispatch())
        assert len(capturing_provider.submitted_payloads) == 2
        full_payload = capturing_provider.submitted_payloads[1].to_dict()

        # 5. Execute isolated worker in FULL mode -> must SKIP already-rendered frames [1, 3, 5]!
        full_rendered_by_blender: list[int] = []

        def fake_full_blender(
            _cmd: list[str],
            _timeout: float,
            output_dir: Path,
            frame_number: int,
        ) -> BlenderFrameRunResult:
            full_rendered_by_blender.append(frame_number)
            out = _create_sample_png(output_dir / f"frame_{frame_number:06d}.png")
            return BlenderFrameRunResult(
                returncode=0,
                stdout=f"Fra:{frame_number} Mem:50M | Time:00:09.00 | Scene | Finished\n",
                stderr="",
                wall_sec=9.0,
                timed_out=False,
                output_file=out,
            )

        full_result = execute_worker_payload(
            full_payload,
            http_client=client,
            blender_runner=fake_full_blender,
        )
        assert full_result["outcome"] == "COMPLETED"
        assert full_result["reused_frames"] == 3
        assert full_result["rendered_frames"] == 2
        # Blender ONLY rendered pending frames 2 and 4!
        assert full_rendered_by_blender == [2, 4]

        # 6. Verify job is DONE and output ZIP contains ALL 5 frames (reused + newly rendered)
        final_detail = client.get(f"/jobs/{job_id}", headers={"X-Job-Token": access_token}).json()
        assert final_detail["status"] == JobStatus.DONE.value
        assert final_detail["output_download_url"] is not None

        zip_resp = client.get(final_detail["output_download_url"])
        assert zip_resp.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
            names = sorted(zf.namelist())
            assert names == [
                "frame_000001.png",
                "frame_000002.png",
                "frame_000003.png",
                "frame_000004.png",
                "frame_000005.png",
            ]

    asyncio.run(engine.dispose())


def test_full_render_budget_cap_stops_with_overdraft_zero_and_preserves_frames(
    tmp_path: Path,
) -> None:
    """When max_budget_sec is exceeded, worker aborts immediately -> PAUSED_BUDGET_CAP."""
    import asyncio

    settings = _make_settings(tmp_path)
    storage = LocalStorageProvider(settings)
    capturing_provider = CapturingRenderProvider()

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.db.base import Base

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    async def _seed_paid_job() -> tuple[Any, str]:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        async with session_factory() as session:
            job, token = await _seed_inspected_job(session, storage, frame_start=1, frame_end=3)
            # Seed frames 1..3 as PENDING, set max_budget_sec, transition to PAID
            from app.db.models import JobFrame

            for fn in (1, 2, 3):
                session.add(
                    JobFrame(job_id=job.id, frame_number=fn, status=FrameStatus.PENDING.value)
                )
            job.max_budget_sec = 60.0
            job.quoted_price_cents = 1500
            transition_job(job, JobStatus.PREVIEWING)
            transition_job(job, JobStatus.AWAITING_PAYMENT)
            transition_job(job, JobStatus.PAID)
            await session.commit()

            svc = JobService(
                session=session,
                storage=storage,
                settings=settings,
                render_provider=capturing_provider,
            )
            await svc.dispatch_full_render(job)
            return job.id, token

    job_id, access_token = asyncio.run(_seed_paid_job())
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage
    app.dependency_overrides[get_render_provider] = lambda: capturing_provider

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db

    full_payload = capturing_provider.submitted_payloads[0].to_dict()

    with TestClient(app) as client:
        # Frame 1 succeeds; frame 2 hits timeout (budget cap); frame 3 must NEVER run
        attempted: list[int] = []

        def fake_budget_cap_blender(
            _cmd: list[str],
            _timeout: float,
            output_dir: Path,
            frame_number: int,
        ) -> BlenderFrameRunResult:
            attempted.append(frame_number)
            if frame_number == 1:
                out = _create_sample_png(output_dir / "frame_000001.png")
                return BlenderFrameRunResult(
                    returncode=0,
                    stdout="Time: 00:35.00\n",
                    stderr="",
                    wall_sec=35.0,
                    timed_out=False,
                    output_file=out,
                )
            return BlenderFrameRunResult(
                returncode=-9,
                stdout="",
                stderr="Killed on budget cap",
                wall_sec=25.0,
                timed_out=True,
                output_file=None,
            )

        res = execute_worker_payload(
            full_payload,
            http_client=client,
            blender_runner=fake_budget_cap_blender,
        )
        assert res["outcome"] == "PAUSED_BUDGET_CAP"
        assert attempted == [1, 2]

        detail = client.get(f"/jobs/{job_id}", headers={"X-Job-Token": access_token}).json()
        assert detail["status"] == JobStatus.PAUSED_BUDGET_CAP.value
        assert "overdraft = 0" in (detail["error_message"] or "")

        # Verify frame 1 was preserved in DB and storage
        async def _verify_preserved() -> None:
            async with session_factory() as session:
                frames = await FrameRepository(session).list_by_job(job_id)
                by_num = {f.frame_number: f for f in frames}
                assert by_num[1].status == FrameStatus.RENDERED.value
                assert by_num[1].r2_clean_key is not None
                assert await storage.get_object_size(by_num[1].r2_clean_key) is not None
                assert by_num[2].status == FrameStatus.PENDING.value
                assert by_num[3].status == FrameStatus.PENDING.value

        asyncio.run(_verify_preserved())

    asyncio.run(engine.dispose())
