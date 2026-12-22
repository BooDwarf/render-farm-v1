"""Append-only credits ledger, Pix topups, atomic job payment, and credit refunds.

Financial invariants:
- Strictly integer centavos (`int` / SQL `BIGINT`); zero floats in monetary calculations.
- All balance updates run inside a single SQL transaction with `SELECT ... FOR UPDATE`
  on `users`, atomic SQL balance mutation guarded by `credit_balance_centavos + delta >= 0`,
  DB `CHECK (credit_balance_centavos >= 0)`, and append-only `credit_ledger_entries`.
- Idempotency enforced by unique `idempotency_key` and partial unique indexes on `job_id`.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import (
    AdminAdjustmentConflictError,
    DomainError,
    InsufficientCreditsError,
    InvalidStateTransitionError,
    JobNotFoundError,
    UnauthorizedJobAccessError,
)
from app.core.security import verify_token_hash
from app.db.models import (
    CreditLedgerEntry,
    CreditLedgerEntryType,
    CreditTopup,
    CreditTopupStatus,
    FrameStatus,
    JobStatus,
    PaymentMethod,
    PaymentStatus,
    RenderJob,
    User,
)
from app.db.repositories import (
    UNDELIVERED_STATUSES,
    CreditLedgerRepository,
    CreditTopupRepository,
    FrameRepository,
    JobRepository,
    UserRepository,
)
from app.providers.email.base import EmailProvider
from app.providers.payment.base import PaymentGateway
from app.providers.payment.mock_pix import MockPixGateway
from app.services.email_notification_service import EmailNotificationService, format_brl_from_cents
from app.services.job_service import JobService
from app.services.render_budget import ensure_render_capacity

logger = logging.getLogger(__name__)

ADMIN_KEY_PREFIX = "admin-adjust:"
TOPUP_ACTIVE_POLLING_THRESHOLD_SECONDS = 15


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def should_auto_poll_topup(
    topup: CreditTopup,
    *,
    now: datetime | None = None,
    threshold_seconds: int = TOPUP_ACTIVE_POLLING_THRESHOLD_SECONDS,
) -> bool:
    if topup.status != CreditTopupStatus.PENDING.value:
        return False
    current = now or datetime.now(UTC)
    return (current - _as_utc(topup.created_at)) >= timedelta(seconds=threshold_seconds)


def calculate_proportional_refund_centavos(
    *,
    quoted_price_centavos: int,
    total_frames: int,
    rendered_frames: int,
) -> tuple[str | None, int]:
    """Pure integer calculation of credit refund for PAUSED_BUDGET_CAP (zero floats).

    Returns `(entry_type, refund_centavos)` or `(None, 0)` if all frames were rendered.
    """
    price = int(quoted_price_centavos)
    total = int(total_frames)
    rendered = max(0, int(rendered_frames))

    if price <= 0:
        return None, 0
    if total <= 0 or rendered <= 0:
        return CreditLedgerEntryType.JOB_REFUND.value, price
    if rendered >= total:
        return None, 0

    unrendered = total - rendered
    proportional = (price * unrendered) // total
    if proportional <= 0:
        proportional = 1
    if price > 1 and proportional >= price:
        proportional = price - 1
    return CreditLedgerEntryType.JOB_PARTIAL_REFUND.value, proportional


@dataclass(frozen=True, slots=True)
class PayWithCreditsResult:
    job: RenderJob
    debited_centavos: int
    balance_after_centavos: int
    dispatched: bool


@dataclass(frozen=True, slots=True)
class TopupConfirmResult:
    topup: CreditTopup
    entry: CreditLedgerEntry | None
    newly_credited: bool
    balance_centavos: int


@dataclass(frozen=True, slots=True)
class AdminCreditAdjustmentResult:
    entry: CreditLedgerEntry
    created: bool


class CreditService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        gateway: PaymentGateway | None = None,
        job_service: JobService | None = None,
        email_provider: EmailProvider | None = None,
    ) -> None:
        self.session = session
        self.settings = settings
        self.gateway = gateway
        self.job_service = job_service
        self.users = UserRepository(session)
        self.jobs = JobRepository(session)
        self.frames = FrameRepository(session)
        self.topups = CreditTopupRepository(session)
        self.ledger = CreditLedgerRepository(session)
        self.notifications = EmailNotificationService(
            session=session,
            settings=settings,
            email_provider=email_provider,
        )

    async def _apply_ledger_entry_in_tx(
        self,
        *,
        user_id: UUID,
        entry_type: str,
        amount_centavos: int,
        idempotency_key: str,
        description: str | None = None,
        job_id: UUID | None = None,
        topup_id: UUID | None = None,
    ) -> tuple[CreditLedgerEntry, bool]:
        """Atomically lock user, verify idempotency, update balance, and append ledger entry."""
        delta = int(amount_centavos)
        if delta == 0:
            raise DomainError("Movimentação de créditos não pode ser zero.")

        user = await self.users.get_for_update(user_id)
        if user is None:
            raise DomainError("Conta de usuário não encontrada.")

        existing = await self.ledger.get_by_idempotency_key(idempotency_key)
        if existing is not None:
            return existing, False

        now = datetime.now(UTC)
        if delta < 0:
            upd = (
                update(User)
                .where(User.id == user_id)
                .where(User.credit_balance_centavos + delta >= 0)
                .values(
                    credit_balance_centavos=User.credit_balance_centavos + delta,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            res = await self.session.execute(upd)
            if res.rowcount != 1:
                raise InsufficientCreditsError(
                    "Saldo de créditos insuficiente. Recarregue sua carteira ou pague via Pix."
                )
        else:
            upd = (
                update(User)
                .where(User.id == user_id)
                .values(
                    credit_balance_centavos=User.credit_balance_centavos + delta,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            await self.session.execute(upd)

        balance_stmt = select(User.credit_balance_centavos).where(User.id == user_id)
        new_balance = int((await self.session.execute(balance_stmt)).scalar_one())

        entry = CreditLedgerEntry(
            user_id=user_id,
            entry_type=entry_type,
            amount_centavos=delta,
            balance_after_centavos=new_balance,
            job_id=job_id,
            topup_id=topup_id,
            idempotency_key=idempotency_key,
            description=description,
        )
        await self.ledger.append(entry)
        return entry, True

    async def get_balance(self, user_id: UUID) -> int:
        user = await self.users.get_by_id(user_id)
        if user is None:
            raise DomainError("Conta não encontrada.")
        return int(user.credit_balance_centavos)

    async def create_pix_topup(self, *, user: User, amount_centavos: int) -> CreditTopup:
        if self.gateway is None:
            raise DomainError("Gateway de pagamento não configurado.")
        amount = int(amount_centavos)
        min_cents = int(self.settings.credit_topup_min_centavos)
        max_cents = int(self.settings.credit_topup_max_centavos)
        if amount < min_cents or amount > max_cents:
            raise DomainError(
                f"Valor da recarga deve ficar entre {format_brl_from_cents(min_cents)} "
                f"e {format_brl_from_cents(max_cents)}."
            )

        # Lock the account so a double click waits here and then reuses the first charge.
        await self.users.get_for_update(user.id)
        now = datetime.now(UTC)
        reusable = await self.topups.find_reusable_pending(
            user_id=user.id,
            amount_centavos=amount,
            gateway=self.gateway.gateway_name,
            now=now,
        )
        if reusable is not None:
            await self.session.commit()
            return reusable

        pix_ttl = timedelta(minutes=max(5, int(self.settings.pix_expiration_minutes)))
        expires_at = now + pix_ttl
        topup_id = uuid.uuid4()
        idempotency_key = f"topup-pix-{topup_id}"

        charge = await self.gateway.create_pix_charge(
            job_id=f"topup-{topup_id}",
            amount_cents=amount,
            payer_email=user.email,
            description=f"Recarga de créditos RenderFarm — {format_brl_from_cents(amount)}",
            idempotency_key=idempotency_key,
            expires_at=expires_at,
        )

        topup = CreditTopup(
            id=topup_id,
            user_id=user.id,
            amount_centavos=amount,
            gateway=self.gateway.gateway_name,
            payment_method="pix",
            external_payment_id=charge.external_payment_id,
            status=CreditTopupStatus.PENDING.value,
            qr_code=charge.pix_copy_paste,
            qr_code_base64=charge.pix_qr_code,
            expires_at=expires_at,
            idempotency_key=idempotency_key,
        )
        await self.topups.create(topup)
        await self.session.commit()
        logger.info(
            "Created credit topup %s (%s) for user %s amount=%s centavos",
            topup.id,
            topup.external_payment_id,
            user.id,
            amount,
        )
        return topup

    async def credit_topup_confirm(
        self,
        topup_id: UUID,
        *,
        paid_at: datetime | None = None,
        commit: bool = True,
    ) -> TopupConfirmResult:
        """Idempotently mark a CreditTopup PAID and credit the user's ledger in one transaction."""
        topup = await self.topups.get_by_id(topup_id)
        if topup is None:
            raise DomainError("Recarga de créditos não encontrada.")

        ledger_key = f"topup-credit:{topup.id}"
        now = datetime.now(UTC)

        # Atomic conditional claim on CreditTopup status prevents duplicate credits across races
        claim_stmt = (
            update(CreditTopup)
            .where(CreditTopup.id == topup.id)
            .where(CreditTopup.status != CreditTopupStatus.PAID.value)
            .values(
                status=CreditTopupStatus.PAID.value,
                paid_at=paid_at or now,
            )
            .execution_options(synchronize_session=False)
        )
        res = await self.session.execute(claim_stmt)
        if res.rowcount != 1:
            existing_entry = await self.ledger.get_by_idempotency_key(ledger_key)
            balance = await self.get_balance(topup.user_id)
            refreshed = await self.topups.get_by_id(topup.id)
            return TopupConfirmResult(
                topup=refreshed or topup,
                entry=existing_entry,
                newly_credited=False,
                balance_centavos=balance,
            )

        entry_type = (
            CreditLedgerEntryType.TOPUP_CARD.value
            if topup.payment_method == "card"
            else CreditLedgerEntryType.TOPUP_PIX.value
        )
        method_label = "Cartão" if topup.payment_method == "card" else "Pix"
        entry, created = await self._apply_ledger_entry_in_tx(
            user_id=topup.user_id,
            entry_type=entry_type,
            amount_centavos=int(topup.amount_centavos),
            idempotency_key=ledger_key,
            topup_id=topup.id,
            description=(
                f"Recarga via {method_label} ({format_brl_from_cents(int(topup.amount_centavos))})"
            ),
        )
        if commit:
            await self.session.commit()

        refreshed = await self.topups.get_by_id(topup.id)
        return TopupConfirmResult(
            topup=refreshed or topup,
            entry=entry,
            newly_credited=created,
            balance_centavos=int(entry.balance_after_centavos),
        )

    async def sync_topup_internal(self, topup: CreditTopup) -> TopupConfirmResult:
        if self.gateway is None:
            raise DomainError("Gateway de pagamento não configurado.")
        if topup.status == CreditTopupStatus.PAID.value:
            existing = await self.ledger.get_by_idempotency_key(f"topup-credit:{topup.id}")
            return TopupConfirmResult(
                topup=topup,
                entry=existing,
                newly_credited=False,
                balance_centavos=await self.get_balance(topup.user_id),
            )
        if not topup.external_payment_id:
            return TopupConfirmResult(
                topup=topup,
                entry=None,
                newly_credited=False,
                balance_centavos=await self.get_balance(topup.user_id),
            )

        status_result = await self.gateway.get_payment_status(topup.external_payment_id)
        if status_result.status == PaymentStatus.APPROVED.value:
            if (
                status_result.amount_cents is not None
                and status_result.amount_cents < int(topup.amount_centavos)
            ):
                raise DomainError("Recarga aprovada com valor menor que o cobrado.")
            return await self.credit_topup_confirm(
                topup.id,
                paid_at=status_result.paid_at,
                commit=True,
            )

        if (
            status_result.status == PaymentStatus.EXPIRED.value
            and topup.status != CreditTopupStatus.EXPIRED.value
        ):
            topup.status = CreditTopupStatus.EXPIRED.value
            await self.session.commit()

        return TopupConfirmResult(
            topup=topup,
            entry=None,
            newly_credited=False,
            balance_centavos=await self.get_balance(topup.user_id),
        )

    async def get_user_topup(self, *, topup_id: UUID, user: User) -> CreditTopup:
        topup = await self.topups.get_by_id(topup_id)
        if topup is None or topup.user_id != user.id:
            raise JobNotFoundError("Recarga de créditos não encontrada.")
        return topup

    async def sync_user_topup(self, *, topup_id: UUID, user: User) -> TopupConfirmResult:
        topup = await self.get_user_topup(topup_id=topup_id, user=user)
        return await self.sync_topup_internal(topup)

    async def mock_approve_topup_dev_only(
        self,
        *,
        topup_id: UUID,
        user: User,
    ) -> TopupConfirmResult:
        """Approve a mock Pix top-up. Refused wherever real payments are possible."""
        if (
            self.settings.app_env not in {"development", "demo"}
            or not isinstance(self.gateway, MockPixGateway)
        ):
            raise UnauthorizedJobAccessError(
                "Simulação de aprovação de recarga disponível apenas em desenvolvimento ou demo."
            )
        topup = await self.get_user_topup(topup_id=topup_id, user=user)
        if not topup.external_payment_id:
            raise DomainError("Cobrança Pix da recarga não encontrada.")
        MockPixGateway.mark_approved(topup.external_payment_id)
        return await self.sync_topup_internal(topup)

    async def hold_job_credits(
        self,
        *,
        job_id: UUID,
        user: User,
        access_token: str | None = None,
    ) -> PayWithCreditsResult:
        """Atomically transition AWAITING_PAYMENT -> PAID, debit JOB_HOLD, and dispatch render."""
        job = await self.jobs.get_by_id(job_id)
        if job is None:
            raise JobNotFoundError("Job de renderização não encontrado.")

        # Ownership / safe claim check
        if job.user_id is not None and job.user_id != user.id:
            raise UnauthorizedJobAccessError("Este pedido pertence a outra conta.")
        if job.user_id is None:
            email_matches = job.customer_email.strip().lower() == user.email.strip().lower()
            token_matches = bool(
                access_token and verify_token_hash(access_token, job.access_token_hash)
            )
            if not email_matches and not token_matches:
                raise UnauthorizedJobAccessError(
                    "Você não tem permissão para pagar este pedido com sua conta."
                )

        if job.status != JobStatus.AWAITING_PAYMENT.value:
            raise InvalidStateTransitionError(
                current_status=job.status,
                target_status=JobStatus.PAID.value,
                job_id=str(job.id),
            )
        if not job.quoted_price_cents or int(job.quoted_price_cents) <= 0:
            raise DomainError("O orçamento deste job ainda não foi calculado.")

        await ensure_render_capacity(
            self.session, self.settings, job, extra_seconds=float(job.max_budget_sec or 0)
        )

        price_cents = int(job.quoted_price_cents)
        now = datetime.now(UTC)
        renewed_exp = now + timedelta(hours=self.settings.job_expiration_hours)

        try:
            # 1. Lock user row (PostgreSQL FOR UPDATE)
            locked_user = await self.users.get_for_update(user.id)
            if locked_user is None:
                raise DomainError("Conta não encontrada.")

            if int(locked_user.credit_balance_centavos) < price_cents:
                raise InsufficientCreditsError(
                    "Saldo de créditos insuficiente. Recarregue sua carteira ou pague via Pix."
                )

            # 2. Atomically claim job AWAITING_PAYMENT -> PAID inside the SAME transaction
            claim_stmt = (
                update(RenderJob)
                .where(RenderJob.id == job.id)
                .where(RenderJob.status == JobStatus.AWAITING_PAYMENT.value)
                .values(
                    user_id=user.id,
                    status=JobStatus.PAID.value,
                    payment_method=PaymentMethod.CREDITS.value,
                    paid_at=now,
                    expires_at=renewed_exp,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            claim_res = await self.session.execute(claim_stmt)
            if claim_res.rowcount != 1:
                await self.session.rollback()
                fresh = await self.jobs.get_by_id(job.id)
                raise InvalidStateTransitionError(
                    current_status=fresh.status if fresh else job.status,
                    target_status=JobStatus.PAID.value,
                    job_id=str(job.id),
                )

            # 3. Atomically debit user balance (guarded >= 0) and append JOB_HOLD ledger entry
            entry, _ = await self._apply_ledger_entry_in_tx(
                user_id=user.id,
                entry_type=CreditLedgerEntryType.JOB_HOLD.value,
                amount_centavos=-price_cents,
                idempotency_key=f"job-hold:{job.id}",
                job_id=job.id,
                description=f"Render {job.original_filename} (pedido {str(job.id)[:8]})",
            )

            await self.session.commit()
        except (InsufficientCreditsError, InvalidStateTransitionError):
            await self.session.rollback()
            raise
        except IntegrityError as exc:
            await self.session.rollback()
            raise InvalidStateTransitionError(
                current_status=job.status,
                target_status=JobStatus.PAID.value,
                job_id=str(job.id),
            ) from exc

        await self.session.refresh(job)
        fresh_job = job

        dispatched = False
        if self.job_service is not None:
            try:
                await self.job_service.dispatch_full_render(fresh_job)
                dispatched = True
            except Exception:
                logger.exception(
                    "Initial full-render dispatch failed for credit-paid job %s; "
                    "left in PAID for ReconcileService.",
                    fresh_job.id,
                )

        await self.notifications.notify_job_paid(fresh_job)
        return PayWithCreditsResult(
            job=fresh_job,
            debited_centavos=price_cents,
            balance_after_centavos=int(entry.balance_after_centavos),
            dispatched=dispatched,
        )

    async def refund_job_credits(
        self,
        job: RenderJob,
        *,
        reason: str | None = None,
    ) -> CreditLedgerEntry | None:
        """Idempotently refund a credit-paid job (full on failure/0 frames, proportional on cap)."""
        if job.payment_method != PaymentMethod.CREDITS.value:
            return None
        if job.user_id is None or not job.quoted_price_cents or int(job.quoted_price_cents) <= 0:
            return None

        existing_refund = await self.ledger.get_job_refund_entry(job.id)
        if existing_refund is not None:
            return None

        price_cents = int(job.quoted_price_cents)
        entry_type: str | None = None
        refund_centavos = 0
        desc = ""
        short_id = str(job.id)[:8]

        if job.status in UNDELIVERED_STATUSES and not job.r2_output_key:
            entry_type = CreditLedgerEntryType.JOB_REFUND.value
            refund_centavos = price_cents
            desc = (
                reason
                or f"Estorno integral em créditos — pedido {short_id} ({job.original_filename})"
            )
        elif job.status == JobStatus.PAUSED_BUDGET_CAP.value:
            job_frames = await self.frames.list_by_job(job.id)
            inspection = job.inspection_json or {}
            total_frames = len(job_frames) or int(inspection.get("total_frames") or 0)
            rendered_frames = sum(
                1 for frame in job_frames if frame.status == FrameStatus.RENDERED.value
            )
            entry_type, refund_centavos = calculate_proportional_refund_centavos(
                quoted_price_centavos=price_cents,
                total_frames=total_frames,
                rendered_frames=rendered_frames,
            )
            if entry_type == CreditLedgerEntryType.JOB_REFUND.value:
                desc = (
                    f"Estorno integral (teto atingido sem quadros prontos) — "
                    f"pedido {short_id} ({job.original_filename})"
                )
            elif entry_type == CreditLedgerEntryType.JOB_PARTIAL_REFUND.value:
                unrendered = max(0, total_frames - rendered_frames)
                desc = (
                    f"Estorno parcial ({unrendered} de {total_frames} quadros não renderizados) "
                    f"— pedido {short_id} ({job.original_filename})"
                )

        if not entry_type or refund_centavos <= 0:
            return None

        try:
            entry, created = await self._apply_ledger_entry_in_tx(
                user_id=job.user_id,
                entry_type=entry_type,
                amount_centavos=refund_centavos,
                idempotency_key=f"job-refund:{job.id}",
                job_id=job.id,
                description=desc,
            )
            await self.session.commit()
            if created:
                logger.warning(
                    "Issued %s of %s centavos in credits for job %s (user=%s)",
                    entry_type,
                    refund_centavos,
                    job.id,
                    job.user_id,
                )
                return entry
            return None
        except IntegrityError:
            await self.session.rollback()
            return None

    async def grant_demo_credits(self, user_id: UUID) -> None:
        """Give a new demo visitor play money. The caller commits."""
        if not self.settings.is_demo:
            raise DomainError("Créditos de demonstração existem apenas em APP_ENV=demo.")
        await self._apply_ledger_entry_in_tx(
            user_id=user_id,
            entry_type=CreditLedgerEntryType.DEMO_GRANT.value,
            amount_centavos=int(self.settings.demo_welcome_credits_centavos),
            idempotency_key=f"demo-grant:{user_id}",
            description="Créditos fictícios da demonstração",
        )

    async def adjust_credits_admin(
        self,
        *,
        user_id: UUID,
        amount_centavos: int,
        idempotency_key: str,
        reason: str,
        admin_email: str,
    ) -> AdminCreditAdjustmentResult:
        """Append an idempotent ADMIN_ADJUSTMENT ledger entry for support operations."""
        amount = int(amount_centavos)
        clean_reason = reason.strip()
        raw_key = idempotency_key.strip()
        # Own namespace: an admin key can never collide with (and block) a job refund key.
        clean_key = f"{ADMIN_KEY_PREFIX}{raw_key}"
        actor = admin_email.strip().lower()
        if amount == 0:
            raise DomainError("Ajuste administrativo não pode ser zero.")
        if not clean_reason:
            raise DomainError("Motivo do ajuste administrativo é obrigatório.")
        max_adjust = int(self.settings.admin_adjust_max_centavos)
        if abs(amount) > max_adjust:
            raise DomainError(
                f"Ajuste acima do limite de {format_brl_from_cents(max_adjust)} por operação."
            )
        if not raw_key:
            raise DomainError("Chave de idempotência é obrigatória.")

        existing = await self.ledger.get_by_idempotency_key(clean_key)
        if existing is not None:
            if (
                existing.user_id != user_id
                or int(existing.amount_centavos) != amount
                or existing.entry_type != CreditLedgerEntryType.ADMIN_ADJUSTMENT.value
            ):
                raise AdminAdjustmentConflictError(
                    "Chave de idempotência já usada para outro ajuste administrativo."
                )
            return AdminCreditAdjustmentResult(entry=existing, created=False)

        entry, created = await self._apply_ledger_entry_in_tx(
            user_id=user_id,
            entry_type=CreditLedgerEntryType.ADMIN_ADJUSTMENT.value,
            amount_centavos=amount,
            idempotency_key=clean_key,
            description=f"Ajuste administrativo por {actor}: {clean_reason}",
        )
        await self.session.commit()
        return AdminCreditAdjustmentResult(entry=entry, created=created)

    async def record_chargeback_reversal(
        self,
        *,
        user_id: UUID,
        amount_centavos: int,
        idempotency_key: str,
        topup_id: UUID | None = None,
        description: str | None = None,
    ) -> CreditLedgerEntry:
        """Record an administrative CHARGEBACK_REVERSAL entry (clamped to never go below 0)."""
        amount = abs(int(amount_centavos))
        if amount <= 0:
            raise DomainError("Valor do estorno de chargeback deve ser positivo.")

        user = await self.users.get_for_update(user_id)
        if user is None:
            raise DomainError("Conta de usuário não encontrada.")

        existing = await self.ledger.get_by_idempotency_key(idempotency_key)
        if existing is not None:
            return existing

        debit = min(amount, int(user.credit_balance_centavos))
        if debit <= 0:
            raise InsufficientCreditsError(
                "Saldo zerado; não é possível debitar chargeback sem saldo disponível."
            )

        entry, _ = await self._apply_ledger_entry_in_tx(
            user_id=user_id,
            entry_type=CreditLedgerEntryType.CHARGEBACK_REVERSAL.value,
            amount_centavos=-debit,
            idempotency_key=idempotency_key,
            topup_id=topup_id,
            description=description or "Reversão de chargeback de cartão",
        )
        await self.session.commit()
        return entry
