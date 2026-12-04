import hashlib
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import (
    DomainError,
    InvalidStateTransitionError,
    UnauthorizedJobAccessError,
)
from app.db.models import JobStatus, Payment, PaymentStatus, RenderJob, WebhookEvent
from app.db.repositories import JobRepository, PaymentRepository, WebhookEventRepository
from app.providers.payment.base import PaymentGateway
from app.providers.payment.mock_pix import MockPixGateway
from app.services.job_service import JobService

logger = logging.getLogger(__name__)

ACTIVE_POLLING_THRESHOLD_SECONDS = 15


@dataclass(frozen=True, slots=True)
class PaymentSyncResult:
    job: RenderJob
    payment: Payment
    dispatched: bool


@dataclass(frozen=True, slots=True)
class WebhookProcessResult:
    status: str
    provider_event_id: str | None
    dispatched: bool


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def should_auto_poll_payment(
    job: RenderJob,
    latest_payment: Payment | None,
    *,
    now: datetime | None = None,
    threshold_seconds: int = ACTIVE_POLLING_THRESHOLD_SECONDS,
) -> bool:
    """Return True when a job has been AWAITING_PAYMENT with a PENDING charge for >15s."""
    if job.status != JobStatus.AWAITING_PAYMENT.value:
        return False
    if latest_payment is None or latest_payment.status != PaymentStatus.PENDING.value:
        return False
    current = now or datetime.now(UTC)
    created = _as_utc(latest_payment.created_at)
    return (current - created) >= timedelta(seconds=threshold_seconds)


