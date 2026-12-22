"""Tests for Frente B: passwordless 6-digit OTP accounts, HttpOnly rf_session cookies,
session rotation, CSRF Origin validation, CORS_ORIGINS=* guard, anti-IDOR job claim,
dual job ownership authorization, and permanent account history after 24h cleanup.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_email_provider,
    get_payment_gateway,
    get_render_provider,
    get_storage_provider,
)
from app.core.config import Settings, get_settings
from app.core.security import generate_access_token, hash_otp_code, hash_token
from app.db.models import (
    AuthOtpCode,
    FrameStatus,
    JobFrame,
    JobStatus,
    Payment,
    PaymentMethod,
    PaymentStatus,
    RenderJob,
    User,
)
from app.db.session import get_db_session
from app.main import create_app
from app.providers.email.base import EmailProvider
from app.providers.email.dev_email import extract_otp_codes
from app.providers.payment.mock_pix import MockPixGateway
from app.providers.render.base import RenderProvider, WorkerRenderPayload
from app.providers.storage.local import LocalStorageProvider
from app.services.cleanup_service import CleanupService
from app.services.job_service import JobService
from app.services.payment_service import PaymentService
from app.services.reconcile_service import ReconcileService

TRUSTED_ORIGIN = "http://localhost:5173"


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

    def latest_otp(self) -> str:
        assert self.sent, "Expected at least one captured OTP email"
        codes = extract_otp_codes(self.sent[-1]["text_body"])
        assert codes, f"No 6-digit OTP found in email body: {self.sent[-1]['text_body']}"
        return codes[0]


class StubRenderProvider(RenderProvider):
    provider_name = "local"

    async def submit_render(self, payload: WorkerRenderPayload) -> str:
        return f"stub-{payload.job_id}"


def _auth_settings(tmp_path: Path, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "app_env": "test",
        "app_base_url": "http://test",
        "frontend_base_url": TRUSTED_ORIGIN,
        "cors_origins": TRUSTED_ORIGIN,
        "storage_provider": "local",
        "local_storage_dir": str(tmp_path / "storage"),
        "secret_key": "frente-b-test-secret-key-at-least-32-chars",
        "internal_cleanup_token": "frente-b-cleanup-token-24-chars",
        "payment_gateway": "mock",
        "email_provider": "dev",
        "auth_otp_ttl_minutes": 10,
        "auth_otp_max_attempts": 5,
        "auth_otp_rate_limit_max": 3,
        "auth_otp_rate_limit_window_minutes": 15,
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)  # type: ignore[call-arg]


def _build_client(
    *,
    db_session: AsyncSession,
    settings: Settings,
    mailer: CapturingEmailProvider | None = None,
) -> tuple[AsyncClient, CapturingEmailProvider, LocalStorageProvider]:
    app = create_app(settings=settings)
    storage = LocalStorageProvider(settings)
    gateway = MockPixGateway(settings)
    email_provider = mailer or CapturingEmailProvider()
    renderer = StubRenderProvider()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage
    app.dependency_overrides[get_payment_gateway] = lambda: gateway
    app.dependency_overrides[get_email_provider] = lambda: email_provider
    app.dependency_overrides[get_render_provider] = lambda: renderer

    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    return client, email_provider, storage


async def _login_via_otp(
    client: AsyncClient,
    mailer: CapturingEmailProvider,
    email: str,
    *,
    claim_jobs: list[dict[str, str]] | None = None,
    ip: str | None = None,
) -> dict[str, Any]:
    headers: dict[str, str] = {"Origin": TRUSTED_ORIGIN}
    if ip:
        headers["X-Forwarded-For"] = ip
    req_resp = await client.post(
        "/api/v1/auth/request-otp",
        json={"email": email},
        headers=headers,
    )
    assert req_resp.status_code == 200
    code = mailer.latest_otp()

    verify_resp = await client.post(
        "/api/v1/auth/verify-otp",
        json={"email": email, "code": code, "claim_jobs": claim_jobs or []},
        headers=headers,
    )
    assert verify_resp.status_code == 200
    return verify_resp.json()


# ---------------------------------------------------------------------------
# 1. Passwordless OTP happy path, HMAC storage, cookie flags, session rotation
# ---------------------------------------------------------------------------
async def test_otp_login_cookie_flags_session_rotation_and_logout(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = _auth_settings(tmp_path)
    client, mailer, _ = _build_client(db_session=db_session, settings=settings)

    async with client:
        # Unauthenticated /me returns 401
        unauth_me = await client.get("/api/v1/auth/me")
        assert unauth_me.status_code == 401

        req = await client.post(
            "/api/v1/auth/request-otp",
            json={"email": "Artista@Estudio.com.br"},
        )
        assert req.status_code == 200
        code = mailer.latest_otp()
        assert len(code) == 6 and code.isdigit()

        # Verify DB stores HMAC-SHA256 hash only, never plaintext 6-digit OTP
        otp_row = (await db_session.execute(select(AuthOtpCode))).scalar_one()
        assert otp_row.code_hash == hash_otp_code(
            "artista@estudio.com.br", code, settings.secret_key
        )
        assert otp_row.code_hash != code

        verify = await client.post(
            "/api/v1/auth/verify-otp",
            json={"email": "artista@estudio.com.br", "code": code},
        )
        assert verify.status_code == 200
        set_cookie = verify.headers.get("set-cookie", "")
        assert "rf_session=" in set_cookie
        assert "httponly" in set_cookie.lower()
        assert "samesite=lax" in set_cookie.lower()
        first_cookie = client.cookies.get("rf_session")
        assert first_cookie

        body = verify.json()
        assert body["user"]["email"] == "artista@estudio.com.br"
        assert body["user"]["credit_balance_centavos"] == 0

        # Reusing the same OTP must fail (single-use)
        replay = await client.post(
            "/api/v1/auth/verify-otp",
            json={"email": "artista@estudio.com.br", "code": code},
            headers={"Origin": TRUSTED_ORIGIN},
        )
        assert replay.status_code == 400

        # Authenticated /me succeeds via cookie
        me = await client.get("/api/v1/auth/me")
        assert me.status_code == 200
        assert me.json()["email"] == "artista@estudio.com.br"

        # Anti-session-fixation: logging in again rotates rf_session & revokes old cookie
        await _login_via_otp(client, mailer, "artista@estudio.com.br")
        second_cookie = client.cookies.get("rf_session")
        assert second_cookie and second_cookie != first_cookie

        # Old revoked cookie is rejected immediately
        client.cookies.set("rf_session", first_cookie)
        stale_me = await client.get("/api/v1/auth/me")
        assert stale_me.status_code == 401

        # Restore new cookie and logout cleanly (with valid Origin)
        client.cookies.set("rf_session", second_cookie)
        out = await client.post("/api/v1/auth/logout", headers={"Origin": TRUSTED_ORIGIN})
        assert out.status_code == 200
        after_out = await client.get("/api/v1/auth/me")
        assert after_out.status_code == 401


async def test_verify_otp_sets_secure_cookie_flag_in_production(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    prod_settings = _auth_settings(
        tmp_path,
        app_env="production",
        email_provider="resend",
        resend_api_key="re_dummy",
    )
    client, mailer, _ = _build_client(db_session=db_session, settings=prod_settings)

    async with client:
        req = await client.post("/api/v1/auth/request-otp", json={"email": "prod@estudio.com.br"})
        assert req.status_code == 200
        code = mailer.latest_otp()
        verify = await client.post(
            "/api/v1/auth/verify-otp",
            json={"email": "prod@estudio.com.br", "code": code},
        )
        assert verify.status_code == 200
        set_cookie = verify.headers.get("set-cookie", "").lower()
        assert "httponly" in set_cookie
        assert "secure" in set_cookie
        assert "samesite=lax" in set_cookie


# ---------------------------------------------------------------------------
# 2. OTP expiry, 5 failed attempts burning code, anti-enumeration & rate limit
# ---------------------------------------------------------------------------
async def test_otp_expired_and_five_wrong_attempts_burn_code(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = _auth_settings(tmp_path)
    client, mailer, _ = _build_client(db_session=db_session, settings=settings)

    # Seed an expired OTP directly
    expired_code = "123456"
    db_session.add(
        AuthOtpCode(
            email="exp@estudio.com.br",
            code_hash=hash_otp_code("exp@estudio.com.br", expired_code, settings.secret_key),
            attempts=0,
            max_attempts=5,
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
        )
    )
    await db_session.commit()

    async with client:
        exp_resp = await client.post(
            "/api/v1/auth/verify-otp",
            json={"email": "exp@estudio.com.br", "code": expired_code},
        )
        assert exp_resp.status_code == 400

        # Request a fresh valid OTP
        req = await client.post(
            "/api/v1/auth/request-otp",
            json={"email": "brute@estudio.com.br"},
        )
        assert req.status_code == 200
        real_code = mailer.latest_otp()
        wrong_code = "000000" if real_code != "000000" else "999999"

        # 5 wrong attempts burn the OTP
        for attempt in range(5):
            bad = await client.post(
                "/api/v1/auth/verify-otp",
                json={"email": "brute@estudio.com.br", "code": wrong_code},
            )
            assert bad.status_code == 400
            if attempt == 4:
                assert "5 tentativas" in bad.json()["detail"]

        # Even the REAL code is now rejected because the OTP was burned on attempt #5
        burned = await client.post(
            "/api/v1/auth/verify-otp",
            json={"email": "brute@estudio.com.br", "code": real_code},
        )
        assert burned.status_code == 400


async def test_otp_request_anti_enumeration_and_rate_limits(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = _auth_settings(tmp_path, trust_proxy_headers=True)
    db_session.add(User(email="existente@estudio.com.br", credit_balance_centavos=0))
    await db_session.commit()

    client, _, _ = _build_client(db_session=db_session, settings=settings)

    async with client:
        r_existing = await client.post(
            "/api/v1/auth/request-otp",
            json={"email": "existente@estudio.com.br"},
            headers={"X-Forwarded-For": "10.1.0.1"},
        )
        r_new = await client.post(
            "/api/v1/auth/request-otp",
            json={"email": "novo@estudio.com.br"},
            headers={"X-Forwarded-For": "10.1.0.2"},
        )
        assert r_existing.status_code == 200
        assert r_new.status_code == 200
        assert r_existing.json()["message"] == r_new.json()["message"]

        # Per-email cap: 3/15min across different IPs
        for idx in range(2):
            ok = await client.post(
                "/api/v1/auth/request-otp",
                json={"email": "existente@estudio.com.br"},
                headers={"X-Forwarded-For": f"10.1.0.{idx + 10}"},
            )
            assert ok.status_code == 200
        blocked_email = await client.post(
            "/api/v1/auth/request-otp",
            json={"email": "existente@estudio.com.br"},
            headers={"X-Forwarded-For": "10.1.0.99"},
        )
        assert blocked_email.status_code == 429

        # Per-IP cap: 3/15min across distinct emails
        for idx in range(3):
            ok = await client.post(
                "/api/v1/auth/request-otp",
                json={"email": f"ipuser{idx}@estudio.com.br"},
                headers={"X-Forwarded-For": "198.51.100.77"},
            )
            assert ok.status_code == 200
        blocked_ip = await client.post(
            "/api/v1/auth/request-otp",
            json={"email": "ipuser99@estudio.com.br"},
            headers={"X-Forwarded-For": "198.51.100.77"},
        )
        assert blocked_ip.status_code == 429


# ---------------------------------------------------------------------------
# 3. Anti-IDOR claim protection
# ---------------------------------------------------------------------------
async def test_anti_idor_claim_rules_and_rejection(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = _auth_settings(tmp_path)
    client, mailer, _ = _build_client(db_session=db_session, settings=settings)

    # Create a victim user owning a job
    victim_user = User(email="vitima@estudio.com.br", credit_balance_centavos=0)
    db_session.add(victim_user)
    await db_session.flush()

    same_email_tok = generate_access_token()
    same_email_job = RenderJob(
        customer_email="alice@estudio.com.br",
        access_token_hash=hash_token(same_email_tok),
        status=JobStatus.DONE.value,
        original_filename="alice_convidado.blend",
        file_size_bytes=512,
        expires_at=datetime.now(UTC) + timedelta(hours=12),
    )

    valid_other_tok = generate_access_token()
    valid_other_job = RenderJob(
        customer_email="outro@estudio.com.br",
        access_token_hash=hash_token(valid_other_tok),
        status=JobStatus.DONE.value,
        original_filename="outro_com_token_valido.blend",
        file_size_bytes=512,
        expires_at=datetime.now(UTC) + timedelta(hours=12),
    )

    unowned_victim_tok = generate_access_token()
    unowned_victim_job = RenderJob(
        customer_email="desconhecido@estudio.com.br",
        access_token_hash=hash_token(unowned_victim_tok),
        status=JobStatus.DONE.value,
        original_filename="alvo_idor_sem_dono.blend",
        file_size_bytes=512,
        expires_at=datetime.now(UTC) + timedelta(hours=12),
    )

    owned_victim_tok = generate_access_token()
    owned_victim_job = RenderJob(
        user_id=victim_user.id,
        customer_email="vitima@estudio.com.br",
        access_token_hash=hash_token(owned_victim_tok),
        status=JobStatus.DONE.value,
        original_filename="alvo_idor_ja_tem_dono.blend",
        file_size_bytes=512,
        expires_at=datetime.now(UTC) + timedelta(hours=12),
    )

    db_session.add_all(
        [same_email_job, valid_other_job, unowned_victim_job, owned_victim_job]
    )
    await db_session.commit()

    async with client:
        login_res = await _login_via_otp(
            client,
            mailer,
            "alice@estudio.com.br",
            claim_jobs=[
                # Valid token for unowned job -> allowed
                {"job_id": str(valid_other_job.id), "access_token": valid_other_tok},
                # Forged token for unowned victim job -> MUST be rejected (IDOR)
                {"job_id": str(unowned_victim_job.id), "access_token": "token-falso-atacante"},
                # Even with valid token, already owned by victim_user -> MUST be rejected (IDOR)
                {"job_id": str(owned_victim_job.id), "access_token": owned_victim_tok},
            ],
        )

        claimed = set(login_res["claimed_job_ids"])
        assert str(same_email_job.id) in claimed
        assert str(valid_other_job.id) in claimed
        assert str(unowned_victim_job.id) not in claimed
        assert str(owned_victim_job.id) not in claimed
        assert login_res["rejected_claim_count"] == 2

        await db_session.refresh(unowned_victim_job)
        await db_session.refresh(owned_victim_job)
        assert unowned_victim_job.user_id is None
        assert owned_victim_job.user_id == victim_user.id

        # Alice cannot read victim's jobs via cookie
        r_idor_1 = await client.get(f"/api/v1/jobs/{unowned_victim_job.id}")
        r_idor_2 = await client.get(f"/api/v1/jobs/{owned_victim_job.id}")
        assert r_idor_1.status_code == 403
        assert r_idor_2.status_code == 403

        # Alice CAN read her claimed jobs via cookie WITHOUT X-Job-Token!
        r_own_1 = await client.get(f"/api/v1/jobs/{same_email_job.id}")
        r_own_2 = await client.get(f"/api/v1/jobs/{valid_other_job.id}")
        assert r_own_1.status_code == 200
        assert r_own_2.status_code == 200


# ---------------------------------------------------------------------------
# 4. CSRF protection on cookie-authenticated mutations & CORS_ORIGINS=* guard
# ---------------------------------------------------------------------------
async def test_csrf_rejects_missing_or_evil_origin_when_cookie_present(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = _auth_settings(tmp_path)
    client, mailer, _ = _build_client(db_session=db_session, settings=settings)

    async with client:
        # Guest (no cookie) creating a job without Origin header still works (guest flow intact)
        guest_create = await client.post(
            "/api/v1/jobs",
            json={
                "customer_email": "guest@estudio.com.br",
                "original_filename": "convidado.blend",
                "file_size_bytes": 1024,
            },
        )
        assert guest_create.status_code == 201

        # Now authenticate -> client holds rf_session cookie
        await _login_via_otp(client, mailer, "logado@estudio.com.br")

        # Mutating POST with cookie and NO Origin/Referer -> 403 CSRF
        no_origin = await client.post(
            "/api/v1/jobs",
            json={
                "customer_email": "logado@estudio.com.br",
                "original_filename": "sem_origem.blend",
                "file_size_bytes": 1024,
            },
        )
        assert no_origin.status_code == 403
        assert "CSRF" in no_origin.json()["detail"]

        # Mutating POST with evil Origin -> 403 CSRF
        evil_origin = await client.post(
            "/api/v1/auth/logout",
            headers={"Origin": "https://attacker.example"},
        )
        assert evil_origin.status_code == 403

        # Mutating POST with null Origin (sandboxed iframe) -> 403 CSRF
        null_origin = await client.post(
            "/api/v1/auth/logout",
            headers={"Origin": "null"},
        )
        assert null_origin.status_code == 403

        # Mutating POST with trusted Origin -> succeeds and sets job.user_id automatically!
        ok_create = await client.post(
            "/api/v1/jobs",
            json={
                "customer_email": "logado@estudio.com.br",
                "original_filename": "autenticado.blend",
                "file_size_bytes": 1024,
            },
            headers={"Origin": TRUSTED_ORIGIN},
        )
        assert ok_create.status_code == 201
        created_job_id = uuid.UUID(ok_create.json()["job_id"])

        created_row = (
            await db_session.execute(select(RenderJob).where(RenderJob.id == created_job_id))
        ).scalar_one()
        assert created_row.user_id is not None

        # Owner can GET /api/v1/jobs/{id} purely with cookie (NO X-Job-Token header!)
        get_via_cookie = await client.get(f"/api/v1/jobs/{created_job_id}")
        assert get_via_cookie.status_code == 200
        assert get_via_cookie.json()["original_filename"] == "autenticado.blend"


def test_runtime_security_blocks_wildcard_cors_origins(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in (
        "CORS_ORIGINS",
        "SECRET_KEY",
        "INTERNAL_CLEANUP_TOKEN",
        "STORAGE_PROVIDER",
        "RENDER_PROVIDER",
        "PAYMENT_GATEWAY",
        "EMAIL_PROVIDER",
        "RESEND_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)

    wildcard_prod = _auth_settings(
        tmp_path,
        app_env="production",
        app_base_url="https://api.renderfarm.com.br",
        storage_provider="r2",
        render_provider="modal",
        payment_gateway="mercadopago",
        mercadopago_access_token="APP_USR-live",
        mercadopago_webhook_secret="wh-live",
        email_provider="resend",
        resend_api_key="re_live_123",
        cors_origins="*",
    )
    with pytest.raises(RuntimeError, match="CORS_ORIGINS"):
        wildcard_prod.validate_runtime_security()


# ---------------------------------------------------------------------------
# 5. Paginated Account History & Metadata Preserved after 24h Cleanup EXPIRED
# ---------------------------------------------------------------------------
async def test_account_history_preserves_metadata_after_cleanup_and_paginates(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = _auth_settings(tmp_path)
    client, mailer, storage = _build_client(db_session=db_session, settings=settings)

    async with client:
        # Unauthenticated /account/jobs -> 401
        assert (await client.get("/api/v1/account/jobs")).status_code == 401

        login_data = await _login_via_otp(client, mailer, "historico@estudio.com.br")
        user_id = uuid.UUID(login_data["user"]["id"])

        now = datetime.now(UTC)

        # Job 1: DONE and expired >24h ago (will be cleaned up by CleanupService)
        old_job_id = uuid.uuid4()
        old_input_key = f"jobs/{old_job_id}/input.blend"
        old_zip_key = f"jobs/{old_job_id}/output/render_{old_job_id}.zip"
        for key in (old_input_key, old_zip_key):
            p = storage.resolve_safe_path(key)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"zip-bytes")

        old_done_job = RenderJob(
            id=old_job_id,
            user_id=user_id,
            payment_method=PaymentMethod.PIX_DIRECT.value,
            customer_email="historico@estudio.com.br",
            access_token_hash=hash_token(generate_access_token()),
            status=JobStatus.DONE.value,
            original_filename="campanha_antiga.blend",
            file_size_bytes=4096,
            r2_input_key=old_input_key,
            r2_output_key=old_zip_key,
            quoted_price_cents=1290,
            inspection_json={"total_frames": 24},
            expires_at=now - timedelta(hours=3),
            created_at=now - timedelta(hours=27),
        )
        # Job 2: Active DONE within 24h window
        recent_job_id = uuid.uuid4()
        recent_zip_key = f"jobs/{recent_job_id}/output/render_{recent_job_id}.zip"
        rp = storage.resolve_safe_path(recent_zip_key)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_bytes(b"recent-zip")

        recent_done_job = RenderJob(
            id=recent_job_id,
            user_id=user_id,
            payment_method=PaymentMethod.PIX_DIRECT.value,
            customer_email="historico@estudio.com.br",
            access_token_hash=hash_token(generate_access_token()),
            status=JobStatus.DONE.value,
            original_filename="cena_recente.blend",
            file_size_bytes=2048,
            r2_output_key=recent_zip_key,
            quoted_price_cents=490,
            inspection_json={"total_frames": 15},
            expires_at=now + timedelta(hours=18),
            created_at=now - timedelta(hours=2),
        )

        db_session.add_all([old_done_job, recent_done_job])
        await db_session.flush()

        db_session.add_all(
            [
                JobFrame(
                    job_id=old_job_id,
                    frame_number=1,
                    status=FrameStatus.RENDERED.value,
                ),
                Payment(
                    job_id=old_job_id,
                    gateway="mock",
                    external_payment_id=f"mock-{old_job_id}",
                    amount_cents=1290,
                    status=PaymentStatus.APPROVED.value,
                    paid_at=now - timedelta(hours=27),
                ),
                Payment(
                    job_id=recent_job_id,
                    gateway="mock",
                    external_payment_id=f"mock-{recent_job_id}",
                    amount_cents=490,
                    status=PaymentStatus.APPROVED.value,
                    paid_at=now - timedelta(hours=2),
                ),
            ]
        )
        await db_session.commit()

        # Run 24h cleanup: deletes storage artifacts & marks EXPIRED, preserving DB metadata!
        cleanup = CleanupService(session=db_session, storage=storage)
        clean_res = await cleanup.cleanup_expired_jobs(now=now)
        assert clean_res.expired_jobs_count == 1
        assert str(old_job_id) in clean_res.expired_job_ids
        assert await storage.get_object_size(old_zip_key) is None
        assert await storage.get_object_size(recent_zip_key) is not None

        # ReconcileService must NEVER auto-refund a delivered DONE -> EXPIRED job!
        job_svc = JobService(
            session=db_session,
            storage=storage,
            settings=settings,
            render_provider=StubRenderProvider(),
            email_provider=mailer,
        )
        gateway = MockPixGateway(settings)
        pay_svc = PaymentService(
            session=db_session,
            gateway=gateway,
            job_service=job_svc,
            settings=settings,
            email_provider=mailer,
        )
        reconciler = ReconcileService(
            session=db_session,
            settings=settings,
            job_service=job_svc,
            payment_service=pay_svc,
            render_provider=StubRenderProvider(),
            payment_gateway=gateway,
            email_provider=mailer,
        )
        rec = await reconciler.reconcile(now=now)
        assert rec.refunded_payments == 0

        # Account history returns BOTH jobs with accurate availability & preserved metadata
        page1 = await client.get("/api/v1/account/jobs?page=1&page_size=1")
        assert page1.status_code == 200
        p1_data = page1.json()
        assert p1_data["total"] == 2
        assert p1_data["total_pages"] == 2
        assert len(p1_data["items"]) == 1
        newest = p1_data["items"][0]
        assert newest["id"] == str(recent_job_id)
        assert newest["files_available"] is True
        assert newest["output_download_url"] is not None
        assert newest["payment_method"] == "pix_direct"
        assert newest["paid_amount_cents"] == 490

        page2 = await client.get("/api/v1/account/jobs?page=2&page_size=1")
        assert page2.status_code == 200
        expired_item = page2.json()["items"][0]
        assert expired_item["id"] == str(old_job_id)
        assert expired_item["status"] == "EXPIRED"
        assert expired_item["original_filename"] == "campanha_antiga.blend"
        assert expired_item["paid_amount_cents"] == 1290
        assert expired_item["payment_method"] == "pix_direct"
        assert expired_item["files_available"] is False
        assert expired_item["had_delivered_output"] is True
        assert expired_item["output_download_url"] is None

        # Opening expired job detail via cookie works and does NOT expose a dead download URL
        expired_detail = await client.get(f"/api/v1/jobs/{old_job_id}")
        assert expired_detail.status_code == 200
        assert expired_detail.json()["output_download_url"] is None


async def test_users_credit_balance_check_constraint_blocks_negative(
    db_session: AsyncSession,
) -> None:
    db_session.add(User(email="neg@estudio.com.br", credit_balance_centavos=-1))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()
