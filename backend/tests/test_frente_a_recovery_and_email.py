"""Tests for Frente A: pluggable EmailProvider, secure order recovery,
automatic best-effort lifecycle emails, security headers, M8 CORS PUT upload,
and bottom-center watermark badge placement.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.deps import (
    get_email_provider,
    get_payment_gateway,
    get_render_provider,
    get_storage_provider,
)
from app.core.config import Settings, get_settings
from app.core.security import generate_access_token, hash_token
from app.db.base import Base
from app.db.models import (
    FrameStatus,
    JobFrame,
    JobStatus,
    RecoveryToken,
    RenderJob,
)
from app.db.session import get_db_session
from app.main import create_app
from app.providers.email.base import EmailProvider
from app.providers.email.dev_email import DevEmailProvider, extract_links, read_dev_emails
from app.providers.email.resend_email import ResendEmailProvider
from app.providers.email.smtp_email import SMTPEmailProvider
from app.providers.factory import ProviderConfigurationError, create_email_provider
from app.providers.payment.mock_pix import MockPixGateway
from app.providers.render.base import RenderProvider, WorkerRenderPayload
from app.providers.storage.local import LocalStorageProvider
from app.schemas.worker import WorkerCompleteCallbackRequest
from app.services.job_service import JobService
from app.services.payment_service import PaymentService
from app.services.reconcile_service import ReconcileService
from worker.watermark import create_watermarked_preview


class CapturingEmailProvider(EmailProvider):
    provider_name = "capturing"

    def __init__(self) -> None:
        self.sent: list[dict[str, str]] = []

    async def send_email(
        self,
        *,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
    ) -> None:
        self.sent.append(
            {
                "to_email": to_email,
                "subject": subject,
                "html_body": html_body,
                "text_body": text_body,
            }
        )


class FailingEmailProvider(EmailProvider):
    provider_name = "failing"

    def __init__(self) -> None:
        self.attempts = 0

    async def send_email(
        self,
        *,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
    ) -> None:
        del to_email, subject, html_body, text_body
        self.attempts += 1
        raise RuntimeError("Simulated SMTP/Resend transport outage")


class StubRenderProvider(RenderProvider):
    provider_name = "local"

    def __init__(self) -> None:
        self.payloads: list[WorkerRenderPayload] = []

    async def submit_render(self, payload: WorkerRenderPayload) -> str:
        self.payloads.append(payload)
        return f"stub-{len(self.payloads)}"


def _test_settings(tmp_path: Path, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "app_env": "test",
        "app_base_url": "http://test",
        "frontend_base_url": "http://localhost:5173",
        "cors_origins": "http://localhost:5173",
        "storage_provider": "local",
        "local_storage_dir": str(tmp_path / "storage"),
        "secret_key": "frente-a-test-secret-key-at-least-32-chars",
        "internal_cleanup_token": "frente-a-cleanup-token-24-chars",
        "payment_gateway": "mock",
        "email_provider": "dev",
        "recovery_rate_limit_max": 3,
        "recovery_rate_limit_window_minutes": 15,
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)  # type: ignore[call-arg]


def _build_client(
    *,
    db_session: AsyncSession,
    settings: Settings,
    email_provider: EmailProvider | None = None,
    render_provider: RenderProvider | None = None,
) -> AsyncClient:
    app = create_app(settings=settings)
    storage = LocalStorageProvider(settings)
    gateway = MockPixGateway(settings)
    mail = email_provider or DevEmailProvider(settings)
    renderer = render_provider or StubRenderProvider()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage
    app.dependency_overrides[get_payment_gateway] = lambda: gateway
    app.dependency_overrides[get_email_provider] = lambda: mail
    app.dependency_overrides[get_render_provider] = lambda: renderer

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


# ---------------------------------------------------------------------------
# 1. EmailProvider implementations, factory, and runtime security guard
# ---------------------------------------------------------------------------
async def test_dev_email_provider_writes_jsonl_and_logs_links(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings = _test_settings(tmp_path, app_env="development")
    provider = DevEmailProvider(settings)

    with caplog.at_level("INFO"):
        await provider.send_email(
            to_email="artista@estudio.com.br",
            subject="Link de acesso",
            html_body='<a href="http://localhost:5173/recuperar#code=abc123">Abrir</a>',
            text_body="Acesse: http://localhost:5173/recuperar#code=abc123",
        )

    assert provider.log_path.is_file()
    entries = read_dev_emails(provider.log_path)
    assert len(entries) == 1
    assert entries[0]["to_email"] == "artista@estudio.com.br"
    assert entries[0]["links"] == ["http://localhost:5173/recuperar#code=abc123"]
    assert "http://localhost:5173/recuperar#code=abc123" in caplog.text


async def test_resend_email_provider_posts_expected_payload(tmp_path: Path) -> None:
    captured: dict[str, Any] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"id": "email_123"})

    settings = _test_settings(
        tmp_path,
        email_provider="resend",
        resend_api_key="re_test_secret_key",
        email_from="RenderFarm <noreply@renderfarm.com.br>",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        provider = ResendEmailProvider(settings, http_client=http_client)
        await provider.send_email(
            to_email="cliente@estudio.com.br",
            subject="Concluído",
            html_body="<p>Pronto</p>",
            text_body="Pronto",
        )

    assert captured["url"] == "https://api.resend.com/emails"
    assert captured["auth"] == "Bearer re_test_secret_key"
    assert captured["body"]["to"] == ["cliente@estudio.com.br"]
    assert captured["body"]["subject"] == "Concluído"


async def test_smtp_email_provider_sends_multipart_with_tls_and_login(tmp_path: Path) -> None:
    events: list[tuple[str, Any]] = []

    class FakeSMTP:
        def __init__(self, host: str, port: int, timeout: int = 15) -> None:
            events.append(("connect", (host, port, timeout)))

        def __enter__(self) -> FakeSMTP:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def starttls(self) -> None:
            events.append(("starttls", True))

        def login(self, user: str, pwd: str) -> None:
            events.append(("login", (user, pwd)))

        def send_message(self, msg: Any) -> None:
            events.append(("send", (msg["To"], msg["Subject"], msg.is_multipart())))

    settings = _test_settings(
        tmp_path,
        email_provider="smtp",
        smtp_host="smtp.example.com",
        smtp_port=587,
        smtp_username="mailer",
        smtp_password="secret",
        smtp_use_tls=True,
    )
    provider = SMTPEmailProvider(settings, smtp_factory=FakeSMTP)
    await provider.send_email(
        to_email="cliente@estudio.com.br",
        subject="Teste SMTP",
        html_body="<p>Olá</p>",
        text_body="Olá",
    )

    assert ("connect", ("smtp.example.com", 587, 15)) in events
    assert ("starttls", True) in events
    assert ("login", ("mailer", "secret")) in events
    assert ("send", ("cliente@estudio.com.br", "Teste SMTP", True)) in events


async def test_email_provider_factory_and_runtime_security_block_dev_in_prod_staging(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in (
        "APP_ENV",
        "SECRET_KEY",
        "INTERNAL_CLEANUP_TOKEN",
        "STORAGE_PROVIDER",
        "RENDER_PROVIDER",
        "PAYMENT_GATEWAY",
        "APP_BASE_URL",
        "MERCADOPAGO_ACCESS_TOKEN",
        "MERCADOPAGO_WEBHOOK_SECRET",
        "RATE_LIMIT_ENABLED",
        "EMAIL_PROVIDER",
        "RESEND_API_KEY",
        "SMTP_HOST",
    ):
        monkeypatch.delenv(var, raising=False)

    for env_name in ("staging", "production"):
        settings = _test_settings(
            tmp_path,
            app_env=env_name,
            app_base_url="https://api.renderfarm.com.br",
            storage_provider="r2",
            render_provider="modal",
            payment_gateway="mercadopago",
            mercadopago_access_token="APP_USR-live",
            mercadopago_webhook_secret="wh-live",
            email_provider="dev",
        )
        with pytest.raises(RuntimeError, match="EMAIL_PROVIDER=dev"):
            settings.validate_runtime_security()

        dev_provider = create_email_provider(settings)
        with pytest.raises(RuntimeError, match="EMAIL_PROVIDER=dev"):
            await dev_provider.send_email(
                to_email="a@b.com",
                subject="test",
                html_body="<p>x</p>",
                text_body="x",
            )

    missing_resend = _test_settings(tmp_path, email_provider="resend", resend_api_key="")
    with pytest.raises(ProviderConfigurationError, match="RESEND_API_KEY"):
        create_email_provider(missing_resend)

    missing_smtp = _test_settings(tmp_path, email_provider="smtp", smtp_host="")
    with pytest.raises(ProviderConfigurationError, match="SMTP_HOST"):
        create_email_provider(missing_smtp)


# ---------------------------------------------------------------------------
# 2. Dev-only GET /api/v1/dev/emails route
# ---------------------------------------------------------------------------
async def test_dev_emails_endpoint_enabled_only_in_development(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    dev_settings = _test_settings(tmp_path, app_env="development")
    dev_provider = DevEmailProvider(dev_settings)
    await dev_provider.send_email(
        to_email="dev@estudio.com.br",
        subject="Local preview",
        html_body="<p>Link</p>",
        text_body="Link: http://localhost:5173/recuperar#code=testcode1234567890",
    )

    async with _build_client(
        db_session=db_session,
        settings=dev_settings,
        email_provider=dev_provider,
    ) as client:
        resp = await client.get("/api/v1/dev/emails")
        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 1
        assert body["emails"][0]["to_email"] == "dev@estudio.com.br"

    for non_dev_env in ("test", "staging", "production"):
        other_settings = _test_settings(
            tmp_path,
            app_env=non_dev_env,
            email_provider="resend",
            resend_api_key="re_dummy",
        )
        async with _build_client(
            db_session=db_session,
            settings=other_settings,
            email_provider=CapturingEmailProvider(),
        ) as client:
            resp = await client.get("/api/v1/dev/emails")
            assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 3. Automatic best-effort lifecycle emails (PAID, DONE, PAUSED_BUDGET_CAP, FAILED)
# ---------------------------------------------------------------------------
async def _seed_awaiting_payment_job(
    db_session: AsyncSession,
    storage: LocalStorageProvider,
    *,
    email: str = "artista@estudio.com.br",
    filename: str = "cena_principal.blend",
) -> tuple[RenderJob, str]:
    raw_token = generate_access_token()
    job_id = uuid.uuid4()
    input_key = f"jobs/{job_id}/input.blend"
    blend_path = storage.resolve_safe_path(input_key)
    blend_path.parent.mkdir(parents=True, exist_ok=True)
    blend_path.write_bytes(b"BLENDER17-01v0503" + b"\x00" * 64)

    job = RenderJob(
        id=job_id,
        customer_email=email,
        access_token_hash=hash_token(raw_token),
        status=JobStatus.AWAITING_PAYMENT.value,
        original_filename=filename,
        file_size_bytes=81,
        r2_input_key=input_key,
        frame_start=1,
        frame_end=3,
        quoted_price_cents=490,
        max_budget_sec=120.0,
        inspection_json={
            "render_engine": "CYCLES",
            "frame_start": 1,
            "frame_end": 3,
            "frame_step": 1,
            "total_frames": 3,
            "effective_output_format": "PNG",
        },
        expires_at=datetime.now(UTC) + timedelta(hours=24),
    )
    db_session.add(job)
    for num in (1, 2, 3):
        db_session.add(
            JobFrame(
                job_id=job_id,
                frame_number=num,
                status=FrameStatus.PENDING.value,
                is_sample=(num == 1),
            )
        )
    await db_session.commit()
    return job, raw_token


async def test_lifecycle_emails_sent_on_paid_done_paused_and_failed_after_payment(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = _test_settings(tmp_path)
    storage = LocalStorageProvider(settings)
    mailer = CapturingEmailProvider()
    renderer = StubRenderProvider()
    gateway = MockPixGateway(settings)

    job_service = JobService(
        session=db_session,
        storage=storage,
        settings=settings,
        render_provider=renderer,
        email_provider=mailer,
    )
    payment_service = PaymentService(
        session=db_session,
        gateway=gateway,
        job_service=job_service,
        settings=settings,
        email_provider=mailer,
    )

    # 1) PAID -> triggers confirmation email with /recuperar#code=
    job1, token1 = await _seed_awaiting_payment_job(db_session, storage, filename="job_done.blend")
    payment1 = await payment_service.create_pix_payment(job1.id, token1)
    MockPixGateway.mark_approved(payment1.external_payment_id)
    await payment_service.sync_job_payment(job1.id, token1)

    assert len(mailer.sent) == 1
    assert "Pagamento confirmado" in mailer.sent[0]["subject"]
    assert "/recuperar#code=" in mailer.sent[0]["text_body"]

    # 2) DONE -> triggers download email
    await job_service.handle_worker_complete_callback(
        job1.id,
        WorkerCompleteCallbackRequest(
            mode="full",
            outcome="COMPLETED",
            output_zip_key=f"jobs/{job1.id}/output/render_{job1.id}.zip",
        ),
    )
    assert len(mailer.sent) == 2
    assert "Render concluído" in mailer.sent[1]["subject"]
    assert "/recuperar#code=" in mailer.sent[1]["text_body"]

    # 3) PAUSED_BUDGET_CAP -> triggers partial zip notice
    job2, token2 = await _seed_awaiting_payment_job(db_session, storage, filename="job_cap.blend")
    payment2 = await payment_service.create_pix_payment(job2.id, token2)
    MockPixGateway.mark_approved(payment2.external_payment_id)
    await payment_service.sync_job_payment(job2.id, token2)
    mailer.sent.clear()

    await job_service.handle_worker_complete_callback(
        job2.id,
        WorkerCompleteCallbackRequest(
            mode="full",
            outcome="PAUSED_BUDGET_CAP",
            output_zip_key=f"jobs/{job2.id}/output/render_{job2.id}.zip",
        ),
    )
    assert len(mailer.sent) == 1
    assert "Tempo contratado atingido" in mailer.sent[0]["subject"]

    # 4) FAILED after payment -> triggers failure/refund email + ReconcileService refund email
    job3, token3 = await _seed_awaiting_payment_job(db_session, storage, filename="job_fail.blend")
    payment3 = await payment_service.create_pix_payment(job3.id, token3)
    MockPixGateway.mark_approved(payment3.external_payment_id)
    await payment_service.sync_job_payment(job3.id, token3)
    mailer.sent.clear()

    await job_service.handle_worker_complete_callback(
        job3.id,
        WorkerCompleteCallbackRequest(
            mode="full",
            outcome="FAILED",
            error_message="GPU OOM durante o render.",
        ),
    )
    assert len(mailer.sent) == 1
    assert "estorno automático" in mailer.sent[0]["subject"].lower()

    reconciler = ReconcileService(
        session=db_session,
        settings=settings,
        job_service=job_service,
        payment_service=payment_service,
        render_provider=renderer,
        payment_gateway=gateway,
        email_provider=mailer,
    )
    rec_res = await reconciler.reconcile()
    assert rec_res.refunded_payments == 1
    assert len(mailer.sent) == 2
    assert "já foi confirmado" in mailer.sent[1]["text_body"]


async def test_email_provider_failure_never_breaks_payment_or_worker_callbacks(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = _test_settings(tmp_path)
    storage = LocalStorageProvider(settings)
    failing_mailer = FailingEmailProvider()
    renderer = StubRenderProvider()
    gateway = MockPixGateway(settings)

    job_service = JobService(
        session=db_session,
        storage=storage,
        settings=settings,
        render_provider=renderer,
        email_provider=failing_mailer,
    )
    payment_service = PaymentService(
        session=db_session,
        gateway=gateway,
        job_service=job_service,
        settings=settings,
        email_provider=failing_mailer,
    )

    job, token = await _seed_awaiting_payment_job(db_session, storage, filename="resilient.blend")
    payment = await payment_service.create_pix_payment(job.id, token)
    MockPixGateway.mark_approved(payment.external_payment_id)

    sync_res = await payment_service.sync_job_payment(job.id, token)
    assert sync_res.dispatched is True
    assert sync_res.job.status == JobStatus.QUEUED.value
    assert failing_mailer.attempts >= 2  # retried lightly and swallowed cleanly

    done_job = await job_service.handle_worker_complete_callback(
        job.id,
        WorkerCompleteCallbackRequest(
            mode="full",
            outcome="COMPLETED",
            output_zip_key=f"jobs/{job.id}/output/render_{job.id}.zip",
        ),
    )
    assert done_job.status == JobStatus.DONE.value


# ---------------------------------------------------------------------------
# 4. Recovery API: anti-enumeration, 3/15min rate limit, atomic exchange
# ---------------------------------------------------------------------------
async def test_recovery_request_anti_enumeration_and_rate_limits(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = _test_settings(tmp_path, trust_proxy_headers=True)
    storage = LocalStorageProvider(settings)
    mailer = CapturingEmailProvider()
    await _seed_awaiting_payment_job(
        db_session,
        storage,
        email="real@estudio.com.br",
        filename="ativa.blend",
    )

    async with _build_client(
        db_session=db_session,
        settings=settings,
        email_provider=mailer,
    ) as client:
        # Unknown email -> exact same generic 200 message, zero emails sent
        r_unknown = await client.post(
            "/api/v1/recovery/request-email",
            json={"email": "inexistente@estudio.com.br"},
            headers={"X-Forwarded-For": "10.0.0.1"},
        )
        assert r_unknown.status_code == 200
        generic_msg = r_unknown.json()["message"]
        assert "Se houver pedidos ativos" in generic_msg
        assert len(mailer.sent) == 0

        # Known email -> exact same generic 200 message, 1 email sent
        r_known = await client.post(
            "/api/v1/recovery/request-email",
            json={"email": "real@estudio.com.br"},
            headers={"X-Forwarded-For": "10.0.0.2"},
        )
        assert r_known.status_code == 200
        assert r_known.json()["message"] == generic_msg
        assert len(mailer.sent) == 1

        # Per-email rate limit (3/15min even from different IPs)
        r2 = await client.post(
            "/api/v1/recovery/request-email",
            json={"email": "real@estudio.com.br"},
            headers={"X-Forwarded-For": "10.0.0.3"},
        )
        r3 = await client.post(
            "/api/v1/recovery/request-email",
            json={"email": "real@estudio.com.br"},
            headers={"X-Forwarded-For": "10.0.0.4"},
        )
        r4 = await client.post(
            "/api/v1/recovery/request-email",
            json={"email": "real@estudio.com.br"},
            headers={"X-Forwarded-For": "10.0.0.5"},
        )
        assert r2.status_code == 200
        assert r3.status_code == 200
        assert r4.status_code == 429

        # Per-IP rate limit (3/15min even across distinct non-existent emails -> no oracle)
        for idx in range(3):
            ok_resp = await client.post(
                "/api/v1/recovery/request-email",
                json={"email": f"user{idx}@outro.com.br"},
                headers={"X-Forwarded-For": "203.0.113.99"},
            )
            assert ok_resp.status_code == 200
        blocked_ip = await client.post(
            "/api/v1/recovery/request-email",
            json={"email": "user99@outro.com.br"},
            headers={"X-Forwarded-For": "203.0.113.99"},
        )
        assert blocked_ip.status_code == 429


async def test_recovery_exchange_atomic_single_use_excludes_expired_and_grants_access(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = _test_settings(tmp_path)
    storage = LocalStorageProvider(settings)
    mailer = CapturingEmailProvider()

    active_job, _ = await _seed_awaiting_payment_job(
        db_session,
        storage,
        email="cliente@estudio.com.br",
        filename="ativo.blend",
    )
    expired_job = RenderJob(
        customer_email="cliente@estudio.com.br",
        access_token_hash=hash_token(generate_access_token()),
        status=JobStatus.DONE.value,
        original_filename="expirado.blend",
        file_size_bytes=512,
        expires_at=datetime.now(UTC) - timedelta(hours=1),
    )
    db_session.add(expired_job)
    await db_session.commit()

    async with _build_client(
        db_session=db_session,
        settings=settings,
        email_provider=mailer,
    ) as client:
        req = await client.post(
            "/api/v1/recovery/request-email",
            json={"email": "cliente@estudio.com.br"},
        )
        assert req.status_code == 200
        assert len(mailer.sent) == 1

        links = extract_links(mailer.sent[0]["text_body"])
        assert len(links) == 1
        assert "/recuperar#code=" in links[0]
        raw_code = links[0].split("#code=", 1)[1]

        # Ensure DB stored only SHA-256 hash, never plaintext code
        row = (await db_session.execute(select(RecoveryToken))).scalar_one()
        assert row.token_hash == hash_token(raw_code)
        assert row.token_hash != raw_code

        # First exchange atomically consumes the token and returns active jobs only
        first_res = await client.post("/api/v1/recovery/exchange", json={"code": raw_code})
        assert first_res.status_code == 200
        # Second exchange with the same single-use code MUST fail with 400
        second_res = await client.post("/api/v1/recovery/exchange", json={"code": raw_code})
        assert second_res.status_code == 400

        payload = first_res.json()
        assert payload["email"] == "cliente@estudio.com.br"
        assert len(payload["jobs"]) == 1
        assert payload["jobs"][0]["job_id"] == str(active_job.id)
        assert payload["jobs"][0]["filename"] == "ativo.blend"
        new_token = payload["jobs"][0]["access_token"]

        # Returned fresh token grants immediate access to GET /api/v1/jobs/{id}
        job_resp = await client.get(
            f"/api/v1/jobs/{active_job.id}",
            headers={"X-Job-Token": new_token},
        )
        assert job_resp.status_code == 200
        assert job_resp.json()["original_filename"] == "ativo.blend"

        # Expired recovery token is rejected
        expired_code = generate_access_token()
        db_session.add(
            RecoveryToken(
                token_hash=hash_token(expired_code),
                email="cliente@estudio.com.br",
                expires_at=datetime.now(UTC) - timedelta(minutes=1),
            )
        )
        await db_session.commit()
        expired_resp = await client.post(
            "/api/v1/recovery/exchange",
            json={"code": expired_code},
        )
        assert expired_resp.status_code == 400


async def test_recovery_exchange_concurrent_sessions_allow_strictly_one_winner(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "concurrent_recovery.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )

    raw_code = generate_access_token()
    async with session_factory() as seed_session:
        job = RenderJob(
            customer_email="race@estudio.com.br",
            access_token_hash=hash_token(generate_access_token()),
            status=JobStatus.DONE.value,
            original_filename="race.blend",
            file_size_bytes=256,
            expires_at=datetime.now(UTC) + timedelta(hours=12),
        )
        seed_session.add(job)
        seed_session.add(
            RecoveryToken(
                token_hash=hash_token(raw_code),
                email="race@estudio.com.br",
                expires_at=datetime.now(UTC) + timedelta(minutes=15),
            )
        )
        await seed_session.commit()

    settings = _test_settings(tmp_path)
    app = create_app(settings=settings)

    async def _per_request_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as req_session:
            yield req_session

    app.dependency_overrides[get_db_session] = _per_request_db
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_email_provider] = lambda: CapturingEmailProvider()

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r1, r2 = await asyncio.gather(
                client.post("/api/v1/recovery/exchange", json={"code": raw_code}),
                client.post("/api/v1/recovery/exchange", json={"code": raw_code}),
            )
            assert sorted([r1.status_code, r2.status_code]) == [200, 400]
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# 5. Security headers middleware & M8 CORS PUT upload compatibility
# ---------------------------------------------------------------------------
async def test_security_headers_middleware_dev_vs_production(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    dev_settings = _test_settings(tmp_path, app_env="development")
    async with _build_client(db_session=db_session, settings=dev_settings) as client:
        resp = await client.get("/health")
        assert resp.status_code == 200
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["x-frame-options"] == "DENY"
        assert resp.headers["referrer-policy"] == "no-referrer"
        assert resp.headers["permissions-policy"] == "camera=(), microphone=(), geolocation=()"
        assert "strict-transport-security" not in resp.headers

    prod_settings = _test_settings(
        tmp_path,
        app_env="production",
        email_provider="resend",
        resend_api_key="re_dummy",
    )
    async with _build_client(
        db_session=db_session,
        settings=prod_settings,
        email_provider=CapturingEmailProvider(),
    ) as client:
        resp = await client.get("/health")
        assert resp.status_code == 200
        assert (
            resp.headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"
        )


async def test_m8_signed_content_length_put_works_with_browser_cors_preflight(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = _test_settings(tmp_path, app_env="development")
    blend_bytes = b"BLENDER-v305" + (b"\x00" * 1024)

    async with _build_client(db_session=db_session, settings=settings) as client:
        created_resp = await client.post(
            "/api/v1/jobs",
            json={
                "customer_email": "upload@estudio.com.br",
                "original_filename": "cena_m8.blend",
                "file_size_bytes": len(blend_bytes),
            },
        )
        assert created_resp.status_code == 201
        created = created_resp.json()
        upload_url = created["upload"]["url"]
        upload_headers = created["upload"]["headers"]
        assert f"cl={len(blend_bytes)}" in upload_url
        # Browser forbids manual XHR Content-Length header; must never be in headers dict
        assert all(k.lower() != "content-length" for k in upload_headers)

        rel_url = upload_url.replace("http://test", "")

        # Browser CORS preflight OPTIONS
        preflight = await client.options(
            rel_url,
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "PUT",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers.get("access-control-allow-origin") == "http://localhost:5173"
        assert preflight.headers.get("x-content-type-options") == "nosniff"

        # Browser PUT with exact declared size succeeds
        put_ok = await client.put(
            rel_url,
            content=blend_bytes,
            headers={
                "Origin": "http://localhost:5173",
                **upload_headers,
            },
        )
        assert put_ok.status_code == 200
        assert put_ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
        assert put_ok.headers.get("x-uploaded-bytes") == str(len(blend_bytes))

        # Confirm upload succeeds cleanly
        confirm = await client.post(
            f"/api/v1/jobs/{created['job_id']}/confirm-upload",
            headers={"X-Job-Token": created["access_token"]},
        )
        assert confirm.status_code == 200
        assert confirm.json()["file_size_bytes"] == len(blend_bytes)

        # Oversized body against signed cl= is rejected with 413
        put_oversized = await client.put(
            rel_url,
            content=blend_bytes + b"extra-bytes",
            headers=upload_headers,
        )
        assert put_oversized.status_code == 413


# ---------------------------------------------------------------------------
# 6. Watermark bottom-center badge placement (never overlaps bottom-right corner)
# ---------------------------------------------------------------------------
def test_watermark_badge_is_positioned_bottom_center_not_bottom_right(tmp_path: Path) -> None:
    src = tmp_path / "bright.png"
    dst = tmp_path / "preview.jpg"
    Image.new("RGB", (1280, 720), color=(220, 220, 220)).save(src, format="PNG")

    create_watermarked_preview(src, dst, max_width=1280)

    with Image.open(dst) as preview:
        width, height = preview.size
        assert (width, height) == (1280, 720)
        # Bottom-center (where the dark badge sits) should be significantly darker than bg (220)
        center_r, center_g, center_b = preview.getpixel((width // 2, height - 28))
        center_luma = (center_r + center_g + center_b) / 3.0
        # Bottom-right corner (where V3 .preview__frame::after L-mark sits) must stay bright
        corner_r, corner_g, corner_b = preview.getpixel((width - 28, height - 28))
        corner_luma = (corner_r + corner_g + corner_b) / 3.0

        assert center_luma < 175, (
            f"Expected dark PRÉVIA badge at bottom-center, got luma={center_luma}"
        )
        assert corner_luma > 205, (
            f"Expected clean bright bottom-right corner, got luma={corner_luma}"
        )
