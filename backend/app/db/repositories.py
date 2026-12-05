from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import (
    FrameStatus,
    JobFrame,
    JobStatus,
    Payment,
    PaymentStatus,
    RenderJob,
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

    async def get_for_update(self, job_id: UUID) -> RenderJob | None:
        """Fetch a RenderJob with row-level lock when supported (PostgreSQL)."""
        stmt = select(RenderJob).where(RenderJob.id == job_id).with_for_update()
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

    async def list_expired_jobs(self, now: datetime) -> list[RenderJob]:
        """List expired jobs eligible for retention purge, never deleting active/paid runs."""
        excluded = set(ACTIVE_PROTECTED_JOB_STATUSES) | {JobStatus.EXPIRED.value}
        stmt = (
            select(RenderJob)
            .where(RenderJob.expires_at.is_not(None))
            .where(RenderJob.expires_at < now)
            .where(RenderJob.status.not_in(excluded))
            .options(selectinload(RenderJob.frames))
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def list_jobs_by_statuses(
        self,
        statuses: list[str],
        *,
        with_relations: bool = True,
    ) -> list[RenderJob]:
        stmt = select(RenderJob).where(RenderJob.status.in_(statuses))
        if with_relations:
            stmt = stmt.options(
                selectinload(RenderJob.frames),
                selectinload(RenderJob.payments),
            )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def list_refundable_unfulfilled_jobs(self) -> list[RenderJob]:
        """Find FAILED/EXPIRED jobs that have an APPROVED payment and no delivered output zip."""
        stmt = (
            select(RenderJob)
            .join(Payment, Payment.job_id == RenderJob.id)
            .where(
                RenderJob.status.in_(
                    [JobStatus.FAILED.value, JobStatus.EXPIRED.value]
                )
            )
            .where(RenderJob.r2_output_key.is_(None))
            .where(Payment.status == PaymentStatus.APPROVED.value)
            .options(selectinload(RenderJob.payments))
            .distinct()
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())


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
