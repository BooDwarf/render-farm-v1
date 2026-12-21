from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from pathlib import Path

from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_payment_gateway, get_render_provider, get_storage_provider
from app.core.config import Settings, get_settings
from app.core.security import generate_access_token, hash_token
from app.db.models import FrameStatus, JobFrame, JobStatus, Payment, PaymentStatus, RenderJob
from app.db.session import get_db_session
from app.main import create_app
from app.providers.payment.mock_pix import MockPixGateway
from app.providers.render.base import RenderProvider, WorkerRenderPayload
from app.providers.storage.local import LocalStorageProvider


class DummyRenderProvider(RenderProvider):
    provider_name = "local"

    def __init__(self) -> None:
        self.submitted: list[WorkerRenderPayload] = []

    async def submit_render(self, payload: WorkerRenderPayload) -> str:
        self.submitted.append(payload)
        return f"poll-{len(self.submitted)}"


def _mock_settings(tmp_path: Path, *, app_env: str = "development") -> Settings:
    return Settings(
        app_env=app_env,  # type: ignore[arg-type]
        app_base_url="http://test",
        storage_provider="local",
        local_storage_dir=str(tmp_path / "storage"),
        secret_key="polling-test-secret",
        payment_gateway="mock",
    )


async def _seed_job_with_frames(db_session: AsyncSession) -> tuple[RenderJob, str]:
    raw_token = generate_access_token()
    job = RenderJob(
        customer_email="poll@estudio.com.br",
        access_token_hash=hash_token(raw_token),
        status=JobStatus.AWAITING_PAYMENT.value,
        original_filename="cena_poll.blend",
        file_size_bytes=1024,
        r2_input_key="jobs/poll/input.blend",
        frame_start=1,
        frame_end=2,
        quoted_price_cents=1500,
        max_budget_sec=120.0,
        inspection_json={
            "render_engine": "CYCLES",
            "frame_start": 1,
            "frame_end": 2,
            "frame_step": 1,
            "total_frames": 2,
            "effective_output_format": "PNG",
        },
    )
    db_session.add(job)
    await db_session.flush()
    db_session.add_all(
        [
            JobFrame(
                job_id=job.id,
                frame_number=1,
                status=FrameStatus.RENDERED.value,
                is_sample=True,
                r2_clean_key="jobs/poll/frames/frame_000001.png",
            ),
            JobFrame(
                job_id=job.id,
                frame_number=2,
                status=FrameStatus.PENDING.value,
                is_sample=False,
            ),
        ]
    )
    await db_session.commit()
    return job, raw_token


async def test_manual_sync_and_mock_approve_flow(
    tmp_path: Path,
    db_session: AsyncSession,
) -> None:
    MockPixGateway.reset_store()
    settings = _mock_settings(tmp_path)
    storage = LocalStorageProvider(settings)
    renderer = DummyRenderProvider()
    gateway = MockPixGateway(settings)
    job, token = await _seed_job_with_frames(db_session)
    job_id = job.id

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage
    app.dependency_overrides[get_render_provider] = lambda: renderer
    app.dependency_overrides[get_payment_gateway] = lambda: gateway

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        pix_resp = await client.post(
            f"/api/v1/jobs/{job_id}/payments/pix",
            headers={"X-Job-Token": token},
        )
        assert pix_resp.status_code == 201

        # Manual sync while still PENDING does not dispatch
        sync1 = await client.post(
            f"/api/v1/jobs/{job_id}/payments/sync",
            headers={"X-Job-Token": token},
        )
        assert sync1.status_code == 200
        assert sync1.json()["job_status"] == JobStatus.AWAITING_PAYMENT.value
        assert sync1.json()["dispatched"] is False
        assert len(renderer.submitted) == 0

        # Dev-only mock-approve simulates Pix confirmation & dispatches once
        approve = await client.post(
            f"/api/v1/jobs/{job_id}/payments/mock-approve",
            headers={"X-Job-Token": token},
        )
        assert approve.status_code == 200
        assert approve.json()["job_status"] == JobStatus.QUEUED.value
        assert approve.json()["payment_status"] == PaymentStatus.APPROVED.value
        assert approve.json()["dispatched"] is True
        assert len(renderer.submitted) == 1

        # Repeating manual sync after approval is idempotent
        sync2 = await client.post(
            f"/api/v1/jobs/{job_id}/payments/sync",
            headers={"X-Job-Token": token},
        )
        assert sync2.status_code == 200
        assert sync2.json()["dispatched"] is False
        assert len(renderer.submitted) == 1

    MockPixGateway.reset_store()


async def test_active_polling_fallback_triggers_after_15_seconds(
    tmp_path: Path,
    db_session: AsyncSession,
) -> None:
    """GET /jobs/{id} auto-polls PaymentGateway when AWAITING_PAYMENT > 15s."""
    MockPixGateway.reset_store()
    settings = _mock_settings(tmp_path)
    storage = LocalStorageProvider(settings)
    renderer = DummyRenderProvider()
    gateway = MockPixGateway(settings)
    job, token = await _seed_job_with_frames(db_session)
    job_id = job.id

    # Seed a PENDING payment created 5 seconds ago (<15s) and mark it approved at the gateway
    payment = Payment(
        job_id=job_id,
        gateway="mock",
        external_payment_id="mock_pix_poll_01",
        amount_cents=1500,
        status=PaymentStatus.PENDING.value,
        created_at=datetime.now(UTC) - timedelta(seconds=5),
    )
    db_session.add(payment)
    await db_session.commit()
    MockPixGateway.mark_approved("mock_pix_poll_01")

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage
    app.dependency_overrides[get_render_provider] = lambda: renderer
    app.dependency_overrides[get_payment_gateway] = lambda: gateway

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Only 5s old -> should NOT auto-poll yet
        early = await client.get(f"/api/v1/jobs/{job_id}", headers={"X-Job-Token": token})
        assert early.status_code == 200
        assert early.json()["status"] == JobStatus.AWAITING_PAYMENT.value
        assert len(renderer.submitted) == 0

        # Age payment to 20s (>15s threshold) -> GET automatically polls & dispatches!
        payment.created_at = datetime.now(UTC) - timedelta(seconds=20)
        await db_session.commit()

        after_15s = await client.get(f"/api/v1/jobs/{job_id}", headers={"X-Job-Token": token})
        assert after_15s.status_code == 200
        assert after_15s.json()["status"] == JobStatus.QUEUED.value
        assert after_15s.json()["latest_payment"]["status"] == PaymentStatus.APPROVED.value
        assert len(renderer.submitted) == 1

    MockPixGateway.reset_store()


async def test_mock_approve_is_forbidden_in_production(
    tmp_path: Path,
    db_session: AsyncSession,
) -> None:
    settings = _mock_settings(tmp_path, app_env="production")
    gateway = MockPixGateway(settings)
    job, token = await _seed_job_with_frames(db_session)

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_payment_gateway] = lambda: gateway

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            f"/api/v1/jobs/{job.id}/payments/mock-approve",
            headers={"X-Job-Token": token},
        )
        assert resp.status_code == 403
