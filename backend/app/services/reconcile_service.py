"""Periodic job & payment reconciler (C1: zero paid-and-lost jobs).

Recovers:
1. AWAITING_PAYMENT jobs with PENDING Pix charges >15s (syncs even if user closed tab).
2. PAID jobs where initial dispatch crashed or failed (retries dispatch, or fails & refunds).
3. QUEUED / RENDERING / PACKAGING jobs stuck past max_budget_sec + grace (polls/cancels provider,
   marks FAILED, and issues automatic refund if no zip was delivered).
4. PREVIEWING jobs stuck past preview_timeout_seconds + grace (marks FAILED).
5. INSPECTING jobs whose request died midway (marks FAILED).
6. Undelivered jobs with an APPROVED payment, and duplicate charges (issues refunds).

Every item runs on its own: ids are listed first, each job is reloaded right before it is
handled, and an error rolls back and moves on, so one bad job cannot block refunds for the rest.
Status changes use conditional UPDATEs, so running this twice at the same time is safe.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.models import JobStatus, PaymentStatus, RenderJob
from app.db.repositories import CreditTopupRepository, JobRepository, PaymentRepository
from app.providers.email.base import EmailProvider
from app.providers.payment.base import PaymentGateway
from app.providers.render.base import RenderProvider
from app.services.credit_service import CreditService, should_auto_poll_topup
from app.services.email_notification_service import EmailNotificationService
from app.services.job_service import FULL_RENDER_STATUSES, JobService
from app.services.payment_service import (
    ACTIVE_POLLING_THRESHOLD_SECONDS,
    PaymentService,
    should_auto_poll_payment,
)

logger = logging.getLogger(__name__)


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


@dataclass
class ReconcileResult:
    synced_payments: int = 0
    synced_topups: int = 0
    retried_paid_dispatches: int = 0
    failed_stuck_jobs: int = 0
    refunded_payments: int = 0
    refunded_credit_jobs: int = 0
    cancelled_provider_jobs: int = 0
    actions: list[str] = field(default_factory=list)


JobHandler = Callable[[RenderJob, datetime, ReconcileResult], Awaitable[None]]

# How long after a Pix charge expires we keep asking the gateway about it.
STRAY_PIX_GRACE = timedelta(minutes=60)


class ReconcileService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        job_service: JobService,
        payment_service: PaymentService,
        render_provider: RenderProvider,
        payment_gateway: PaymentGateway,
        email_provider: EmailProvider | None = None,
    ) -> None:
        self.session = session
        self.settings = settings
        self.job_service = job_service
        self.payment_service = payment_service
        self.render_provider = render_provider
        self.payment_gateway = payment_gateway
        self.jobs = JobRepository(session)
        self.payments = PaymentRepository(session)
        self.topups = CreditTopupRepository(session)
        self.credits = CreditService(
            session=session,
            settings=settings,
            gateway=payment_gateway,
            job_service=job_service,
            email_provider=email_provider,
        )
        self.notifications = EmailNotificationService(
            session=session,
            settings=settings,
            email_provider=email_provider,
        )

    async def reconcile(
        self,
        *,
        now: datetime | None = None,
        job_id: UUID | None = None,
    ) -> ReconcileResult:
        """Reconcile all jobs, or safely limit job-related actions to one job."""
        current = now or datetime.now(UTC)
        result = ReconcileResult()

        steps: list[tuple[list[str], JobHandler]] = [
            ([JobStatus.AWAITING_PAYMENT.value], self._sync_awaiting_payment),
            ([JobStatus.PAID.value], self._retry_paid_dispatch),
            (sorted(FULL_RENDER_STATUSES), self._fail_stuck_render),
            ([JobStatus.PREVIEWING.value], self._fail_stuck_preview),
            ([JobStatus.INSPECTING.value], self._fail_stuck_inspection),
        ]
        for statuses, handler in steps:
            ids = await self.jobs.list_ids_by_statuses(statuses)
            await self._for_each_job(ids, job_id, handler, current, result)

        # Refunds come last so jobs failed above are refunded in this same run.
        await self._settle_stray_payments(job_id, current, result)
        await self._for_each_job(
            await self.jobs.list_refundable_unfulfilled_job_ids(),
            job_id,
            self._refund_pix_job,
            current,
            result,
        )
        await self._for_each_job(
            await self.jobs.list_refundable_credit_job_ids(),
            job_id,
            self._refund_credit_job,
            current,
            result,
        )
        if job_id is None:
            await self._sync_pending_topups(current, result)
        return result

    async def _for_each_job(
        self,
        ids: list[UUID],
        only: UUID | None,
        handler: JobHandler,
        now: datetime,
        result: ReconcileResult,
    ) -> None:
        for job_id in ids:
            if only is not None and job_id != only:
                continue
            try:
                job = await self.jobs.get_for_update(job_id, with_relations=True)
                await self.session.commit()  # fresh copy; the row lock is not kept
                if job is not None:
                    await handler(job, now, result)
            except Exception:
                await self.session.rollback()
                logger.exception("Reconcile step %s failed for job %s", handler.__name__, job_id)

    async def _fail_job(self, job: RenderJob, message: str, result: ReconcileResult) -> bool:
        """Move the job to FAILED unless its status changed since it was loaded."""
        failed = await self.jobs.claim_transition(
            job_id=job.id,
            from_status=job.status,
            to_status=JobStatus.FAILED,
            extra_values={"error_message": message, "updated_at": datetime.now(UTC)},
        )
        await self.session.commit()
        if failed:
            result.failed_stuck_jobs += 1
        return failed

    async def _cancel_worker(self, job: RenderJob, result: ReconcileResult) -> None:
        """Best effort: an unreachable provider must not stop the customer's refund."""
        if not job.provider_job_id:
            return
        try:
            status = await self.render_provider.get_status(job.provider_job_id)
            if status.state in {"QUEUED", "RUNNING", "UNKNOWN"} and (
                await self.render_provider.cancel(job.provider_job_id)
            ):
                result.cancelled_provider_jobs += 1
        except Exception:
            logger.warning(
                "Could not cancel worker %s of job %s", job.provider_job_id, job.id, exc_info=True
            )

    async def _sync_awaiting_payment(
        self, job: RenderJob, now: datetime, result: ReconcileResult
    ) -> None:
        """Pick up a paid Pix even when the customer closed the tab and the webhook was lost."""
        latest = job.payments[-1] if job.payments else None
        if latest is None or not should_auto_poll_payment(
            job, latest, now=now, threshold_seconds=ACTIVE_POLLING_THRESHOLD_SECONDS
        ):
            return
        sync_res = await self.payment_service.sync_payment_internal(job, latest)
        result.synced_payments += 1
        if sync_res.dispatched:
            result.actions.append(f"synced_and_dispatched:{job.id}")

    async def _retry_paid_dispatch(
        self, job: RenderJob, now: datetime, result: ReconcileResult
    ) -> None:
        """Retry a paid job that never reached the GPU, then give up and let it be refunded."""
        job_id = job.id
        # paid_at, not updated_at: every retry touches updated_at and the age would never grow.
        age = now - _as_utc(job.paid_at or job.updated_at)
        try:
            await self.job_service.dispatch_full_render(job)
            result.retried_paid_dispatches += 1
            result.actions.append(f"retried_paid_dispatch:{job_id}")
            return
        except Exception:
            await self.session.rollback()
            logger.warning("Reconcile paid dispatch failed for job %s", job_id, exc_info=True)
        if age < timedelta(seconds=self.settings.stuck_paid_seconds):
            return
        fresh = await self.jobs.get_for_update(job_id)
        if fresh is None or fresh.status != JobStatus.PAID.value:
            await self.session.commit()
            return
        if await self._fail_job(
            fresh,
            "Não foi possível iniciar o render após a confirmação do pagamento. "
            "O estorno automático foi acionado.",
            result,
        ):
            result.actions.append(f"failed_stuck_paid:{job_id}")

    async def _fail_stuck_render(
        self, job: RenderJob, now: datetime, result: ReconcileResult
    ) -> None:
        budget = float(job.max_budget_sec or self.settings.modal_function_timeout_seconds)
        deadline = timedelta(seconds=budget + self.settings.stuck_rendering_grace_seconds)
        if now - _as_utc(job.updated_at) < deadline:
            return
        await self._cancel_worker(job, result)
        if await self._fail_job(
            job,
            "O processamento excedeu o tempo máximo sem retorno do worker. "
            "Caso o pagamento tenha sido confirmado sem entrega, o estorno será processado.",
            result,
        ):
            result.actions.append(f"failed_stuck_render:{job.id}")

    async def _fail_stuck_preview(
        self, job: RenderJob, now: datetime, result: ReconcileResult
    ) -> None:
        deadline = timedelta(
            seconds=self.settings.preview_timeout_seconds
            + self.settings.stuck_previewing_grace_seconds
        )
        if now - _as_utc(job.preview_requested_at or job.updated_at) < deadline:
            return
        await self._cancel_worker(job, result)
        if await self._fail_job(
            job, "A geração de prévia expirou sem resposta do worker.", result
        ):
            result.actions.append(f"failed_stuck_preview:{job.id}")

    async def _fail_stuck_inspection(
        self, job: RenderJob, now: datetime, result: ReconcileResult
    ) -> None:
        deadline = timedelta(seconds=self.settings.stuck_inspecting_seconds)
        if now - _as_utc(job.updated_at) < deadline:
            return
        if await self._fail_job(
            job, "A análise do arquivo foi interrompida. Envie o projeto novamente.", result
        ):
            result.actions.append(f"failed_stuck_inspection:{job.id}")

    async def _settle_stray_payments(
        self, only: UUID | None, now: datetime, result: ReconcileResult
    ) -> None:
        """Refund double payments, and check charges left pending on jobs that moved on."""
        max_age = timedelta(minutes=self.settings.pix_expiration_minutes) + STRAY_PIX_GRACE
        for payment_id in await self.payments.list_stray_payment_ids():
            try:
                payment = await self.payments.get_by_id(payment_id)
                if payment is None or (only is not None and payment.job_id != only):
                    continue
                external_id = payment.external_payment_id
                job = await self.jobs.get_by_id(payment.job_id)
                if job is None:
                    continue
                if payment.status == PaymentStatus.APPROVED.value:
                    refunded = await self.payment_service.refund_payment_record(
                        payment, reason="Reconciliação: cobrança em duplicidade."
                    )
                else:
                    await self.payment_service.sync_payment_internal(job, payment)
                    result.synced_payments += 1
                    refunded = payment.status == PaymentStatus.REFUNDED.value
                    if (
                        payment.status == PaymentStatus.PENDING.value
                        and now - _as_utc(payment.created_at) > max_age
                    ):
                        # The QR code expired long ago, so it can no longer be paid.
                        payment.status = PaymentStatus.EXPIRED.value
                        await self.session.commit()
                if refunded:
                    result.refunded_payments += 1
                    result.actions.append(f"refunded:{external_id}")
            except Exception:
                await self.session.rollback()
                logger.exception("Reconcile failed for stray payment %s", payment_id)

    async def _refund_pix_job(
        self, job: RenderJob, now: datetime, result: ReconcileResult
    ) -> None:
        del now
        for payment in job.payments:
            if payment.status != PaymentStatus.APPROVED.value:
                continue
            external_id = payment.external_payment_id
            if await self.payment_service.refund_payment_record(
                payment,
                reason=f"Reconciliação automática: job {job.id} em {job.status} sem entrega.",
            ):
                result.refunded_payments += 1
                result.actions.append(f"refunded:{external_id}")
                await self.notifications.notify_job_failed_after_payment(job, refunded=True)

    async def _refund_credit_job(
        self, job: RenderJob, now: datetime, result: ReconcileResult
    ) -> None:
        del now
        entry = await self.credits.refund_job_credits(
            job,
            reason=f"Reconciliação automática: estorno em créditos do pedido {str(job.id)[:8]}",
        )
        if entry is None:
            return
        result.refunded_credit_jobs += 1
        result.actions.append(f"credit_refund:{job.id}:{entry.entry_type}")
        if job.status in {JobStatus.FAILED.value, JobStatus.EXPIRED.value}:
            await self.notifications.notify_job_failed_after_payment(job, refunded=True)

    async def _sync_pending_topups(self, now: datetime, result: ReconcileResult) -> None:
        """Credit paid top-ups even when the browser tab was closed."""
        for topup_id in await self.topups.list_pending_topup_ids():
            try:
                topup = await self.topups.get_by_id(topup_id)
                if topup is None or not should_auto_poll_topup(topup, now=now):
                    continue
                topup_res = await self.credits.sync_topup_internal(topup)
                result.synced_topups += 1
                if topup_res.newly_credited:
                    result.actions.append(f"credited_topup:{topup_id}")
            except Exception:
                await self.session.rollback()
                logger.exception("Reconcile topup sync failed for topup %s", topup_id)
