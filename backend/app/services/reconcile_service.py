"""Periodic job & payment reconciler (C1: zero paid-and-lost jobs).

Recovers:
1. AWAITING_PAYMENT jobs with PENDING Pix charges >15s (syncs even if user closed tab).
2. PAID jobs where initial dispatch crashed or failed (retries dispatch, or fails & refunds).
3. QUEUED / RENDERING / PACKAGING jobs stuck past max_budget_sec + grace (polls/cancels provider,
   marks FAILED, and issues automatic refund if no zip was delivered).
4. PREVIEWING jobs stuck past preview_timeout_seconds + grace (marks FAILED).
5. FAILED / EXPIRED jobs with an APPROVED payment and no delivered output zip (issues refund).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.models import JobStatus, PaymentStatus
from app.db.repositories import JobRepository
from app.providers.payment.base import PaymentGateway
from app.providers.render.base import RenderProvider
from app.services.job_service import JobService
from app.services.payment_service import (
    ACTIVE_POLLING_THRESHOLD_SECONDS,
    PaymentService,
    should_auto_poll_payment,
)
from app.services.state_machine import transition_job

logger = logging.getLogger(__name__)


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


@dataclass
class ReconcileResult:
    synced_payments: int = 0
    retried_paid_dispatches: int = 0
    failed_stuck_jobs: int = 0
    refunded_payments: int = 0
    cancelled_provider_jobs: int = 0
    actions: list[str] = field(default_factory=list)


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
    ) -> None:
        self.session = session
        self.settings = settings
        self.job_service = job_service
        self.payment_service = payment_service
        self.render_provider = render_provider
        self.payment_gateway = payment_gateway
        self.jobs = JobRepository(session)

    async def reconcile(self, *, now: datetime | None = None) -> ReconcileResult:
        current = now or datetime.now(UTC)
        result = ReconcileResult()

        # 1. Sync pending Pix charges older than 15s even when browser tab is closed
        awaiting_jobs = await self.jobs.list_jobs_by_statuses([JobStatus.AWAITING_PAYMENT.value])
        for job in awaiting_jobs:
            latest = job.payments[-1] if job.payments else None
            if not should_auto_poll_payment(
                job,
                latest,
                now=current,
                threshold_seconds=ACTIVE_POLLING_THRESHOLD_SECONDS,
            ):
                continue
            assert latest is not None
            try:
                sync_res = await self.payment_service.sync_payment_internal(job, latest)
                result.synced_payments += 1
                if sync_res.dispatched:
                    result.actions.append(f"synced_and_dispatched:{job.id}")
            except Exception:
                logger.warning("Reconcile payment sync failed for job %s", job.id)

        # 2. Recover PAID jobs that were never dispatched (crash or transient provider error)
        paid_jobs = await self.jobs.list_jobs_by_statuses([JobStatus.PAID.value])
        stuck_paid_delta = timedelta(seconds=self.settings.stuck_paid_seconds)
        for job in paid_jobs:
            age = current - _as_utc(job.updated_at)
            try:
                await self.job_service.dispatch_full_render(job)
                result.retried_paid_dispatches += 1
                result.actions.append(f"retried_paid_dispatch:{job.id}")
            except Exception:
                logger.warning("Reconcile paid dispatch failed for job %s", job.id, exc_info=True)
                if age >= stuck_paid_delta:
                    transition_job(
                        job,
                        JobStatus.FAILED,
                        error_message=(
                            "Não foi possível iniciar o render após a confirmação do pagamento. "
                            "O estorno automático foi acionado."
                        ),
                    )
                    await self.session.commit()
                    result.failed_stuck_jobs += 1
                    result.actions.append(f"failed_stuck_paid:{job.id}")

        # 3. Recover QUEUED / RENDERING / PACKAGING jobs stuck past max_budget_sec + grace
        active_render_jobs = await self.jobs.list_jobs_by_statuses(
            [
                JobStatus.QUEUED.value,
                JobStatus.RENDERING.value,
                JobStatus.PACKAGING.value,
            ]
        )
        for job in active_render_jobs:
            budget = float(job.max_budget_sec or self.settings.modal_function_timeout_seconds)
            deadline = timedelta(seconds=budget + self.settings.stuck_rendering_grace_seconds)
            age = current - _as_utc(job.updated_at)
            if age < deadline:
                continue

            if job.provider_job_id:
                status = await self.render_provider.get_status(job.provider_job_id)
                if (
                    status.state in {"QUEUED", "RUNNING"}
                    and await self.render_provider.cancel(job.provider_job_id)
                ):
                    result.cancelled_provider_jobs += 1

            transition_job(
                job,
                JobStatus.FAILED,
                error_message=(
                    "O processamento excedeu o tempo máximo sem retorno do worker. "
                    "Caso o pagamento tenha sido confirmado sem entrega, o estorno será processado."
                ),
            )
            await self.session.commit()
            result.failed_stuck_jobs += 1
            result.actions.append(f"failed_stuck_render:{job.id}")

        # 4. Recover stuck PREVIEWING jobs
        preview_jobs = await self.jobs.list_jobs_by_statuses([JobStatus.PREVIEWING.value])
        preview_deadline = timedelta(
            seconds=self.settings.preview_timeout_seconds
            + self.settings.stuck_previewing_grace_seconds
        )
        for job in preview_jobs:
            ref_time = _as_utc(job.preview_requested_at or job.updated_at)
            if current - ref_time < preview_deadline:
                continue
            if job.provider_job_id and await self.render_provider.cancel(job.provider_job_id):
                result.cancelled_provider_jobs += 1
            transition_job(
                job,
                JobStatus.FAILED,
                error_message="A geração de prévia expirou sem resposta do worker.",
            )
            await self.session.commit()
            result.failed_stuck_jobs += 1
            result.actions.append(f"failed_stuck_preview:{job.id}")

        # 5. Refund any FAILED / EXPIRED job with an APPROVED payment and no delivered zip
        refundable_jobs = await self.jobs.list_refundable_unfulfilled_jobs()
        for job in refundable_jobs:
            for payment in job.payments:
                if payment.status != PaymentStatus.APPROVED.value:
                    continue
                try:
                    refunded = await self.payment_service.refund_payment_record(
                        payment,
                        reason=(
                            f"Reconciliação automática: job {job.id} em estado "
                            f"{job.status} sem entrega."
                        ),
                    )
                    if refunded:
                        result.refunded_payments += 1
                        result.actions.append(f"refunded:{payment.external_payment_id}")
                except Exception:
                    logger.exception(
                        "Failed to auto-refund payment %s for job %s during reconciliation",
                        payment.external_payment_id,
                        job.id,
                    )

        return result
