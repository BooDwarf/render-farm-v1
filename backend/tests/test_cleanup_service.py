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


async def test_cleanup_endpoint_purges_expired_jobs_orphans_and_preserves_active_paid_ones(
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
    # 2. Expired abandoned AWAITING_PAYMENT job (26h old, unpaid) -> MUST be purged
    expired_unpaid = RenderJob(
        customer_email="exp2@estudio.com.br",
        access_token_hash=hash_token(generate_access_token()),
        status=JobStatus.AWAITING_PAYMENT.value,
        original_filename="abandonado.blend",
        file_size_bytes=500,
        r2_input_key="jobs/exp2/input.blend",
        expires_at=now - timedelta(hours=6),
    )
    # 3. Active RENDERING job whose old expires_at passed -> MUST be protected (never purged!)
    active_rendering = RenderJob(
        customer_email="rendering@estudio.com.br",
        access_token_hash=hash_token(generate_access_token()),
        status=JobStatus.RENDERING.value,
        original_filename="em_render.blend",
        file_size_bytes=500,
        r2_input_key="jobs/rendering/input.blend",
        expires_at=now - timedelta(hours=1),
    )
    # 4. Active non-expired DONE job (+10h remaining)
    active_done = RenderJob(
        customer_email="ativo@estudio.com.br",
        access_token_hash=hash_token(generate_access_token()),
        status=JobStatus.DONE.value,
        original_filename="recente.blend",
        file_size_bytes=500,
        r2_input_key="jobs/active/input.blend",
        r2_output_key="jobs/active/output/render.zip",
        expires_at=now + timedelta(hours=10),
    )

    db_session.add_all([expired_done, expired_unpaid, active_rendering, active_done])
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
                job_id=active_done.id,
                frame_number=1,
                status=FrameStatus.RENDERED.value,
                r2_clean_key="jobs/active/frames/frame_000001.png",
            ),
        ]
    )
    await db_session.commit()

    exp1_id = expired_done.id
    exp2_id = expired_unpaid.id
    rendering_id = active_rendering.id
    active_id = active_done.id

    # Create real files in local storage + an untracked orphan file under jobs/{exp1_id}/
    orphan_key = f"jobs/{exp1_id}/frames/orphan_frame.png"
    for key in [
        "jobs/exp1/input.blend",
        "jobs/exp1/output/render.zip",
        "jobs/exp1/frames/frame_000001.png",
        "jobs/exp1/previews/frame_000001.jpg",
        orphan_key,
        "jobs/exp2/input.blend",
        "jobs/rendering/input.blend",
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
        unauth = await client.post("/api/v1/internal/cleanup")
        assert unauth.status_code == 403

        wrong = await client.post(
            "/api/v1/internal/cleanup",
            headers={"X-Internal-Token": "wrong-token"},
        )
        assert wrong.status_code == 403

        ok = await client.post(
            "/api/v1/internal/cleanup",
            headers={"X-Internal-Token": settings.internal_cleanup_token},
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["expired_jobs_count"] == 2
        assert body["deleted_objects_count"] == 6  # 5 tracked + 1 prefix orphan
        assert set(body["expired_job_ids"]) == {str(exp1_id), str(exp2_id)}

        # Expired files + prefix orphan deleted; active & rendering jobs untouched
        assert await storage.get_object_size("jobs/exp1/input.blend") is None
        assert await storage.get_object_size(orphan_key) is None
        assert await storage.get_object_size("jobs/exp2/input.blend") is None

        assert await storage.get_object_size("jobs/rendering/input.blend") is not None
        assert await storage.get_object_size("jobs/active/input.blend") is not None

        repo = JobRepository(db_session)
        assert (await repo.get_by_id(exp1_id)).status == JobStatus.EXPIRED.value  # type: ignore[union-attr]
        assert (await repo.get_by_id(exp2_id)).status == JobStatus.EXPIRED.value  # type: ignore[union-attr]
        assert (await repo.get_by_id(rendering_id)).status == JobStatus.RENDERING.value  # type: ignore[union-attr]
        assert (await repo.get_by_id(active_id)).status == JobStatus.DONE.value  # type: ignore[union-attr]

        again = await client.post(
            "/internal/cleanup",
            headers={"Authorization": f"Bearer {settings.internal_cleanup_token}"},
        )
        assert again.status_code == 200
        assert again.json()["expired_jobs_count"] == 0
        assert again.json()["deleted_objects_count"] == 0
