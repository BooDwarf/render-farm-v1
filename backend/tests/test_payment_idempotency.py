import asyncio
import hashlib
import hmac
import json
import time
from collections.abc import AsyncGenerator
from pathlib import Path

import httpx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_payment_gateway, get_render_provider, get_storage_provider
from app.core.config import Settings, get_settings
from app.core.security import generate_access_token, hash_token
from app.db.models import FrameStatus, JobFrame, JobStatus, PaymentStatus, RenderJob, WebhookEvent
from app.db.session import get_db_session
from app.main import create_app
from app.providers.payment.mercadopago_pix import (
    MercadoPagoPixGateway,
    build_mercadopago_manifest,
)
from app.providers.payment.mock_pix import MockPixGateway
from app.providers.render.base import RenderProvider, WorkerRenderPayload
from app.providers.storage.local import LocalStorageProvider


class RecordingRenderProvider(RenderProvider):
    provider_name = "local"

    def __init__(self) -> None:
        self.payloads: list[WorkerRenderPayload] = []

    async def submit_render(self, payload: WorkerRenderPayload) -> str:
        self.payloads.append(payload)
        return f"rec-{len(self.payloads)}"


def _mp_settings(tmp_path: Path) -> Settings:
    return Settings(
        app_env="test",
        app_base_url="http://test",
        storage_provider="local",
        local_storage_dir=str(tmp_path / "storage"),
        secret_key="test-secret-key-for-payments",
        payment_gateway="mercadopago",
        mercadopago_access_token="TEST-ACCESS-TOKEN",
        mercadopago_webhook_secret="mp-webhook-secret-123",
    )


