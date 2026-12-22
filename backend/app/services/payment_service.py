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
from app.db.models import (
    JobStatus,
    Payment,
    PaymentMethod,
    PaymentStatus,
    RenderJob,
    WebhookEvent,
)
from app.db.repositories import (
    UNDELIVERED_STATUSES,
    CreditTopupRepository,
    JobRepository,
    PaymentRepository,
    WebhookEventRepository,
)
from app.providers.email.base import EmailProvider
from app.providers.payment.base import PaymentGateway, PixStatusResult
from app.providers.payment.mock_pix import MockPixGateway
from app.services.email_notification_service import EmailNotificationService
from app.services.job_service import JobService
from app.services.render_budget import ensure_render_capacity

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
        email_provider: EmailProvider | None = None,
    ) -> None:
        self.session = session
        self.gateway = gateway
        self.job_service = job_service
        self.settings = settings
        self.jobs = JobRepository(session)
        self.payments = PaymentRepository(session)
        self.topups = CreditTopupRepository(session)
        self.webhook_events = WebhookEventRepository(session)
        self.email_provider = email_provider
        self.notifications = EmailNotificationService(
            session=session,
            settings=settings,
            email_provider=email_provider,
        )

    async def create_pix_payment(
        self,
        job_id: UUID,
        access_token: str | None,
        *,
        current_user_id: UUID | None = None,
    ) -> Payment:
        job = await self.job_service.get_authorized_job(
            job_id,
            access_token,
            current_user_id=current_user_id,
        )
        # Lock the job so two simultaneous clicks reuse one charge instead of creating two.
        job = await self.jobs.get_for_update(job.id) or job
        if job.status != JobStatus.AWAITING_PAYMENT.value:
            raise InvalidStateTransitionError(
                current_status=job.status,
                target_status=JobStatus.PAID.value,
                job_id=str(job.id),
            )
        if not job.quoted_price_cents or job.quoted_price_cents <= 0:
            raise DomainError("O orçamento deste job ainda não foi calculado.")

        now = datetime.now(UTC)
        pix_ttl = timedelta(minutes=max(5, self.settings.pix_expiration_minutes))

        # Reuse active non-expired PENDING Pix charge on the same gateway for idempotent UX
        existing = await self.payments.get_latest_for_job(job.id)
        if (
            existing is not None
            and existing.status == PaymentStatus.PENDING.value
            and existing.gateway == self.gateway.gateway_name
            and existing.amount_cents == job.quoted_price_cents
        ):
            age = now - _as_utc(existing.created_at)
            if age < pix_ttl:
                return existing

            # Charge has expired: check gateway once before rotating in case it was just paid
            try:
                status_result = await self._fetch_status(existing)
                if status_result.status == PaymentStatus.APPROVED.value:
                    await self._confirm_payment_and_dispatch(
                        job_id=job.id,
                        payment=existing,
                        paid_at=status_result.paid_at,
                    )
                    return existing
            except Exception:
                logger.warning(
                    "Could not re-check expired Pix charge %s before rotation.",
                    existing.external_payment_id,
                )

            existing.status = PaymentStatus.EXPIRED.value
            await self.session.flush()

        await ensure_render_capacity(
            self.session, self.settings, job, extra_seconds=float(job.max_budget_sec or 0)
        )

        # Include payment attempt counter so re-generating after expiry gets a fresh idempotency key
        attempt = (await self.payments.count_for_job(job.id)) + 1
        charge_expires_at = now + pix_ttl
        charge = await self.gateway.create_pix_charge(
            job_id=str(job.id),
            amount_cents=job.quoted_price_cents,
            payer_email=job.customer_email,
            description=f"Render Blender Cycles — {job.original_filename}",
            idempotency_key=f"pix-{job.id}-{job.quoted_price_cents}-a{attempt}",
            expires_at=charge_expires_at,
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
            "Created Pix payment %s (%s, attempt=%s) for job %s amount=%s cents",
            payment.id,
            payment.external_payment_id,
            attempt,
            job.id,
            payment.amount_cents,
        )
        return payment

    async def refund_payment_record(
        self,
        payment: Payment,
        *,
        reason: str,
    ) -> bool:
        """Issue an idempotent full refund via PaymentGateway and mark payment REFUNDED."""
        if payment.status == PaymentStatus.REFUNDED.value:
            return False
        if payment.status != PaymentStatus.APPROVED.value:
            return False

        await self.gateway.refund_payment(
            payment.external_payment_id,
            amount_cents=payment.amount_cents,
            idempotency_key=f"refund-{payment.id}",
        )
        payment.status = PaymentStatus.REFUNDED.value
        await self.session.commit()
        logger.warning(
            "Automatically refunded payment %s (%s) for job %s. Reason: %s",
            payment.id,
            payment.external_payment_id,
            payment.job_id,
            reason,
        )
        return True

    async def _fetch_status(self, payment: Payment) -> PixStatusResult:
        """Ask the gateway for the real status, refusing an approval for less than was charged."""
        result = await self.gateway.get_payment_status(payment.external_payment_id)
        if (
            result.status == PaymentStatus.APPROVED.value
            and result.amount_cents is not None
            and result.amount_cents < payment.amount_cents
        ):
            raise DomainError(
                f"Pagamento {payment.external_payment_id} aprovado com valor menor que o cobrado."
            )
        return result

    async def _is_duplicate_payment(self, job: RenderJob, payment: Payment) -> bool:
        """True when this approved charge is not the one that paid for the job."""
        if job.payment_method == PaymentMethod.CREDITS.value:
            return True
        if job.settled_payment_id is not None:
            return job.settled_payment_id != payment.id
        # Jobs paid before settled_payment_id existed.
        return await self.payments.has_other_received_payment(
            job_id=job.id, payment_id=payment.id
        )

    async def _refund_if_not_owed(self, job: RenderJob, payment: Payment) -> None:
        """Refund an approved charge that bought nothing: a duplicate, or a job with no output."""
        if await self._is_duplicate_payment(job, payment):
            reason = "Cobrança em duplicidade: o pedido já estava pago."
        elif job.status in UNDELIVERED_STATUSES and not job.r2_output_key:
            reason = f"Pagamento confirmado após o job já estar em {job.status}."
        else:
            logger.info(
                "Payment %s already settled job %s (status=%s); nothing to do.",
                payment.external_payment_id,
                job.id,
                job.status,
            )
            return
        external_id, job_id = payment.external_payment_id, job.id
        try:
            await self.refund_payment_record(payment, reason=reason)
        except Exception:
            logger.exception(
                "Failed immediate auto-refund for payment %s on job %s; "
                "ReconcileService will retry.",
                external_id,
                job_id,
            )

    async def _confirm_payment_and_dispatch(
        self,
        *,
        job_id: UUID,
        payment: Payment,
        paid_at: datetime | None,
    ) -> tuple[RenderJob, bool]:
        """Atomically transition AWAITING_PAYMENT -> PAID, renew 24h TTL, and dispatch once."""
        now = datetime.now(UTC)
        renewed_exp = now + timedelta(hours=self.settings.job_expiration_hours)

        if payment.status == PaymentStatus.REFUNDED.value:
            # A delayed "approved" notice must not make refunded money look like revenue again.
            job = await self.jobs.get_by_id(job_id)
            if job is None:
                raise DomainError("Job de renderização não encontrado.")
            return job, False

        payment.status = PaymentStatus.APPROVED.value
        if payment.paid_at is None:
            payment.paid_at = paid_at or now

        # Atomic conditional UPDATE prevents double dispatch across webhook + sync races
        # and renews expires_at so a job paid late is never purged mid-render.
        stmt = (
            update(RenderJob)
            .where(RenderJob.id == job_id)
            .where(RenderJob.status == JobStatus.AWAITING_PAYMENT.value)
            .values(
                status=JobStatus.PAID.value,
                payment_method=PaymentMethod.PIX_DIRECT.value,
                paid_at=now,
                settled_payment_id=payment.id,
                expires_at=renewed_exp,
                updated_at=now,
            )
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
            await self._refund_if_not_owed(job, payment)
            return job, False

        logger.info(
            "Atomically transitioned job %s AWAITING_PAYMENT -> PAID; dispatching full render.",
            job.id,
        )
        dispatched = False
        try:
            await self.job_service.dispatch_full_render(job)
            dispatched = True
        except Exception:
            # Job stays safely in PAID so ReconcileService retries dispatch or auto-refunds.
            logger.exception(
                "Initial full-render dispatch failed for PAID job %s; "
                "left in PAID for reconciliation.",
                job.id,
            )

        # Best-effort confirmation email with tracking link after PAID commit
        await self.notifications.notify_job_paid(job)
        return job, dispatched

    async def sync_payment_internal(self, job: RenderJob, payment: Payment) -> PaymentSyncResult:
        """Internal sync helper shared by public /sync route and background ReconcileService."""
        # A charge can be paid after the job moved on (expired, or settled another way), so the
        # payment status decides whether to ask the gateway, not the job status.
        if payment.status in {PaymentStatus.APPROVED.value, PaymentStatus.REFUNDED.value}:
            return PaymentSyncResult(job=job, payment=payment, dispatched=False)

        status_result = await self._fetch_status(payment)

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

    async def sync_job_payment(
        self,
        job_id: UUID,
        access_token: str | None,
        *,
        current_user_id: UUID | None = None,
    ) -> PaymentSyncResult:
        """Query gateway directly for latest Pix status (manual button & >15s active polling)."""
        job = await self.job_service.get_authorized_job(
            job_id,
            access_token,
            current_user_id=current_user_id,
        )
        payment = await self.payments.get_latest_for_job(job.id)
        if payment is None:
            raise DomainError("Nenhuma cobrança Pix foi gerada para este job.")
        return await self.sync_payment_internal(job, payment)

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

        # Look up Payment OR CreditTopup BEFORE burning provider_event_id so fast webhooks
        # arriving before our local DB commit are retried cleanly instead of dropped.
        payment = await self.payments.get_by_external_id(event.external_payment_id)
        topup = (
            await self.topups.get_by_external_id(event.external_payment_id)
            if payment is None
            else None
        )
        if payment is None and topup is None:
            logger.warning(
                "Webhook event %s arrived before Payment/Topup %s was persisted; requesting retry.",
                event.provider_event_id,
                event.external_payment_id,
            )
            return WebhookProcessResult(
                status="payment_not_found_retry",
                provider_event_id=event.provider_event_id,
                dispatched=False,
            )

        # Always verify authoritative payment status with the gateway API
        async def _status() -> PixStatusResult:
            if payment is not None:
                return await self._fetch_status(payment)
            return await self.gateway.get_payment_status(event.external_payment_id)

        status_result = await _status()
        if (
            status_result.status == PaymentStatus.PENDING.value
            and event.status_hint == PaymentStatus.APPROVED.value
            and isinstance(self.gateway, MockPixGateway)
        ):
            MockPixGateway.mark_approved(event.external_payment_id)
            status_result = await _status()

        # A "still pending" notice changes nothing and Mercado Pago can reuse the same event id for
        # the later "approved" one, so only events with a final status are recorded as seen.
        if status_result.status == PaymentStatus.PENDING.value:
            return WebhookProcessResult(
                status="processed",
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

        if topup is not None:
            from app.services.credit_service import CreditService

            credit_service = CreditService(
                session=self.session,
                settings=self.settings,
                gateway=self.gateway,
                job_service=self.job_service,
                email_provider=self.email_provider,
            )
            await credit_service.sync_topup_internal(topup)
            await self.session.commit()
            return WebhookProcessResult(
                status="processed",
                provider_event_id=event.provider_event_id,
                dispatched=False,
            )

        assert payment is not None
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
        *,
        current_user_id: UUID | None = None,
    ) -> PaymentSyncResult:
        """Dev-only helper to approve a MockPix charge and run the full dispatch pipeline."""
        if (
            not self.settings.mock_payments_allowed
            or not isinstance(self.gateway, MockPixGateway)
        ):
            raise UnauthorizedJobAccessError(
                "Simulação de aprovação Pix disponível apenas em modo mock fora de produção."
            )
        job = await self.job_service.get_authorized_job(
            job_id,
            access_token,
            current_user_id=current_user_id,
        )
        payment = await self.payments.get_latest_for_job(job.id)
        if payment is None:
            raise DomainError("Nenhuma cobrança Pix encontrada para aprovar.")

        MockPixGateway.mark_approved(payment.external_payment_id)
        return await self.sync_job_payment(
            job_id,
            access_token,
            current_user_id=current_user_id,
        )
