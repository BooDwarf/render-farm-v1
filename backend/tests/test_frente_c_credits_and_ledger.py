"""Financial integrity and concurrency tests for Frente C:
- Append-only credit_ledger_entries & integer centavos
- Idempotent Pix credit topups (duplicate webhook NEVER credits twice)
- Dev-only mock-approve blocked outside APP_ENV=development
- Concurrent race of 2 jobs competing for the same balance (strictly 1 passes, balance >= 0)
- Job payment with credits + failure triggering automatic ledger refund via ReconcileService
  WITHOUT ever calling PaymentGateway.refund_payment
- Proportional partial refund on PAUSED_BUDGET_CAP + partial unique indexes preventing double refund
- Pending credit_topups >15s synced by ReconcileService
- Account history reporting payment_method + refund info
- Guest direct Pix job flow completely unaffected
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError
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
    CreditLedgerEntry,
    CreditLedgerEntryType,
    CreditTopup,
    CreditTopupStatus,
    FrameStatus,
    JobFrame,
    JobStatus,
    PaymentMethod,
    RenderJob,
    User,
    UserSession,
)
from app.db.session import get_db_session
from app.main import create_app
from app.providers.email.base import EmailProvider
from app.providers.payment.mock_pix import MockPixGateway
from app.providers.render.base import RenderProvider, WorkerRenderPayload
from app.providers.storage.local import LocalStorageProvider
from app.schemas.worker import WorkerCompleteCallbackRequest
from app.services.credit_service import CreditService, calculate_proportional_refund_centavos
from app.services.job_service import JobService
from app.services.payment_service import PaymentService
from app.services.reconcile_service import ReconcileService

TRUSTED_ORIGIN = "http://localhost:5173"


class QuietEmailProvider(EmailProvider):
    provider_name = "quiet"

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
        self.sent.append({"to_email": to_email, "subject": subject, "text_body": text_body})


class StubRenderProvider(RenderProvider):
    provider_name = "local"

    def __init__(self) -> None:
        self.submitted: list[WorkerRenderPayload] = []

    async def submit_render(self, payload: WorkerRenderPayload) -> str:
        self.submitted.append(payload)
        return f"stub-{len(self.submitted)}"


class SpyMockPixGateway(MockPixGateway):
    """Wraps MockPixGateway to verify refund_payment is NEVER invoked for credit-paid jobs."""

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.refund_calls: list[str] = []

    async def refund_payment(
        self,
        external_payment_id: str,
        *,
        amount_cents: int | None = None,
        idempotency_key: str | None = None,
    ) -> Any:
        self.refund_calls.append(external_payment_id)
        return await super().refund_payment(
            external_payment_id,
            amount_cents=amount_cents,
            idempotency_key=idempotency_key,
        )


def _credits_settings(tmp_path: Path, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "app_env": "development",
        "app_base_url": "http://test",
        "frontend_base_url": TRUSTED_ORIGIN,
        "cors_origins": TRUSTED_ORIGIN,
        "storage_provider": "local",
        "local_storage_dir": str(tmp_path / "storage"),
        "secret_key": "frente-c-test-secret-key-at-least-32-chars",
        "internal_cleanup_token": "frente-c-cleanup-token-24-chars",
        "payment_gateway": "mock",
        "email_provider": "dev",
        "enable_card_payments": False,
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)  # type: ignore[call-arg]


async def _seed_user_and_cookie(
    db_session: AsyncSession,
    *,
    email: str = "carteira@estudio.com.br",
    balance_centavos: int = 0,
) -> tuple[User, str]:
    user = User(email=email, credit_balance_centavos=balance_centavos)
    db_session.add(user)
    await db_session.flush()

    raw_cookie = generate_access_token()
    db_session.add(
        UserSession(
            user_id=user.id,
            session_token_hash=hash_token(raw_cookie),
            expires_at=datetime.now(UTC) + timedelta(days=30),
        )
    )
    await db_session.commit()
    return user, raw_cookie


async def _seed_awaiting_job(
    db_session: AsyncSession,
    storage: LocalStorageProvider,
    *,
    user_id: uuid.UUID | None,
    email: str = "carteira@estudio.com.br",
    filename: str = "cena.blend",
    quoted_price_cents: int = 500,
    total_frames: int = 10,
) -> tuple[RenderJob, str]:
    job_id = uuid.uuid4()
    raw_token = generate_access_token()
    input_key = f"jobs/{job_id}/input.blend"
    p = storage.resolve_safe_path(input_key)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"BLENDER17-01v0503" + b"\x00" * 64)

    job = RenderJob(
        id=job_id,
        user_id=user_id,
        customer_email=email,
        access_token_hash=hash_token(raw_token),
        status=JobStatus.AWAITING_PAYMENT.value,
        original_filename=filename,
        file_size_bytes=81,
        r2_input_key=input_key,
        frame_start=1,
        frame_end=total_frames,
        quoted_price_cents=quoted_price_cents,
        max_budget_sec=120.0,
        inspection_json={
            "render_engine": "CYCLES",
            "frame_start": 1,
            "frame_end": total_frames,
            "frame_step": 1,
            "total_frames": total_frames,
            "effective_output_format": "PNG",
        },
        expires_at=datetime.now(UTC) + timedelta(hours=24),
    )
    db_session.add(job)
    for num in range(1, total_frames + 1):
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


def _make_client(
    *,
    db_session: AsyncSession,
    settings: Settings,
    gateway: MockPixGateway | None = None,
    renderer: StubRenderProvider | None = None,
    mailer: QuietEmailProvider | None = None,
) -> tuple[AsyncClient, LocalStorageProvider, MockPixGateway, StubRenderProvider]:
    app = create_app(settings=settings)
    storage = LocalStorageProvider(settings)
    gw = gateway or SpyMockPixGateway(settings)
    rend = renderer or StubRenderProvider()
    mail = mailer or QuietEmailProvider()

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage
    app.dependency_overrides[get_payment_gateway] = lambda: gw
    app.dependency_overrides[get_render_provider] = lambda: rend
    app.dependency_overrides[get_email_provider] = lambda: mail

    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    return client, storage, gw, rend


# ---------------------------------------------------------------------------
# 1. Idempotent Pix topup via webhook (duplicate webhook NEVER credits 2x)
#    + dev-only mock-approve blocked outside development
# ---------------------------------------------------------------------------
async def test_pix_topup_idempotent_duplicate_webhook_and_ledger_balance(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = _credits_settings(tmp_path, app_env="development")
    user, cookie = await _seed_user_and_cookie(db_session, balance_centavos=0)
    client, _, gw, _ = _make_client(db_session=db_session, settings=settings)

    async with client:
        client.cookies.set("rf_session", cookie)

        # Reject amount below R$ 10,00 (1000 centavos)
        too_low = await client.post(
            "/api/v1/credits/topups/pix",
            json={"amount_centavos": 500},
            headers={"Origin": TRUSTED_ORIGIN},
        )
        assert too_low.status_code == 422

        # Create R$ 50,00 (5000 centavos) topup
        created_resp = await client.post(
            "/api/v1/credits/topups/pix",
            json={"amount_centavos": 5000},
            headers={"Origin": TRUSTED_ORIGIN},
        )
        assert created_resp.status_code == 201
        topup = created_resp.json()
        assert topup["status"] == "PENDING"
        assert topup["amount_centavos"] == 5000
        ext_id = topup["external_payment_id"]

        # Send signed Pix webhook from gateway server (no user session cookie!) -> credits +5000
        wh_payload = json.dumps(
            {
                "event_id": f"evt-topup-{ext_id}",
                "external_payment_id": ext_id,
                "status": "APPROVED",
            }
        ).encode("utf-8")
        wh_headers = {
            "Content-Type": "application/json",
            "X-Mock-Signature": gw.sign_payload(wh_payload),
        }
        client.cookies.clear()
        wh1 = await client.post(
            "/api/v1/webhooks/pix/mock",
            content=wh_payload,
            headers=wh_headers,
        )
        assert wh1.status_code == 200
        assert wh1.json()["status"] == "processed"

        # Duplicate webhook with SAME event_id -> ignored
        wh2 = await client.post(
            "/api/v1/webhooks/pix/mock",
            content=wh_payload,
            headers=wh_headers,
        )
        assert wh2.status_code == 200
        assert wh2.json()["status"] == "duplicate_ignored"

        # Second webhook with DIFFERENT event_id for the same external_payment_id -> idempotent!
        wh3_payload = json.dumps(
            {
                "event_id": f"evt-topup-different-{ext_id}",
                "external_payment_id": ext_id,
                "status": "APPROVED",
            }
        ).encode("utf-8")
        wh3 = await client.post(
            "/api/v1/webhooks/pix/mock",
            content=wh3_payload,
            headers={
                "Content-Type": "application/json",
                "X-Mock-Signature": gw.sign_payload(wh3_payload),
            },
        )
        assert wh3.status_code == 200

        # Restore user session cookie for authenticated sync/balance/ledger checks
        client.cookies.set("rf_session", cookie)

        # Manual sync call also stays idempotent
        sync_resp = await client.post(
            f"/api/v1/credits/topups/{topup['id']}/sync",
            headers={"Origin": TRUSTED_ORIGIN},
        )
        assert sync_resp.status_code == 200
        assert sync_resp.json()["status"] == "PAID"
        assert sync_resp.json()["credit_balance_centavos"] == 5000

        # Verify balance == 5000 and strictly 1 ledger entry
        bal = await client.get("/api/v1/credits/balance")
        assert bal.status_code == 200
        assert bal.json()["credit_balance_centavos"] == 5000
        assert bal.json()["enable_card_payments"] is False

        ledger = await client.get("/api/v1/credits/ledger")
        assert ledger.status_code == 200
        items = ledger.json()["items"]
        assert len(items) == 1
        assert items[0]["entry_type"] == "TOPUP_PIX"
        assert items[0]["amount_centavos"] == 5000
        assert items[0]["balance_after_centavos"] == 5000


async def test_topup_mock_approve_allowed_in_dev_and_blocked_outside_dev(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    user, cookie = await _seed_user_and_cookie(db_session, balance_centavos=0)

    # Allowed in APP_ENV=development
    dev_settings = _credits_settings(tmp_path, app_env="development")
    dev_client, _, _, _ = _make_client(db_session=db_session, settings=dev_settings)
    async with dev_client:
        dev_client.cookies.set("rf_session", cookie)
        t_resp = await dev_client.post(
            "/api/v1/credits/topups/pix",
            json={"amount_centavos": 2000},
            headers={"Origin": TRUSTED_ORIGIN},
        )
        assert t_resp.status_code == 201
        topup_id = t_resp.json()["id"]

        ok_mock = await dev_client.post(
            f"/api/v1/credits/topups/{topup_id}/mock-approve",
            headers={"Origin": TRUSTED_ORIGIN},
        )
        assert ok_mock.status_code == 200
        assert ok_mock.json()["status"] == "PAID"
        assert ok_mock.json()["credit_balance_centavos"] == 2000

    # Blocked in test, staging, and production
    for env_name in ("test", "staging", "production"):
        blocked_settings = _credits_settings(tmp_path, app_env=env_name)
        blocked_client, _, _, _ = _make_client(db_session=db_session, settings=blocked_settings)
        async with blocked_client:
            blocked_client.cookies.set("rf_session", cookie)
            t2 = await blocked_client.post(
                "/api/v1/credits/topups/pix",
                json={"amount_centavos": 2000},
                headers={"Origin": TRUSTED_ORIGIN},
            )
            assert t2.status_code == 201
            denied = await blocked_client.post(
                f"/api/v1/credits/topups/{t2.json()['id']}/mock-approve",
                headers={"Origin": TRUSTED_ORIGIN},
            )
            assert denied.status_code == 403


# ---------------------------------------------------------------------------
# 2. Concurrent race: 2 jobs simultaneously spending the SAME balance
#    Strictly 1 succeeds, 1 gets 409 InsufficientCreditsError, balance >= 0!
# ---------------------------------------------------------------------------
async def test_concurrent_two_jobs_spending_same_balance_allows_strictly_one(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "concurrent_credits.db"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_file.as_posix()}",
        echo=False,
        connect_args={"timeout": 30},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )

    settings = _credits_settings(tmp_path, app_env="test")
    storage = LocalStorageProvider(settings)

    # Seed user with R$ 6,00 (600 centavos) and TWO jobs each costing R$ 5,00 (500 centavos)
    async with session_factory() as seed:
        user, cookie = await _seed_user_and_cookie(
            seed,
            email="corrida@estudio.com.br",
            balance_centavos=600,
        )
        job1, _ = await _seed_awaiting_job(
            seed,
            storage,
            user_id=user.id,
            email=user.email,
            filename="job_a.blend",
            quoted_price_cents=500,
        )
        job2, _ = await _seed_awaiting_job(
            seed,
            storage,
            user_id=user.id,
            email=user.email,
            filename="job_b.blend",
            quoted_price_cents=500,
        )
        user_id = user.id
        job1_id, job2_id = job1.id, job2.id

    app = create_app(settings=settings)
    renderer = StubRenderProvider()

    async def _per_req_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as req_sess:
            yield req_sess

    app.dependency_overrides[get_db_session] = _per_req_db
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_storage_provider] = lambda: storage
    app.dependency_overrides[get_payment_gateway] = lambda: SpyMockPixGateway(settings)
    app.dependency_overrides[get_render_provider] = lambda: renderer
    app.dependency_overrides[get_email_provider] = lambda: QuietEmailProvider()

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            client.cookies.set("rf_session", cookie)
            r1, r2 = await asyncio.gather(
                client.post(
                    f"/api/v1/jobs/{job1_id}/pay-with-credits",
                    headers={"Origin": TRUSTED_ORIGIN},
                ),
                client.post(
                    f"/api/v1/jobs/{job2_id}/pay-with-credits",
                    headers={"Origin": TRUSTED_ORIGIN},
                ),
            )
            assert sorted([r1.status_code, r2.status_code]) == [200, 409]

        async with session_factory() as verify_sess:
            refreshed_user = (
                await verify_sess.execute(select(User).where(User.id == user_id))
            ).scalar_one()
            # Exactly 100 centavos left (600 - 500), NEVER negative!
            assert refreshed_user.credit_balance_centavos == 100

            holds = list(
                (
                    await verify_sess.execute(
                        select(CreditLedgerEntry).where(
                            CreditLedgerEntry.user_id == user_id,
                            CreditLedgerEntry.entry_type == CreditLedgerEntryType.JOB_HOLD.value,
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(holds) == 1
            assert holds[0].amount_centavos == -500
            assert holds[0].balance_after_centavos == 100
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# 3. Credit-paid job failure -> automatic ledger refund by ReconcileService
#    (NEVER calls PaymentGateway.refund_payment!) + pending topup sync
# ---------------------------------------------------------------------------
async def test_credit_paid_job_failure_refunded_in_ledger_by_reconciler_without_gateway_refund(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = _credits_settings(tmp_path, app_env="test")
    user, cookie = await _seed_user_and_cookie(db_session, balance_centavos=2000)
    spy_gw = SpyMockPixGateway(settings)
    client, storage, _, renderer = _make_client(
        db_session=db_session,
        settings=settings,
        gateway=spy_gw,
    )

    job, _ = await _seed_awaiting_job(
        db_session,
        storage,
        user_id=user.id,
        email=user.email,
        filename="falha_creditos.blend",
        quoted_price_cents=1200,
        total_frames=10,
    )

    async with client:
        client.cookies.set("rf_session", cookie)

        pay = await client.post(
            f"/api/v1/jobs/{job.id}/pay-with-credits",
            headers={"Origin": TRUSTED_ORIGIN},
        )
        assert pay.status_code == 200
        assert pay.json()["payment_method"] == "credits"
        assert pay.json()["balance_after_centavos"] == 800

        # Simulate stuck worker past max_budget_sec + grace so ReconcileService fails & refunds it
        await db_session.refresh(job)
        job.updated_at = datetime.now(UTC) - timedelta(hours=3)
        await db_session.commit()

        # Also seed a PENDING credit_topup older than 15s that got paid on gateway
        old_topup = CreditTopup(
            user_id=user.id,
            amount_centavos=3000,
            gateway="mock",
            payment_method="pix",
            external_payment_id=f"mock-topup-sync-{uuid.uuid4().hex[:8]}",
            status=CreditTopupStatus.PENDING.value,
            idempotency_key=f"sync-topup-{uuid.uuid4().hex}",
            created_at=datetime.now(UTC) - timedelta(seconds=60),
        )
        db_session.add(old_topup)
        await db_session.commit()
        assert old_topup.external_payment_id is not None
        MockPixGateway.mark_approved(old_topup.external_payment_id)

        job_svc = JobService(
            session=db_session,
            storage=storage,
            settings=settings,
            render_provider=renderer,
            email_provider=QuietEmailProvider(),
        )
        pay_svc = PaymentService(
            session=db_session,
            gateway=spy_gw,
            job_service=job_svc,
            settings=settings,
            email_provider=QuietEmailProvider(),
        )
        reconciler = ReconcileService(
            session=db_session,
            settings=settings,
            job_service=job_svc,
            payment_service=pay_svc,
            render_provider=renderer,
            payment_gateway=spy_gw,
            email_provider=QuietEmailProvider(),
        )
        rec = await reconciler.reconcile()

        assert rec.failed_stuck_jobs == 1
        assert rec.refunded_credit_jobs == 1
        assert rec.synced_topups == 1
        # CRITICAL: Mercado Pago / gateway refund_payment MUST NEVER be called for credit jobs!
        assert spy_gw.refund_calls == []

        # Second reconcile run is 100% idempotent (zero double refund / zero double topup credit)
        rec2 = await reconciler.reconcile()
        assert rec2.refunded_credit_jobs == 0
        assert rec2.synced_topups == 0

        # Final balance: 800 + 1200 (job refund) + 3000 (topup sync) == 5000 centavos
        bal = await client.get("/api/v1/credits/balance")
        assert bal.json()["credit_balance_centavos"] == 5000

        # Account history shows payment_method == "credits" + full refund of 1200 centavos
        hist = await client.get("/api/v1/account/jobs")
        assert hist.status_code == 200
        item = hist.json()["items"][0]
        assert item["payment_method"] == "credits"
        assert item["refunded_amount_cents"] == 1200
        assert item["refund_type"] == "full"


# ---------------------------------------------------------------------------
# 4. Proportional partial refund on PAUSED_BUDGET_CAP + partial unique indexes
# ---------------------------------------------------------------------------
async def test_paused_budget_cap_issues_proportional_credit_refund_and_prevents_duplicates(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    # Pure integer math verification
    assert calculate_proportional_refund_centavos(
        quoted_price_centavos=1000, total_frames=10, rendered_frames=4
    ) == (CreditLedgerEntryType.JOB_PARTIAL_REFUND.value, 600)
    assert calculate_proportional_refund_centavos(
        quoted_price_centavos=1000, total_frames=10, rendered_frames=0
    ) == (CreditLedgerEntryType.JOB_REFUND.value, 1000)
    assert calculate_proportional_refund_centavos(
        quoted_price_centavos=1000, total_frames=10, rendered_frames=10
    ) == (None, 0)

    settings = _credits_settings(tmp_path, app_env="test")
    user, cookie = await _seed_user_and_cookie(db_session, balance_centavos=1500)
    client, storage, spy_gw, renderer = _make_client(db_session=db_session, settings=settings)

    job, _ = await _seed_awaiting_job(
        db_session,
        storage,
        user_id=user.id,
        email=user.email,
        filename="teto_parcial.blend",
        quoted_price_cents=1000,
        total_frames=10,
    )

    async with client:
        client.cookies.set("rf_session", cookie)
        pay = await client.post(
            f"/api/v1/jobs/{job.id}/pay-with-credits",
            headers={"Origin": TRUSTED_ORIGIN},
        )
        assert pay.status_code == 200
        assert pay.json()["balance_after_centavos"] == 500

        # Mark 4 of 10 frames rendered before budget cap triggers
        frames = list(
            (await db_session.execute(select(JobFrame).where(JobFrame.job_id == job.id)))
            .scalars()
            .all()
        )
        for f in frames:
            if f.frame_number <= 4:
                f.status = FrameStatus.RENDERED.value
        await db_session.commit()

        job_svc = JobService(
            session=db_session,
            storage=storage,
            settings=settings,
            render_provider=renderer,
            email_provider=QuietEmailProvider(),
        )
        completed = await job_svc.handle_worker_complete_callback(
            job.id,
            WorkerCompleteCallbackRequest(
                mode="full",
                outcome="PAUSED_BUDGET_CAP",
                output_zip_key=f"jobs/{job.id}/output/render_{job.id}.zip",
            ),
        )
        assert completed.status == JobStatus.PAUSED_BUDGET_CAP.value

        # 6 unrendered of 10 frames => 600 centavos proportional refund -> balance 500 + 600 = 1100
        bal = await client.get("/api/v1/credits/balance")
        assert bal.json()["credit_balance_centavos"] == 1100

        # Account history shows partial refund of 600 centavos + partial zip preserved
        hist = await client.get("/api/v1/account/jobs")
        item = hist.json()["items"][0]
        assert item["payment_method"] == "credits"
        assert item["refunded_amount_cents"] == 600
        assert item["refund_type"] == "partial"
        assert item["files_available"] is True

        user_id = user.id
        job_id = job.id

        # Partial unique index uq_credit_ledger_job_refund blocks any 2nd refund row at DB level
        db_session.add(
            CreditLedgerEntry(
                user_id=user_id,
                entry_type=CreditLedgerEntryType.JOB_REFUND.value,
                amount_centavos=400,
                balance_after_centavos=1500,
                job_id=job_id,
                idempotency_key=f"duplicate-refund-attempt-{job_id}",
            )
        )
        with pytest.raises(IntegrityError):
            await db_session.commit()
        await db_session.rollback()

        # Verify CHARGEBACK_REVERSAL is supported in ledger without going negative
        credit_svc = CreditService(
            session=db_session,
            settings=settings,
            gateway=spy_gw,
            email_provider=QuietEmailProvider(),
        )
        cb_entry = await credit_svc.record_chargeback_reversal(
            user_id=user_id,
            amount_centavos=200,
            idempotency_key="cb-rev-1",
        )
        assert cb_entry.entry_type == CreditLedgerEntryType.CHARGEBACK_REVERSAL.value
        assert cb_entry.amount_centavos == -200
        assert cb_entry.balance_after_centavos == 900
        assert spy_gw.refund_calls == []


# ---------------------------------------------------------------------------
# 5. Guest direct Pix flow remains 100% intact
# ---------------------------------------------------------------------------
async def test_guest_direct_pix_flow_remains_unbroken(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    settings = _credits_settings(tmp_path, app_env="test")
    client, storage, _, _ = _make_client(db_session=db_session, settings=settings)

    job, guest_token = await _seed_awaiting_job(
        db_session,
        storage,
        user_id=None,
        email="convidado@estudio.com.br",
        filename="guest_pix.blend",
        quoted_price_cents=490,
        total_frames=5,
    )

    async with client:
        # Guest creates direct Pix without any account/cookie
        pix = await client.post(
            f"/api/v1/jobs/{job.id}/payments/pix",
            headers={"X-Job-Token": guest_token},
        )
        assert pix.status_code == 201
        ext_id = pix.json()["external_payment_id"]
        MockPixGateway.mark_approved(ext_id)

        sync = await client.post(
            f"/api/v1/jobs/{job.id}/payments/sync",
            headers={"X-Job-Token": guest_token},
        )
        assert sync.status_code == 200
        assert sync.json()["payment_status"] == "APPROVED"
        assert sync.json()["dispatched"] is True

        await db_session.refresh(job)
        assert job.payment_method == PaymentMethod.PIX_DIRECT.value
