from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import (
    AuthOtpCode,
    CreditLedgerEntry,
    CreditLedgerEntryType,
    CreditTopup,
    CreditTopupStatus,
    FrameStatus,
    JobFrame,
    JobStatus,
    Payment,
    PaymentMethod,
    PaymentStatus,
    RecoveryToken,
    RenderJob,
    User,
    UserSession,
    WebhookEvent,
)

# Active in-flight statuses must NEVER be purged by the 24h storage cleanup job.
# Stuck jobs in these states are recovered first by ReconcileService (with refund if paid).
ACTIVE_PROTECTED_JOB_STATUSES: frozenset[str] = frozenset(
    {
        JobStatus.INSPECTING.value,
        JobStatus.PREVIEWING.value,
        JobStatus.PAID.value,
        JobStatus.QUEUED.value,
        JobStatus.RENDERING.value,
        JobStatus.PACKAGING.value,
    }
)

UNDELIVERED_STATUSES = (
    JobStatus.FAILED.value,
    JobStatus.EXPIRED.value,
    JobStatus.PAUSED_BUDGET_CAP.value,
)


class JobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, job: RenderJob) -> RenderJob:
        self.session.add(job)
        await self.flush()
        return job

    async def flush(self) -> None:
        await self.session.flush()

    async def get_by_id(self, job_id: UUID, *, with_relations: bool = False) -> RenderJob | None:
        stmt = select(RenderJob).where(RenderJob.id == job_id)
        if with_relations:
            stmt = stmt.options(
                selectinload(RenderJob.frames),
                selectinload(RenderJob.payments),
            )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_for_update(
        self, job_id: UUID, *, with_relations: bool = False
    ) -> RenderJob | None:
        """Fetch the current row, locked until commit when supported (PostgreSQL)."""
        stmt = (
            select(RenderJob)
            .where(RenderJob.id == job_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if with_relations:
            stmt = stmt.options(
                selectinload(RenderJob.frames),
                selectinload(RenderJob.payments),
            )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def claim_transition(
        self,
        *,
        job_id: UUID,
        from_status: JobStatus | str,
        to_status: JobStatus | str,
        extra_values: dict[str, Any] | None = None,
    ) -> bool:
        """Atomic conditional UPDATE ... WHERE status = :from_status preventing races."""
        from_val = JobStatus(from_status).value
        to_val = JobStatus(to_status).value
        values: dict[str, Any] = {"status": to_val}
        if extra_values:
            values.update(extra_values)
        stmt = (
            update(RenderJob)
            .where(RenderJob.id == job_id)
            .where(RenderJob.status == from_val)
            .values(**values)
        )
        result = await self.session.execute(stmt)
        return bool(result.rowcount == 1)

    async def count_recent_previews(
        self,
        *,
        customer_email: str,
        client_ip_hash: str | None,
        since: datetime,
    ) -> int:
        """Count previews requested in the sliding window by email OR IP hash."""
        conditions = [RenderJob.customer_email == customer_email.lower()]
        if client_ip_hash:
            conditions.append(RenderJob.client_ip_hash == client_ip_hash)

        stmt = (
            select(func.count(RenderJob.id))
            .where(RenderJob.preview_requested_at.is_not(None))
            .where(RenderJob.preview_requested_at >= since)
            .where(or_(*conditions))
        )
        result = await self.session.execute(stmt)
        return int(result.scalar_one())

    async def count_daily_global_previews(self, *, since: datetime) -> int:
        """Count total preview renders requested globally since `since` (spend cap)."""
        stmt = (
            select(func.count(RenderJob.id))
            .where(RenderJob.preview_requested_at.is_not(None))
            .where(RenderJob.preview_requested_at >= since)
        )
        result = await self.session.execute(stmt)
        return int(result.scalar_one())

    async def count_recent_created_jobs(
        self,
        *,
        client_ip_hash: str,
        since: datetime,
    ) -> int:
        """Count jobs created from the same IP hash within the sliding window."""
        stmt = (
            select(func.count(RenderJob.id))
            .where(RenderJob.client_ip_hash == client_ip_hash)
            .where(RenderJob.created_at >= since)
        )
        result = await self.session.execute(stmt)
        return int(result.scalar_one())

    async def list_expired_job_ids(self, now: datetime) -> list[UUID]:
        """Ids of jobs past retention, never including active or paid runs."""
        excluded = set(ACTIVE_PROTECTED_JOB_STATUSES) | {JobStatus.EXPIRED.value}
        stmt = (
            select(RenderJob.id)
            .where(RenderJob.expires_at < now)
            .where(RenderJob.status.not_in(excluded))
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def claim_expired(self, *, job_id: UUID, now: datetime) -> bool:
        """Mark a job EXPIRED only if it is still past retention and not active.

        A payment that lands after the job was listed renews expires_at and moves it to PAID,
        so this UPDATE matches nothing and the customer's files are kept.
        """
        excluded = set(ACTIVE_PROTECTED_JOB_STATUSES) | {JobStatus.EXPIRED.value}
        stmt = (
            update(RenderJob)
            .where(RenderJob.id == job_id)
            .where(RenderJob.expires_at < now)
            .where(RenderJob.status.not_in(excluded))
            .values(status=JobStatus.EXPIRED.value, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        return (await self.session.execute(stmt)).rowcount == 1

    async def list_unpurged_expired_job_ids(self) -> list[UUID]:
        stmt = (
            select(RenderJob.id)
            .where(RenderJob.status == JobStatus.EXPIRED.value)
            .where(RenderJob.storage_purged_at.is_(None))
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_ids_by_statuses(self, statuses: list[str]) -> list[UUID]:
        stmt = (
            select(RenderJob.id)
            .where(RenderJob.status.in_(statuses))
            .order_by(RenderJob.created_at.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_refundable_unfulfilled_job_ids(self) -> list[UUID]:
        """Undelivered direct-Pix jobs (no zip at all) that still hold an APPROVED payment."""
        stmt = (
            select(RenderJob.id)
            .join(Payment, Payment.job_id == RenderJob.id)
            .where(RenderJob.status.in_(UNDELIVERED_STATUSES))
            .where(
                or_(
                    RenderJob.payment_method.is_(None),
                    RenderJob.payment_method != PaymentMethod.CREDITS.value,
                )
            )
            .where(RenderJob.r2_output_key.is_(None))
            .where(Payment.status == PaymentStatus.APPROVED.value)
            .distinct()
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_refundable_credit_job_ids(self) -> list[UUID]:
        """Credit-paid jobs that were not (fully) delivered and have no refund entry yet."""
        refunded_job_ids = select(CreditLedgerEntry.job_id).where(
            CreditLedgerEntry.entry_type.in_(
                [
                    CreditLedgerEntryType.JOB_REFUND.value,
                    CreditLedgerEntryType.JOB_PARTIAL_REFUND.value,
                ]
            ),
            CreditLedgerEntry.job_id.is_not(None),
        )
        stmt = (
            select(RenderJob.id)
            .where(RenderJob.payment_method == PaymentMethod.CREDITS.value)
            .where(RenderJob.user_id.is_not(None))
            .where(
                or_(
                    RenderJob.status.in_(UNDELIVERED_STATUSES)
                    & RenderJob.r2_output_key.is_(None),
                    RenderJob.status == JobStatus.PAUSED_BUDGET_CAP.value,
                )
            )
            .where(RenderJob.id.not_in(refunded_job_ids))
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_active_jobs_by_email(
        self,
        email: str,
        *,
        now: datetime,
        limit: int = 10,
    ) -> list[RenderJob]:
        """List active non-expired jobs for a customer email, newest first."""
        normalized_email = email.strip().lower()
        stmt = (
            select(RenderJob)
            .where(func.lower(RenderJob.customer_email) == normalized_email)
            .where(RenderJob.status != JobStatus.EXPIRED.value)
            .where(or_(RenderJob.expires_at.is_(None), RenderJob.expires_at > now))
            .order_by(RenderJob.created_at.desc())
            .limit(max(1, limit))
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def claim_unowned_jobs_by_email(self, *, email: str, user_id: UUID) -> list[UUID]:
        """Bind unclaimed guest jobs matching a verified email to user_id."""
        normalized_email = email.strip().lower()
        select_stmt = (
            select(RenderJob.id)
            .where(RenderJob.user_id.is_(None))
            .where(func.lower(RenderJob.customer_email) == normalized_email)
        )
        matching_ids = list((await self.session.execute(select_stmt)).scalars().all())
        if not matching_ids:
            return []
        update_stmt = (
            update(RenderJob)
            .where(RenderJob.id.in_(matching_ids))
            .where(RenderJob.user_id.is_(None))
            .values(user_id=user_id)
            .execution_options(synchronize_session=False)
        )
        await self.session.execute(update_stmt)
        return matching_ids

    async def list_jobs_by_user(
        self,
        user_id: UUID,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[RenderJob], int]:
        """Return paginated job history for an authenticated user (newest first)."""
        count_stmt = select(func.count(RenderJob.id)).where(RenderJob.user_id == user_id)
        total = int((await self.session.execute(count_stmt)).scalar_one())

        items_stmt = (
            select(RenderJob)
            .where(RenderJob.user_id == user_id)
            .options(
                selectinload(RenderJob.frames),
                selectinload(RenderJob.payments),
            )
            .order_by(RenderJob.created_at.desc())
            .limit(max(1, limit))
            .offset(max(0, offset))
        )
        items = list((await self.session.execute(items_stmt)).scalars().all())
        return items, total


class FrameRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_by_job(self, job_id: UUID) -> list[JobFrame]:
        stmt = (
            select(JobFrame)
            .where(JobFrame.job_id == job_id)
            .order_by(JobFrame.frame_number.asc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def list_pending_frames(self, job_id: UUID) -> list[JobFrame]:
        stmt = (
            select(JobFrame)
            .where(JobFrame.job_id == job_id)
            .where(JobFrame.status != FrameStatus.RENDERED.value)
            .order_by(JobFrame.frame_number.asc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_job_and_number(self, job_id: UUID, frame_number: int) -> JobFrame | None:
        stmt = select(JobFrame).where(
            JobFrame.job_id == job_id,
            JobFrame.frame_number == frame_number,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def upsert_frame(
        self,
        *,
        job_id: UUID,
        frame_number: int,
        status: str,
        is_sample: bool,
        r2_clean_key: str | None = None,
        r2_watermarked_key: str | None = None,
        pure_render_sec: float | None = None,
    ) -> JobFrame:
        existing = await self.get_by_job_and_number(job_id, frame_number)
        if existing is None:
            frame = JobFrame(
                job_id=job_id,
                frame_number=frame_number,
                status=status,
                is_sample=is_sample,
                r2_clean_key=r2_clean_key,
                r2_watermarked_key=r2_watermarked_key,
                pure_render_sec=pure_render_sec,
            )
            self.session.add(frame)
            await self.session.flush()
            return frame

        existing.status = status
        if is_sample:
            existing.is_sample = True
        if r2_clean_key is not None:
            existing.r2_clean_key = r2_clean_key
        if r2_watermarked_key is not None:
            existing.r2_watermarked_key = r2_watermarked_key
        if pure_render_sec is not None:
            existing.pure_render_sec = pure_render_sec
        await self.session.flush()
        return existing


class PaymentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, payment: Payment) -> Payment:
        self.session.add(payment)
        await self.session.flush()
        return payment

    async def get_by_external_id(self, external_payment_id: str) -> Payment | None:
        stmt = select(Payment).where(Payment.external_payment_id == external_payment_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_latest_for_job(self, job_id: UUID) -> Payment | None:
        stmt = (
            select(Payment)
            .where(Payment.job_id == job_id)
            .order_by(Payment.created_at.desc())
            .limit(1)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_id(self, payment_id: UUID) -> Payment | None:
        stmt = (
            select(Payment)
            .where(Payment.id == payment_id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_stray_payment_ids(self) -> list[UUID]:
        """Charges that did not pay for their job but may still hold the customer's money.

        PENDING: the job moved on without this charge, so it might be paid later.
        APPROVED: the job was settled by another charge or by credits, so this is a double payment.
        """
        settled_elsewhere = or_(
            RenderJob.payment_method == PaymentMethod.CREDITS.value,
            RenderJob.settled_payment_id.is_not(None)
            & (RenderJob.settled_payment_id != Payment.id),
        )
        stmt = (
            select(Payment.id)
            .join(RenderJob, RenderJob.id == Payment.job_id)
            .where(
                or_(
                    (Payment.status == PaymentStatus.PENDING.value)
                    & (RenderJob.status != JobStatus.AWAITING_PAYMENT.value),
                    (Payment.status == PaymentStatus.APPROVED.value) & settled_elsewhere,
                )
            )
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def has_other_received_payment(self, *, job_id: UUID, payment_id: UUID) -> bool:
        stmt = (
            select(func.count(Payment.id))
            .where(Payment.job_id == job_id)
            .where(Payment.id != payment_id)
            .where(
                Payment.status.in_(
                    [PaymentStatus.APPROVED.value, PaymentStatus.REFUNDED.value]
                )
            )
        )
        return int((await self.session.execute(stmt)).scalar_one()) > 0

    async def count_for_job(self, job_id: UUID) -> int:
        stmt = select(func.count(Payment.id)).where(Payment.job_id == job_id)
        result = await self.session.execute(stmt)
        return int(result.scalar_one())


class WebhookEventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def exists(self, provider_event_id: str) -> bool:
        stmt = select(WebhookEvent.id).where(
            WebhookEvent.provider_event_id == provider_event_id
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none() is not None

    async def create(self, event: WebhookEvent) -> WebhookEvent:
        self.session.add(event)
        await self.session.flush()
        return event


class RecoveryTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, token: RecoveryToken) -> RecoveryToken:
        self.session.add(token)
        await self.session.flush()
        return token

    async def consume_atomic(
        self,
        *,
        token_hash: str,
        now: datetime,
    ) -> RecoveryToken | None:
        """Atomically mark a single-use unexpired recovery token as used."""
        stmt = (
            update(RecoveryToken)
            .where(RecoveryToken.token_hash == token_hash)
            .where(RecoveryToken.used_at.is_(None))
            .where(RecoveryToken.expires_at > now)
            .values(used_at=now)
            .execution_options(synchronize_session=False)
        )
        result = await self.session.execute(stmt)
        if result.rowcount != 1:
            return None
        fetch_stmt = (
            select(RecoveryToken)
            .where(RecoveryToken.token_hash == token_hash)
            .execution_options(populate_existing=True)
        )
        fetched = await self.session.execute(fetch_stmt)
        return fetched.scalar_one_or_none()


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, user_id: UUID) -> User | None:
        stmt = select(User).where(User.id == user_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_for_update(self, user_id: UUID) -> User | None:
        """Fetch a User row with SELECT ... FOR UPDATE lock to serialize balance mutations."""
        stmt = (
            select(User)
            .where(User.id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_email(self, email: str) -> User | None:
        normalized = email.strip().lower()
        stmt = select(User).where(func.lower(User.email) == normalized)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_or_create_by_email(self, email: str, *, now: datetime) -> User:
        """Atomically fetch or create a User by normalized email."""
        normalized = email.strip().lower()
        existing = await self.get_by_email(normalized)
        if existing is not None:
            existing.last_login_at = now
            await self.session.flush()
            return existing

        try:
            async with self.session.begin_nested():
                user = User(
                    email=normalized,
                    credit_balance_centavos=0,
                    last_login_at=now,
                )
                self.session.add(user)
                await self.session.flush()
                return user
        except IntegrityError:
            existing = await self.get_by_email(normalized)
            if existing is None:
                raise
            existing.last_login_at = now
            await self.session.flush()
            return existing


class AuthOtpRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def invalidate_active_for_email(self, *, email: str, now: datetime) -> None:
        normalized = email.strip().lower()
        stmt = (
            update(AuthOtpCode)
            .where(func.lower(AuthOtpCode.email) == normalized)
            .where(AuthOtpCode.used_at.is_(None))
            .values(used_at=now)
            .execution_options(synchronize_session=False)
        )
        await self.session.execute(stmt)

    async def create(self, otp: AuthOtpCode) -> AuthOtpCode:
        self.session.add(otp)
        await self.session.flush()
        return otp

    async def get_latest_active_for_email(
        self,
        *,
        email: str,
        now: datetime,
    ) -> AuthOtpCode | None:
        normalized = email.strip().lower()
        stmt = (
            select(AuthOtpCode)
            .where(func.lower(AuthOtpCode.email) == normalized)
            .where(AuthOtpCode.used_at.is_(None))
            .where(AuthOtpCode.expires_at > now)
            .order_by(AuthOtpCode.created_at.desc())
            .limit(1)
            .execution_options(populate_existing=True)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def record_failed_attempt(self, *, otp_id: UUID, now: datetime) -> AuthOtpCode | None:
        """Atomically increment attempts and burn the OTP if attempts >= max_attempts."""
        stmt = (
            update(AuthOtpCode)
            .where(AuthOtpCode.id == otp_id)
            .where(AuthOtpCode.used_at.is_(None))
            .values(
                attempts=AuthOtpCode.attempts + 1,
                used_at=case(
                    (AuthOtpCode.attempts + 1 >= AuthOtpCode.max_attempts, now),
                    else_=None,
                ),
            )
            .execution_options(synchronize_session=False)
        )
        await self.session.execute(stmt)
        fetch_stmt = (
            select(AuthOtpCode)
            .where(AuthOtpCode.id == otp_id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(fetch_stmt)).scalar_one_or_none()

    async def consume_atomic(self, *, otp_id: UUID, now: datetime) -> bool:
        """Atomically mark an active OTP as consumed strictly once."""
        stmt = (
            update(AuthOtpCode)
            .where(AuthOtpCode.id == otp_id)
            .where(AuthOtpCode.used_at.is_(None))
            .where(AuthOtpCode.expires_at > now)
            .where(AuthOtpCode.attempts < AuthOtpCode.max_attempts)
            .values(used_at=now)
            .execution_options(synchronize_session=False)
        )
        result = await self.session.execute(stmt)
        return bool(result.rowcount == 1)


class UserSessionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, user_session: UserSession) -> UserSession:
        self.session.add(user_session)
        await self.session.flush()
        return user_session

    async def get_active_by_token_hash(
        self,
        *,
        token_hash: str,
        now: datetime,
    ) -> UserSession | None:
        stmt = (
            select(UserSession)
            .where(UserSession.session_token_hash == token_hash)
            .where(UserSession.revoked_at.is_(None))
            .where(UserSession.expires_at > now)
            .options(selectinload(UserSession.user))
            .execution_options(populate_existing=True)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def revoke_by_token_hash(self, *, token_hash: str, now: datetime) -> bool:
        stmt = (
            update(UserSession)
            .where(UserSession.session_token_hash == token_hash)
            .where(UserSession.revoked_at.is_(None))
            .values(revoked_at=now)
            .execution_options(synchronize_session=False)
        )
        result = await self.session.execute(stmt)
        return bool(result.rowcount == 1)


class CreditTopupRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, topup: CreditTopup) -> CreditTopup:
        self.session.add(topup)
        await self.session.flush()
        return topup

    async def get_by_id(self, topup_id: UUID) -> CreditTopup | None:
        stmt = (
            select(CreditTopup)
            .where(CreditTopup.id == topup_id)
            .execution_options(populate_existing=True)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_external_id(self, external_payment_id: str) -> CreditTopup | None:
        stmt = (
            select(CreditTopup)
            .where(CreditTopup.external_payment_id == external_payment_id)
            .execution_options(populate_existing=True)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def find_reusable_pending(
        self, *, user_id: UUID, amount_centavos: int, gateway: str, now: datetime
    ) -> CreditTopup | None:
        stmt = (
            select(CreditTopup)
            .where(CreditTopup.user_id == user_id)
            .where(CreditTopup.status == CreditTopupStatus.PENDING.value)
            .where(CreditTopup.amount_centavos == amount_centavos)
            .where(CreditTopup.gateway == gateway)
            .where(CreditTopup.expires_at > now)
            .order_by(CreditTopup.created_at.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_pending_topup_ids(self) -> list[UUID]:
        stmt = (
            select(CreditTopup.id)
            .where(CreditTopup.status == CreditTopupStatus.PENDING.value)
            .order_by(CreditTopup.created_at.asc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())


class CreditLedgerRepository:
    """Strictly append-only repository for credit_ledger_entries."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def append(self, entry: CreditLedgerEntry) -> CreditLedgerEntry:
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def get_by_idempotency_key(self, idempotency_key: str) -> CreditLedgerEntry | None:
        stmt = select(CreditLedgerEntry).where(
            CreditLedgerEntry.idempotency_key == idempotency_key
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_job_refund_entry(self, job_id: UUID) -> CreditLedgerEntry | None:
        stmt = select(CreditLedgerEntry).where(
            CreditLedgerEntry.job_id == job_id,
            CreditLedgerEntry.entry_type.in_(
                [
                    CreditLedgerEntryType.JOB_REFUND.value,
                    CreditLedgerEntryType.JOB_PARTIAL_REFUND.value,
                ]
            ),
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def map_job_refunds(self, job_ids: list[UUID]) -> dict[UUID, CreditLedgerEntry]:
        if not job_ids:
            return {}
        stmt = select(CreditLedgerEntry).where(
            CreditLedgerEntry.job_id.in_(job_ids),
            CreditLedgerEntry.entry_type.in_(
                [
                    CreditLedgerEntryType.JOB_REFUND.value,
                    CreditLedgerEntryType.JOB_PARTIAL_REFUND.value,
                ]
            ),
        )
        entries = list((await self.session.execute(stmt)).scalars().all())
        return {e.job_id: e for e in entries if e.job_id is not None}

    async def list_by_user(
        self,
        user_id: UUID,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[CreditLedgerEntry], int]:
        count_stmt = select(func.count(CreditLedgerEntry.id)).where(
            CreditLedgerEntry.user_id == user_id
        )
        total = int((await self.session.execute(count_stmt)).scalar_one())

        items_stmt = (
            select(CreditLedgerEntry)
            .where(CreditLedgerEntry.user_id == user_id)
            .order_by(CreditLedgerEntry.created_at.desc(), CreditLedgerEntry.id.desc())
            .limit(max(1, limit))
            .offset(max(0, offset))
        )
        items = list((await self.session.execute(items_stmt)).scalars().all())
        return items, total