class PaymentService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        gateway: PaymentGateway,
        job_service: JobService,
        settings: Settings,
    ) -> None:
        self.session = session
        self.gateway = gateway
        self.job_service = job_service
        self.settings = settings
        self.jobs = JobRepository(session)
        self.payments = PaymentRepository(session)
        self.webhook_events = WebhookEventRepository(session)

    async def create_pix_payment(
        self,
        job_id: UUID,
        access_token: str | None,
    ) -> Payment:
        job = await self.job_service.get_authorized_job(job_id, access_token)
        if job.status != JobStatus.AWAITING_PAYMENT.value:
            raise InvalidStateTransitionError(
                current_status=job.status,
                target_status=JobStatus.PAID.value,
                job_id=str(job.id),
            )
        if not job.quoted_price_cents or job.quoted_price_cents <= 0:
            raise DomainError("O orçamento deste job ainda não foi calculado.")

        # Reuse active PENDING Pix charge on the same gateway for idempotent UX
        existing = await self.payments.get_latest_for_job(job.id)
        if (
            existing is not None
            and existing.status == PaymentStatus.PENDING.value
            and existing.gateway == self.gateway.gateway_name
            and existing.amount_cents == job.quoted_price_cents
        ):
            return existing

        charge = await self.gateway.create_pix_charge(
            job_id=str(job.id),
            amount_cents=job.quoted_price_cents,
            payer_email=job.customer_email,
            description=f"Render Blender Cycles — {job.original_filename}",
            idempotency_key=f"pix-{job.id}-{job.quoted_price_cents}",
        )

        payment = Payment(
            job_id=job.id,
            gateway=self.gateway.gateway_name,
            external_payment_id=charge.external_payment_id,
            amount_cents=job.quoted_price_cents,
            status=charge.status,
            pix_qr_code=charge.pix_qr_code,
            pix_copy_paste=charge.pix_copy_paste,
        )
        await self.payments.create(payment)
        await self.session.commit()
        logger.info(
            "Created Pix payment %s (%s) for job %s amount=%s cents",
            payment.id,
            payment.external_payment_id,
            job.id,
            payment.amount_cents,
        )
        return payment

    async def _confirm_payment_and_dispatch(
        self,
        *,
        job_id: UUID,
        payment: Payment,
        paid_at: datetime | None,
    ) -> tuple[RenderJob, bool]:
        """Atomically transition AWAITING_PAYMENT -> PAID and dispatch full render once."""
        payment.status = PaymentStatus.APPROVED.value
        if payment.paid_at is None:
            payment.paid_at = paid_at or datetime.now(UTC)

        # Atomic conditional UPDATE prevents double dispatch across webhook + sync races
        stmt = (
            update(RenderJob)
            .where(RenderJob.id == job_id)
            .where(RenderJob.status == JobStatus.AWAITING_PAYMENT.value)
            .values(status=JobStatus.PAID.value, updated_at=datetime.now(UTC))
        )
        result = await self.session.execute(stmt)
        won_transition = bool(result.rowcount == 1)

        # Commit payment approval, PAID transition, and any WebhookEvent in the SAME transaction
        await self.session.commit()

        job = await self.jobs.get_by_id(job_id)
        if job is None:
            raise DomainError("Job de renderização não encontrado após confirmação do pagamento.")
        await self.session.refresh(job)

        if not won_transition:
            logger.info(
                "Payment %s approved for job %s, but job already transitioned (status=%s); "
                "skipping duplicate dispatch.",
                payment.external_payment_id,
                job.id,
                job.status,
            )
            return job, False

        logger.info(
            "Atomically transitioned job %s AWAITING_PAYMENT -> PAID; dispatching full render.",
            job.id,
        )
        await self.job_service.dispatch_full_render(job)
        return job, True

    async def sync_job_payment(
        self,
        job_id: UUID,
        access_token: str | None,
    ) -> PaymentSyncResult:
        """Query gateway directly for latest Pix status (manual button & >15s active polling)."""
        job = await self.job_service.get_authorized_job(job_id, access_token)
        payment = await self.payments.get_latest_for_job(job.id)
        if payment is None:
            raise DomainError("Nenhuma cobrança Pix foi gerada para este job.")

        if job.status != JobStatus.AWAITING_PAYMENT.value:
            return PaymentSyncResult(job=job, payment=payment, dispatched=False)

        status_result = await self.gateway.get_payment_status(payment.external_payment_id)

        if status_result.status == PaymentStatus.APPROVED.value:
            updated_job, dispatched = await self._confirm_payment_and_dispatch(
                job_id=job.id,
                payment=payment,
                paid_at=status_result.paid_at,
            )
            return PaymentSyncResult(
                job=updated_job,
                payment=payment,
                dispatched=dispatched,
            )

        if status_result.status != payment.status:
            payment.status = status_result.status
            await self.session.commit()

        return PaymentSyncResult(job=job, payment=payment, dispatched=False)

    async def process_webhook(
        self,
        *,
        headers: Mapping[str, str],
        query_params: Mapping[str, str],
        raw_body: bytes,
    ) -> WebhookProcessResult:
        """Verify signature, enforce unique provider_event_id in webhook_events, and dispatch."""
        if not self.gateway.verify_webhook_signature(
            headers=headers,
            query_params=query_params,
            raw_body=raw_body,
        ):
            raise UnauthorizedJobAccessError("Assinatura de webhook inválida.")

        payload: dict[str, object] = {}
        if raw_body:
            try:
                parsed_json = json.loads(raw_body.decode("utf-8"))
                if isinstance(parsed_json, dict):
                    payload = parsed_json
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise DomainError("Payload JSON de webhook inválido.") from exc

        event = self.gateway.parse_webhook_event(
            payload=payload,
            query_params=query_params,
        )
        if event is None:
            return WebhookProcessResult(
                status="ignored_non_payment",
                provider_event_id=None,
                dispatched=False,
            )

        if await self.webhook_events.exists(event.provider_event_id):
            logger.info("Duplicate webhook event %s ignored (fast path).", event.provider_event_id)
            return WebhookProcessResult(
                status="duplicate_ignored",
                provider_event_id=event.provider_event_id,
                dispatched=False,
            )

        payload_hash = hashlib.sha256(raw_body).hexdigest()
        try:
            await self.webhook_events.create(
                WebhookEvent(
                    gateway=self.gateway.gateway_name,
                    provider_event_id=event.provider_event_id,
                    payload_hash=payload_hash,
                )
            )
        except IntegrityError:
            await self.session.rollback()
            logger.info(
                "Duplicate webhook event %s ignored (unique constraint race).",
                event.provider_event_id,
            )
            return WebhookProcessResult(
                status="duplicate_ignored",
                provider_event_id=event.provider_event_id,
                dispatched=False,
            )

        payment = await self.payments.get_by_external_id(event.external_payment_id)
        if payment is None:
            await self.session.commit()
            logger.warning(
                "Webhook event %s references unknown payment %s.",
                event.provider_event_id,
                event.external_payment_id,
            )
            return WebhookProcessResult(
                status="payment_not_found",
                provider_event_id=event.provider_event_id,
                dispatched=False,
            )

        # Always verify authoritative payment status with the gateway API
        status_result = await self.gateway.get_payment_status(payment.external_payment_id)
        if (
            status_result.status == PaymentStatus.PENDING.value
            and event.status_hint == PaymentStatus.APPROVED.value
            and isinstance(self.gateway, MockPixGateway)
        ):
            MockPixGateway.mark_approved(payment.external_payment_id)
            status_result = await self.gateway.get_payment_status(payment.external_payment_id)

        if status_result.status == PaymentStatus.APPROVED.value:
            _, dispatched = await self._confirm_payment_and_dispatch(
                job_id=payment.job_id,
                payment=payment,
                paid_at=status_result.paid_at,
            )
            return WebhookProcessResult(
                status="processed",
                provider_event_id=event.provider_event_id,
                dispatched=dispatched,
            )

        if status_result.status != payment.status:
            payment.status = status_result.status
        await self.session.commit()

        return WebhookProcessResult(
            status="processed",
            provider_event_id=event.provider_event_id,
            dispatched=False,
        )

    async def mock_approve_payment_dev_only(
        self,
        job_id: UUID,
        access_token: str | None,
    ) -> PaymentSyncResult:
        """Dev-only helper to approve a MockPix charge and run the full dispatch pipeline."""
        if (
            self.settings.app_env == "production"
            or not isinstance(self.gateway, MockPixGateway)
        ):
            raise UnauthorizedJobAccessError(
                "Simulação de aprovação Pix disponível apenas em modo mock fora de produção."
            )
        job = await self.job_service.get_authorized_job(job_id, access_token)
        payment = await self.payments.get_latest_for_job(job.id)
        if payment is None:
            raise DomainError("Nenhuma cobrança Pix encontrada para aprovar.")

        MockPixGateway.mark_approved(payment.external_payment_id)
        return await self.sync_job_payment(job_id, access_token)
