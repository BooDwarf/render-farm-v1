"""Regression tests for one rule: a customer who paid gets the render or gets the money back.

Each test reproduces one bug found in the December 2026 audit (audit/01..03).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import DomainError
from app.core.security import generate_access_token, hash_token
from app.db.models import (
    CreditLedgerEntry,
    CreditLedgerEntryType,
    CreditTopup,
    FrameStatus,
    JobFrame,
    JobStatus,
    Payment,
    PaymentMethod,
    PaymentStatus,
    RenderJob,
    User,
)
from app.db.repositories import JobRepository
from app.providers.payment.mock_pix import MockPixGateway
from app.providers.render.base import ProviderJobStatus, RenderProvider, WorkerRenderPayload
from app.providers.storage.local import LocalStorageProvider
from app.schemas.worker import WorkerCompleteCallbackRequest, WorkerFrameCallbackRequest
from app.services.cleanup_service import CleanupService
from app.services.credit_service import CreditService
from app.services.inspection_service import InspectionExecutionError
from app.services.job_service import JobService
from app.services.payment_service import PaymentService
from app.services.reconcile_service import ReconcileResult, ReconcileService

PRICE = 2500


class FakeRenderProvider(RenderProvider):
    provider_name = "fake"

    def __init__(self) -> None:
        self.fail_submit = False
        self.fail_status = False
        self.submitted: list[WorkerRenderPayload] = []
        self.cancelled: list[str] = []

    async def submit_render(self, payload: WorkerRenderPayload) -> str:
        if self.fail_submit:
            raise RuntimeError("GPU indisponível")
        self.submitted.append(payload)
        return f"fake-{len(self.submitted)}"

    async def get_status(self, provider_job_id: str) -> ProviderJobStatus:
        if self.fail_status:
            raise RuntimeError("provider fora do ar")
        return ProviderJobStatus(provider_job_id=provider_job_id, state="RUNNING")

    async def cancel(self, provider_job_id: str) -> bool:
        self.cancelled.append(provider_job_id)
        return True


class World:
    """All services wired to one database session, plus helpers to seed a job in any state."""

    def __init__(self, session: AsyncSession, tmp_path: Path, **overrides: Any) -> None:
        self.session = session
        self.settings = Settings(
            _env_file=None,
            app_env="test",
            local_storage_dir=str(tmp_path / "storage"),
            secret_key="money-safety-secret-key-with-32-chars",
            rate_limit_enabled=False,
            **overrides,
        )
        self.gateway = MockPixGateway(self.settings)
        self.provider = FakeRenderProvider()
        self.storage = LocalStorageProvider(self.settings)
        self.jobs = JobService(
            session=session,
            storage=self.storage,
            settings=self.settings,
            render_provider=self.provider,
        )
        self.payments = PaymentService(
            session=session,
            gateway=self.gateway,
            job_service=self.jobs,
            settings=self.settings,
        )
        self.credits = CreditService(
            session=session,
            settings=self.settings,
            gateway=self.gateway,
            job_service=self.jobs,
        )

    async def reconcile(self, now: datetime | None = None) -> ReconcileResult:
        return await ReconcileService(
            session=self.session,
            settings=self.settings,
            job_service=self.jobs,
            payment_service=self.payments,
            render_provider=self.provider,
            payment_gateway=self.gateway,
        ).reconcile(now=now)

    async def job(self, status: JobStatus, **values: Any) -> RenderJob:
        defaults: dict[str, Any] = {
            "customer_email": "cliente@estudio.com.br",
            "access_token_hash": hash_token(generate_access_token()),
            "original_filename": "cena.blend",
            "file_size_bytes": 1024,
            "r2_input_key": "jobs/x/input.blend",
            "quoted_price_cents": PRICE,
            "max_budget_sec": 120.0,
            "inspection_json": {
                "total_frames": 2,
                "frame_start": 1,
                "frame_end": 2,
                "frame_step": 1,
                "effective_output_format": "PNG",
            },
            "expires_at": datetime.now(UTC) + timedelta(hours=24),
        }
        job = RenderJob(status=status.value, **(defaults | values))
        self.session.add(job)
        await self.session.flush()
        for number in (1, 2):
            self.session.add(
                JobFrame(
                    job_id=job.id,
                    frame_number=number,
                    status=FrameStatus.PENDING.value,
                    is_sample=number == 1,
                )
            )
        await self.session.commit()
        return job

    async def pix(self, job: RenderJob, external_id: str, status: PaymentStatus) -> Payment:
        payment = Payment(
            job_id=job.id,
            gateway="mock",
            external_payment_id=external_id,
            amount_cents=PRICE,
            status=status.value,
        )
        self.session.add(payment)
        await self.session.commit()
        self.gateway.mark_status(external_id, status)
        return payment

    async def user(self, balance: int = 0) -> User:
        user = User(email="cliente@estudio.com.br", credit_balance_centavos=balance)
        self.session.add(user)
        await self.session.commit()
        return user

    async def reload(self, job: RenderJob) -> RenderJob:
        # identity works even after a rollback expired the object's attributes
        job_id = inspect(job).identity[0]
        fresh = await JobRepository(self.session).get_for_update(job_id, with_relations=True)
        assert fresh is not None
        await self.session.commit()
        return fresh

    async def balance(self, user: User) -> int:
        return int(
            (
                await self.session.execute(
                    select(User.credit_balance_centavos).where(User.id == user.id)
                )
            ).scalar_one()
        )


def completed(**values: Any) -> WorkerCompleteCallbackRequest:
    return WorkerCompleteCallbackRequest(
        **({"mode": "full", "outcome": "COMPLETED", "output_zip_key": None} | values)
    )


@pytest.fixture
def world(db_session: AsyncSession, tmp_path: Path) -> World:
    MockPixGateway.reset_store()
    return World(db_session, tmp_path)


async def test_paid_job_that_never_dispatches_is_refunded_instead_of_retried_forever(
    world: World,
) -> None:
    job = await world.job(JobStatus.AWAITING_PAYMENT)
    payment = await world.pix(job, "pix-1", PaymentStatus.APPROVED)
    payment.status = PaymentStatus.PENDING.value
    await world.session.commit()
    world.provider.fail_submit = True
    await world.payments.sync_payment_internal(job, payment)
    paid = await world.reload(job)
    assert paid.status == JobStatus.PAID.value
    assert paid.settled_payment_id == payment.id

    start = datetime.now(UTC)
    # Each failed retry touches updated_at. Before the fix that reset the clock every time.
    await world.reconcile(now=start + timedelta(seconds=60))
    assert (await world.reload(job)).status == JobStatus.PAID.value
    result = await world.reconcile(now=start + timedelta(seconds=130))

    assert result.refunded_payments == 1
    assert (await world.reload(job)).status == JobStatus.FAILED.value
    assert len(MockPixGateway.get_refunds("pix-1")) == 1


async def test_second_pix_for_the_same_job_is_refunded_and_the_first_is_kept(
    world: World,
) -> None:
    job = await world.job(JobStatus.AWAITING_PAYMENT)
    old = await world.pix(job, "pix-old", PaymentStatus.PENDING)
    new = await world.pix(job, "pix-new", PaymentStatus.PENDING)

    world.gateway.mark_approved("pix-new")
    await world.payments.sync_payment_internal(job, new)
    world.gateway.mark_approved("pix-old")
    await world.payments.sync_payment_internal(await world.reload(job), old)
    # A repeated notice about the good payment must not refund it.
    await world.payments._confirm_payment_and_dispatch(job_id=job.id, payment=new, paid_at=None)

    assert len(MockPixGateway.get_refunds("pix-old")) == 1
    assert MockPixGateway.get_refunds("pix-new") == []
    assert old.status == PaymentStatus.REFUNDED.value
    assert new.status == PaymentStatus.APPROVED.value
    assert len(world.provider.submitted) == 1


async def test_pix_paid_after_the_job_was_paid_with_credits_is_refunded_by_the_reconciler(
    world: World,
) -> None:
    user = await world.user(balance=PRICE)
    job = await world.job(JobStatus.AWAITING_PAYMENT, user_id=user.id)
    await world.pix(job, "pix-late", PaymentStatus.PENDING)
    await world.credits.hold_job_credits(job_id=job.id, user=user)
    world.gateway.mark_approved("pix-late")

    result = await world.reconcile()

    assert result.refunded_payments == 1
    assert len(MockPixGateway.get_refunds("pix-late")) == 1
    assert (await world.reload(job)).status == JobStatus.QUEUED.value
    assert (await world.reconcile()).refunded_payments == 0


async def test_completed_without_a_zip_fails_the_job_and_refunds(world: World) -> None:
    job = await world.job(JobStatus.RENDERING, payment_method=PaymentMethod.PIX_DIRECT.value)
    await world.pix(job, "pix-nozip", PaymentStatus.APPROVED)

    await world.jobs.handle_worker_complete_callback(job.id, completed())
    assert (await world.reload(job)).status == JobStatus.FAILED.value

    await world.reconcile()
    assert len(MockPixGateway.get_refunds("pix-nozip")) == 1


@pytest.mark.parametrize("method", [PaymentMethod.PIX_DIRECT, PaymentMethod.CREDITS])
async def test_budget_cap_without_any_file_is_a_full_refund(
    world: World, method: PaymentMethod
) -> None:
    user = await world.user()
    job = await world.job(JobStatus.RENDERING, payment_method=method.value, user_id=user.id)
    if method is PaymentMethod.PIX_DIRECT:
        await world.pix(job, "pix-cap", PaymentStatus.APPROVED)
    # One of two frames was rendered, but the partial zip never reached storage.
    await world.jobs.handle_worker_frame_callback(
        job.id, 1, WorkerFrameCallbackRequest(status="RENDERED", is_sample=True)
    )
    await world.jobs.handle_worker_complete_callback(
        job.id, completed(outcome="PAUSED_BUDGET_CAP")
    )
    await world.reconcile()

    assert (await world.reload(job)).status == JobStatus.PAUSED_BUDGET_CAP.value
    if method is PaymentMethod.PIX_DIRECT:
        assert len(MockPixGateway.get_refunds("pix-cap")) == 1
    else:
        assert await world.balance(user) == PRICE


async def test_malformed_inspection_report_fails_the_job_instead_of_wedging_it(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    world = World(db_session, tmp_path)

    async def broken_report(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"frame_start": "não é número"}

    service = JobService(
        session=db_session,
        storage=world.storage,
        settings=world.settings,
        render_provider=world.provider,
        inspect_runner=broken_report,
    )
    token = generate_access_token()
    job = await world.job(JobStatus.UPLOADED, access_token_hash=hash_token(token))
    source = tmp_path / "cena.blend"
    source.write_bytes(b"BLENDER-v300")
    await world.storage.upload_from_path(source, job.r2_input_key or "")

    with pytest.raises(InspectionExecutionError):
        await service.inspect_job(job.id, token)
    assert (await world.reload(job)).status == JobStatus.FAILED.value


async def test_inspection_interrupted_by_a_restart_is_recovered(world: World) -> None:
    job = await world.job(JobStatus.INSPECTING)
    await world.reconcile(now=datetime.now(UTC) + timedelta(seconds=60))
    assert (await world.reload(job)).status == JobStatus.INSPECTING.value
    await world.reconcile(now=datetime.now(UTC) + timedelta(seconds=400))
    assert (await world.reload(job)).status == JobStatus.FAILED.value


async def test_double_click_on_topup_reuses_one_charge(world: World) -> None:
    user = await world.user()
    first = await world.credits.create_pix_topup(user=user, amount_centavos=2000)
    second = await world.credits.create_pix_topup(user=user, amount_centavos=2000)
    other = await world.credits.create_pix_topup(user=user, amount_centavos=3000)
    assert first.id == second.id != other.id
    rows = (await world.session.execute(select(CreditTopup))).scalars().all()
    assert len(rows) == 2


async def test_worker_is_cancelled_when_its_id_cannot_be_saved(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = await world.job(JobStatus.PAID, paid_at=datetime.now(UTC))
    real_commit = world.session.commit

    async def flaky_commit() -> None:
        if world.provider.submitted and not world.provider.cancelled:
            raise RuntimeError("banco caiu")
        await real_commit()

    monkeypatch.setattr(world.session, "commit", flaky_commit)
    with pytest.raises(DomainError):
        await world.jobs.dispatch_full_render(job)

    assert world.provider.cancelled == ["fake-1"]
    fresh = await world.reload(job)
    assert fresh.status == JobStatus.PAID.value
    assert fresh.provider_job_id is None


async def test_admin_key_cannot_block_a_customer_refund(world: World) -> None:
    user = await world.user()
    job = await world.job(
        JobStatus.FAILED, payment_method=PaymentMethod.CREDITS.value, user_id=user.id
    )
    await world.credits.adjust_credits_admin(
        user_id=user.id,
        amount_centavos=100,
        idempotency_key=f"job-refund:{job.id}",
        reason="colisão de chave",
        admin_email="admin@estudio.com.br",
    )
    result = await world.reconcile()
    assert result.refunded_credit_jobs == 1
    assert await world.balance(user) == 100 + PRICE
    entries = (await world.session.execute(select(CreditLedgerEntry.entry_type))).scalars().all()
    assert sorted(entries) == [
        CreditLedgerEntryType.ADMIN_ADJUSTMENT.value,
        CreditLedgerEntryType.JOB_REFUND.value,
    ]

    with pytest.raises(DomainError, match="limite"):
        await world.credits.adjust_credits_admin(
            user_id=user.id,
            amount_centavos=world.settings.admin_adjust_max_centavos + 1,
            idempotency_key="acima-do-limite",
            reason="valor digitado errado",
            admin_email="admin@estudio.com.br",
        )


async def test_cleanup_never_deletes_files_of_a_job_paid_at_the_last_second(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    past = datetime.now(UTC) - timedelta(minutes=1)
    job = await world.job(JobStatus.AWAITING_PAYMENT, expires_at=past)
    job.r2_input_key = f"jobs/{job.id}/input.blend"
    payment = await world.pix(job, "pix-last-second", PaymentStatus.PENDING)
    source = tmp_path / "cena.blend"
    source.write_bytes(b"BLENDER")
    await world.storage.upload_from_path(source, job.r2_input_key)

    cleanup = CleanupService(session=world.session, storage=world.storage)
    listed = cleanup.jobs.list_expired_job_ids

    async def pay_right_after_listing(now: datetime) -> list[Any]:
        ids = await listed(now)
        world.gateway.mark_approved("pix-last-second")
        await world.payments.sync_payment_internal(job, payment)
        return ids

    monkeypatch.setattr(cleanup.jobs, "list_expired_job_ids", pay_right_after_listing)
    result = await cleanup.cleanup_expired_jobs()

    assert result.expired_jobs_count == 0
    assert (await world.reload(job)).status == JobStatus.QUEUED.value
    assert await world.storage.get_object_size(job.r2_input_key) == 7


async def test_cleanup_retries_when_storage_deletion_fails(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = await world.job(
        JobStatus.DONE, expires_at=datetime.now(UTC) - timedelta(minutes=1), r2_output_key="x.zip"
    )
    cleanup = CleanupService(session=world.session, storage=world.storage)

    async def broken_delete(_prefix: str) -> int:
        raise RuntimeError("storage fora do ar")

    with monkeypatch.context() as patch:
        patch.setattr(world.storage, "delete_prefix", broken_delete)
        await cleanup.cleanup_expired_jobs()
    fresh = await world.reload(job)
    assert fresh.status == JobStatus.EXPIRED.value
    assert fresh.storage_purged_at is None

    await cleanup.cleanup_expired_jobs()
    assert (await world.reload(job)).storage_purged_at is not None


async def test_one_broken_job_does_not_stop_refunds_for_the_others(world: World) -> None:
    long_ago = datetime.now(UTC) - timedelta(hours=5)
    stuck = await world.job(
        JobStatus.RENDERING, provider_job_id="gpu-1", updated_at=long_ago, original_filename="a"
    )
    await world.pix(stuck, "pix-stuck", PaymentStatus.APPROVED)
    failed = await world.job(JobStatus.FAILED)
    await world.pix(failed, "pix-failed", PaymentStatus.APPROVED)
    world.provider.fail_status = True

    result = await world.reconcile()

    assert (await world.reload(stuck)).status == JobStatus.FAILED.value
    assert result.refunded_payments == 2


async def test_repeated_or_mismatched_worker_callbacks_change_nothing(world: World) -> None:
    job = await world.job(JobStatus.RENDERING, payment_method=PaymentMethod.PIX_DIRECT.value)
    preview_failure = completed(mode="preview", outcome="FAILED", error_message="atrasado")
    await world.jobs.handle_worker_complete_callback(job.id, preview_failure)
    assert (await world.reload(job)).status == JobStatus.RENDERING.value

    done = completed(output_zip_key=f"jobs/{job.id}/output/r.zip")
    await world.jobs.handle_worker_complete_callback(job.id, done)
    first = await world.reload(job)
    expires = first.expires_at
    again = await world.jobs.handle_worker_complete_callback(job.id, done)
    assert again.status == JobStatus.DONE.value
    assert (await world.reload(job)).expires_at == expires

    late_frame = WorkerFrameCallbackRequest(status="FAILED", is_sample=False)
    frame = await world.jobs.handle_worker_frame_callback(job.id, 1, late_frame)
    assert frame.status == FrameStatus.PENDING.value


async def test_instant_render_still_gets_a_quote(world: World) -> None:
    job = await world.job(JobStatus.PREVIEWING, quoted_price_cents=None, max_budget_sec=None)
    await world.jobs.handle_worker_complete_callback(
        job.id, completed(mode="preview", pure_render_sec_list=[0.0])
    )
    fresh = await world.reload(job)
    assert fresh.status == JobStatus.AWAITING_PAYMENT.value
    assert (fresh.quoted_price_cents or 0) > 0


async def test_running_the_reconciler_again_does_not_refund_twice(world: World) -> None:
    job = await world.job(JobStatus.FAILED)
    await world.pix(job, "pix-once", PaymentStatus.APPROVED)
    for _ in range(3):
        await world.reconcile()
    assert len(MockPixGateway.get_refunds("pix-once")) == 1
