from datetime import datetime
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import FrameStatus, JobFrame, JobStatus, Payment, RenderJob, WebhookEvent


class JobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, job: RenderJob) -> RenderJob:
        self.session.add(job)
        await self.session.flush()
        return job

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

    async def list_expired_jobs(self, now: datetime) -> list[RenderJob]:
        stmt = (
            select(RenderJob)
            .where(RenderJob.expires_at.is_not(None))
            .where(RenderJob.expires_at < now)
            .where(RenderJob.status != JobStatus.EXPIRED.value)
            .options(selectinload(RenderJob.frames))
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
