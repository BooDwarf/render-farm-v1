from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_storage_provider
from app.core.config import Settings, get_settings
from app.core.security import generate_access_token, hash_token
from app.db.models import FrameStatus, JobFrame, JobStatus, RenderJob
from app.db.repositories import JobRepository
from app.db.session import get_db_session
from app.main import create_app
from app.providers.storage.local import LocalStorageProvider


def _cleanup_settings(tmp_path: Path) -> Settings:
    return Settings(
        app_env="test",
        storage_provider="local",
        local_storage_dir=str(tmp_path / "storage"),
        internal_cleanup_token="super-secret-cleanup-token",
    )


def _write_local_object(storage: LocalStorageProvider, key: str, data: bytes = b"payload") -> None:
    path = storage.resolve_safe_path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


async def test_cleanup_endpoint_purges_expired_jobs_and_preserves_active_ones(
    tmp_path: Path,
    db_session: AsyncSession,
) -> None:
    settings = _cleanup_settings(tmp_path)
    storage = LocalStorageProvider(settings)
    now = datetime.now(UTC)

    # 1. Expired DONE job (26h old)
    expired_done = RenderJob(
        customer_email="exp1@estudio.com.br",
        access_token_hash=hash_token(generate_access_token()),
        status=JobStatus.DONE.value,
        original_filename="antigo.blend",
        file_size_bytes=500,
        r2_input_key="jobs/exp1/input.blend",
        r2_output_key="jobs/exp1/output/render.zip",
        expires_at=now - timedelta(hours=2),
    )
    # 2. Expired stuck intermediate job (PREVIEWING > 24h)
    expired_stuck = RenderJob(
        customer_email="exp2@estudio.com.br",
        access_token_hash=hash_token(generate_access_token()),
        status=JobStatus.PREVIEWING.value,
        original_filename="travado.blend",
        file_size_bytes=500,
        r2_input_key="jobs/exp2/input.blend",
        expires_at=now - timedelta(hours=6),
    )
    # 3. Active non-expired job (+10h remaining)
    active_job = RenderJob(
        customer_email="ativo@estudio.com.br",
        access_token_hash=hash_token(generate_access_token()),
        status=JobStatus.DONE.value,
        original_filename="recente.blend",
        file_size_bytes=500,
        r2_input_key="jobs/active/input.blend",
        r2_output_key="jobs/active/output/render.zip",
        expires_at=now + timedelta(hours=10),
    )

    db_session.add_all([expired_done, expired_stuck, active_job])
    await db_session.flush()

    db_session.add_all(
        [
            JobFrame(
                job_id=expired_done.id,
                frame_number=1,
                status=FrameStatus.RENDERED.value,
                r2_clean_key="jobs/exp1/frames/frame_000001.png",
                r2_watermarked_key="jobs/exp1/previews/frame_000001.jpg",
            ),
            JobFrame(
                job_id=active_job.id,
                frame_number=1,
                status=FrameStatus.RENDERED.value,
                r2_clean_key="jobs/active/frames/frame_000001.png",
            ),
        ]
    )
    await db_session.commit()

    exp1_id = expired_done.id
    exp2_id = expired_stuck.id
    active_id = active_job.id

    # Create real files in local storage
    for key in [
        "jobs/exp1/input.blend",
        "jobs/exp1/output/render.zip",
        "jobs/exp1/frames/frame_000001.png",
        "jobs/exp1/previews/frame_000001.jpg",
        "jobs/exp2/input.blend",
        "jobs/active/input.blend",
        "jobs/active/output/render.zip",
        "jobs/active/frames/frame_000001.png",
    ]:
        _write_local_object(storage, key)

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Missing / invalid token rejected
        unauth = await client.post("/api/v1/internal/cleanup")
        assert unauth.status_code == 403

        wrong = await client.post(
            "/api/v1/internal/cleanup",
            headers={"X-Internal-Token": "wrong-token"},
        )
        assert wrong.status_code == 403

        # Valid token executes cleanup
        ok = await client.post(
            "/api/v1/internal/cleanup",
            headers={"X-Internal-Token": settings.internal_cleanup_token},
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["expired_jobs_count"] == 2
        assert body["deleted_objects_count"] == 5
        assert set(body["expired_job_ids"]) == {str(exp1_id), str(exp2_id)}

        # Expired files deleted; active job files untouched
        assert await storage.get_object_size("jobs/exp1/input.blend") is None
        assert await storage.get_object_size("jobs/exp1/output/render.zip") is None
        assert await storage.get_object_size("jobs/exp1/frames/frame_000001.png") is None
        assert await storage.get_object_size("jobs/exp1/previews/frame_000001.jpg") is None
        assert await storage.get_object_size("jobs/exp2/input.blend") is None

        assert await storage.get_object_size("jobs/active/input.blend") is not None
        assert await storage.get_object_size("jobs/active/output/render.zip") is not None
        assert await storage.get_object_size("jobs/active/frames/frame_000001.png") is not None

        # Database statuses updated cleanly
        repo = JobRepository(db_session)
        assert (await repo.get_by_id(exp1_id)).status == JobStatus.EXPIRED.value  # type: ignore[union-attr]
        assert (await repo.get_by_id(exp2_id)).status == JobStatus.EXPIRED.value  # type: ignore[union-attr]
        assert (await repo.get_by_id(active_id)).status == JobStatus.DONE.value  # type: ignore[union-attr]

        # Re-running cleanup is idempotent
        again = await client.post(
            "/internal/cleanup",
            headers={"Authorization": f"Bearer {settings.internal_cleanup_token}"},
        )
        assert again.status_code == 200
        assert again.json()["expired_jobs_count"] == 0
        assert again.json()["deleted_objects_count"] == 0