def _sign_mp_webhook(*, secret: str, data_id: str, request_id: str, ts: str) -> str:
    manifest = build_mercadopago_manifest(data_id=data_id, request_id=request_id, ts=ts)
    v1 = hmac.new(secret.encode("utf-8"), manifest.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"ts={ts},v1={v1}"


async def _seed_awaiting_payment_job(db_session: AsyncSession) -> tuple[RenderJob, str]:
    raw_token = generate_access_token()
    job = RenderJob(
        customer_email="comprador@estudio.com.br",
        access_token_hash=hash_token(raw_token),
        status=JobStatus.AWAITING_PAYMENT.value,
        original_filename="cena_pix.blend",
        file_size_bytes=2048,
        r2_input_key="jobs/pix/input.blend",
        frame_start=1,
        frame_end=3,
        quoted_price_cents=2990,
        max_budget_sec=180.0,
        inspection_json={
            "render_engine": "CYCLES",
            "frame_start": 1,
            "frame_end": 3,
            "frame_step": 1,
            "total_frames": 3,
            "effective_output_format": "PNG",
        },
    )
    db_session.add(job)
    await db_session.flush()
    # Frame 1 & 3 already rendered in preview (must be reused!), Frame 2 pending
    db_session.add_all(
        [
            JobFrame(
                job_id=job.id,
                frame_number=1,
                status=FrameStatus.RENDERED.value,
                is_sample=True,
                r2_clean_key="jobs/pix/frames/frame_000001.png",
            ),
            JobFrame(
                job_id=job.id,
                frame_number=2,
                status=FrameStatus.PENDING.value,
                is_sample=False,
            ),
            JobFrame(
                job_id=job.id,
                frame_number=3,
                status=FrameStatus.RENDERED.value,
                is_sample=True,
                r2_clean_key="jobs/pix/frames/frame_000003.png",
            ),
        ]
    )
    await db_session.commit()
    return job, raw_token


async def test_mercadopago_pix_charge_and_duplicate_webhook_idempotency(
    tmp_path: Path,
    db_session: AsyncSession,
) -> None:
    settings = _mp_settings(tmp_path)
    storage = LocalStorageProvider(settings)
    recorder = RecordingRenderProvider()
    mp_state = {"status": "pending", "date_approved": None}

    def mp_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/payments":
            assert request.headers.get("X-Idempotency-Key")
            body = json.loads(request.content.decode("utf-8"))
            assert body["payment_method_id"] == "pix"
            return httpx.Response(
                201,
                json={
                    "id": 987654321,
                    "status": "pending",
                    "point_of_interaction": {
                        "transaction_data": {
                            "qr_code": "0002010102122688MP_COPY_PASTE",
                            "qr_code_base64": "iVBORw0KGgoAAAANSUhEUg==",
                        }
                    },
                },
            )
        if request.method == "GET" and request.url.path == "/v1/payments/987654321":
            return httpx.Response(
                200,
                json={
                    "id": 987654321,
                    "status": mp_state["status"],
                    "date_approved": mp_state["date_approved"],
                },
            )
        return httpx.Response(404)

    mp_http = httpx.AsyncClient(transport=httpx.MockTransport(mp_handler))
    gateway = MercadoPagoPixGateway(settings, http_client=mp_http)

    job, token = await _seed_awaiting_payment_job(db_session)
    job_id = job.id

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage
    app.dependency_overrides[get_render_provider] = lambda: recorder
    app.dependency_overrides[get_payment_gateway] = lambda: gateway

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Unauthorized Pix creation fails
            no_auth = await client.post(f"/api/v1/jobs/{job_id}/payments/pix")
            assert no_auth.status_code == 403

            # 2. Authorized Pix creation succeeds and reuses same charge on retry
            p1 = await client.post(
                f"/api/v1/jobs/{job_id}/payments/pix",
                headers={"X-Job-Token": token},
            )
            assert p1.status_code == 201
            p1_data = p1.json()
            assert p1_data["external_payment_id"] == "987654321"
            assert p1_data["pix_copy_paste"] == "0002010102122688MP_COPY_PASTE"

            p2 = await client.post(
                f"/api/v1/jobs/{job_id}/payments/pix",
                headers={"X-Job-Token": token},
            )
            assert p2.status_code == 201
            assert p2.json()["payment_id"] == p1_data["payment_id"]

            # 3. Invalid webhook signature is rejected (403)
            webhook_body = {
                "id": 555001,
                "type": "payment",
                "action": "payment.updated",
                "data": {"id": "987654321"},
            }
            bad_wh = await client.post(
                "/api/v1/webhooks/mercadopago?data.id=987654321&type=payment",
                json=webhook_body,
                headers={"x-request-id": "req-1", "x-signature": "ts=1700000000,v1=invalid"},
            )
            assert bad_wh.status_code == 403
            assert len(recorder.payloads) == 0

            # 4. Approve payment in Mercado Pago sandbox and send valid signed webhook 5x!
            mp_state["status"] = "approved"
            mp_state["date_approved"] = "2026-12-04T16:30:00Z"

            fresh_ts = str(int(time.time()))
            sig = _sign_mp_webhook(
                secret=settings.mercadopago_webhook_secret,
                data_id="987654321",
                request_id="req-valid-1",
                ts=fresh_ts,
            )
            headers = {"x-request-id": "req-valid-1", "x-signature": sig}

            first = await client.post(
                "/api/v1/webhooks/mercadopago?data.id=987654321&type=payment",
                json=webhook_body,
                headers=headers,
            )
            assert first.status_code == 200
            assert first.json()["status"] == "processed"
            assert first.json()["dispatched"] is True

            # Send exact same webhook 4 more times -> 200 OK duplicate_ignored, NEVER re-dispatches
            for _ in range(4):
                dup = await client.post(
                    "/api/v1/webhooks/mercadopago?data.id=987654321&type=payment",
                    json=webhook_body,
                    headers=headers,
                )
                assert dup.status_code == 200
                assert dup.json()["status"] == "duplicate_ignored"
                assert dup.json()["dispatched"] is False

            # RenderProvider was called STRICTLY ONCE and reuses frames 1 & 3!
            assert len(recorder.payloads) == 1
            dispatched_frames = {f.frame_number: f for f in recorder.payloads[0].frames}
            assert dispatched_frames[1].already_rendered is True
            assert dispatched_frames[2].already_rendered is False
            assert dispatched_frames[3].already_rendered is True

            # Verify exactly 1 WebhookEvent row persisted
            events = (await db_session.execute(select(WebhookEvent))).scalars().all()
            assert len(events) == 1
            assert events[0].provider_event_id == "mp:555001:payment.updated"

            detail = (
                await client.get(f"/api/v1/jobs/{job_id}", headers={"X-Job-Token": token})
            ).json()
            assert detail["status"] == JobStatus.QUEUED.value
            assert detail["latest_payment"]["status"] == PaymentStatus.APPROVED.value
    finally:
        await mp_http.aclose()


async def test_race_between_webhook_and_manual_sync_dispatches_strictly_once(
    tmp_path: Path,
) -> None:
    """Simultaneous webhook + /payments/sync using independent DB sessions dispatch only ONCE."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.db.base import Base

    MockPixGateway.reset_store()
    db_file = tmp_path / "race_test.sqlite3"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    settings = Settings(
        app_env="test",
        app_base_url="http://test",
        storage_provider="local",
        local_storage_dir=str(tmp_path / "storage"),
        secret_key="race-test-secret-key",
        payment_gateway="mock",
    )
    storage = LocalStorageProvider(settings)
    recorder = RecordingRenderProvider()
    gateway = MockPixGateway(settings)

    async with session_factory() as seed_session:
        job, token = await _seed_awaiting_payment_job(seed_session)
        job_id = job.id

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage
    app.dependency_overrides[get_render_provider] = lambda: recorder
    app.dependency_overrides[get_payment_gateway] = lambda: gateway

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            charge_resp = await client.post(
                f"/api/v1/jobs/{job_id}/payments/pix",
                headers={"X-Job-Token": token},
            )
            assert charge_resp.status_code == 201
            ext_id = charge_resp.json()["external_payment_id"]

            MockPixGateway.mark_approved(ext_id)

            wh_body = json.dumps(
                {"event_id": "evt-race-1", "external_payment_id": ext_id, "status": "APPROVED"}
            ).encode("utf-8")
            wh_sig = gateway.sign_payload(wh_body)

            # Fire webhook AND /payments/sync concurrently!
            wh_resp, sync_resp = await asyncio.gather(
                client.post(
                    "/api/v1/webhooks/pix/mock",
                    content=wh_body,
                    headers={
                        "Content-Type": "application/json",
                        "X-Mock-Signature": wh_sig,
                    },
                ),
                client.post(
                    f"/api/v1/jobs/{job_id}/payments/sync",
                    headers={"X-Job-Token": token},
                ),
            )
            assert wh_resp.status_code == 200
            assert sync_resp.status_code == 200

            # Exactly ONE of them won the atomic AWAITING_PAYMENT -> PAID transition
            dispatched_flags = [wh_resp.json()["dispatched"], sync_resp.json()["dispatched"]]
            assert dispatched_flags.count(True) == 1
            assert len(recorder.payloads) == 1

            # A later webhook with a brand new event_id also must NOT re-dispatch
            wh_body_2 = json.dumps(
                {"event_id": "evt-race-2", "external_payment_id": ext_id, "status": "APPROVED"}
            ).encode("utf-8")
            wh2 = await client.post(
                "/api/v1/webhooks/pix/mock",
                content=wh_body_2,
                headers={
                    "Content-Type": "application/json",
                    "X-Mock-Signature": gateway.sign_payload(wh_body_2),
                },
            )
            assert wh2.status_code == 200
            assert wh2.json()["dispatched"] is False
            assert len(recorder.payloads) == 1
    finally:
        await engine.dispose()
        MockPixGateway.reset_store()


async def test_create_pix_rejects_job_not_awaiting_payment(
    tmp_path: Path,
    db_session: AsyncSession,
) -> None:
    settings = Settings(
        app_env="test",
        storage_provider="local",
        local_storage_dir=str(tmp_path / "storage"),
        payment_gateway="mock",
    )
    raw_token = generate_access_token()
    job = RenderJob(
        customer_email="teste@exemplo.com.br",
        access_token_hash=hash_token(raw_token),
        status=JobStatus.INSPECTED.value,
        original_filename="cena.blend",
        file_size_bytes=512,
    )
    db_session.add(job)
    await db_session.commit()

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            f"/api/v1/jobs/{job.id}/payments/pix",
            headers={"X-Job-Token": raw_token},
        )
        assert resp.status_code == 409
