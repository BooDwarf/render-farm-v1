"""PostgreSQL 16 persistence, JSONB, FOR UPDATE lock, and unique constraint tests.

Runs automatically in GitHub Actions CI (where TEST_DATABASE_URL points to postgres:16)
or locally whenever TEST_DATABASE_URL is exported.
"""

import os
import uuid

import pytest
from sqlalchemy import text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.security import generate_access_token, hash_token
from app.db.models import FrameStatus, JobFrame, JobStatus, RenderJob, WebhookEvent
from app.db.repositories import JobRepository
from app.services.state_machine import transition_job

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")


@pytest.mark.skipif(
    not TEST_DATABASE_URL.startswith("postgresql"),
    reason="Set TEST_DATABASE_URL=postgresql+asyncpg://... to run real PostgreSQL tests.",
)
async def test_postgresql_real_jsonb_locks_and_idempotency_constraints() -> None:
    engine = create_async_engine(TEST_DATABASE_URL, echo=False)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    job_id = uuid.uuid4()
    event_id = f"pg-evt-{uuid.uuid4().hex}"

    try:
        async with session_factory() as session:
            # Verify Alembic migrations applied cleanly
            version_row = await session.execute(text("SELECT version_num FROM alembic_version"))
            assert version_row.scalar_one() == "0001_initial_schema"

            job = RenderJob(
                id=job_id,
                customer_email="pg@estudio.com.br",
                access_token_hash=hash_token(generate_access_token()),
                status=JobStatus.CREATED.value,
                original_filename="pg_test.blend",
                file_size_bytes=4096,
                inspection_json={"render_engine": "CYCLES", "total_frames": 10},
                sample_frames_json=[1, 5, 10],
            )
            session.add(job)
            transition_job(job, JobStatus.UPLOADED)
            transition_job(job, JobStatus.INSPECTING)
            transition_job(job, JobStatus.INSPECTED)
            transition_job(job, JobStatus.PREVIEWING)
            transition_job(job, JobStatus.AWAITING_PAYMENT)
            await session.commit()

            # Verify row lock (SELECT ... FOR UPDATE) + JSONB persistence
            repo = JobRepository(session)
            locked = await repo.get_for_update(job_id)
            assert locked is not None
            assert locked.inspection_json == {"render_engine": "CYCLES", "total_frames": 10}

            # Atomic conditional UPDATE wins strictly once
            r1 = await session.execute(
                update(RenderJob)
                .where(RenderJob.id == job_id)
                .where(RenderJob.status == JobStatus.AWAITING_PAYMENT.value)
                .values(status=JobStatus.PAID.value)
            )
            r2 = await session.execute(
                update(RenderJob)
                .where(RenderJob.id == job_id)
                .where(RenderJob.status == JobStatus.AWAITING_PAYMENT.value)
                .values(status=JobStatus.PAID.value)
            )
            assert r1.rowcount == 1
            assert r2.rowcount == 0
            await session.commit()

            # Unique constraint on (job_id, frame_number)
            session.add(JobFrame(job_id=job_id, frame_number=1, status=FrameStatus.RENDERED.value))
            await session.commit()
            session.add(JobFrame(job_id=job_id, frame_number=1, status=FrameStatus.PENDING.value))
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()

            # Unique constraint on webhook_events.provider_event_id
            session.add(
                WebhookEvent(gateway="mercadopago", provider_event_id=event_id, payload_hash="h1")
            )
            await session.commit()
            session.add(
                WebhookEvent(gateway="mercadopago", provider_event_id=event_id, payload_hash="h1")
            )
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()
    finally:
        # Clean up test rows
        async with session_factory() as cleanup:
            await cleanup.execute(
                text("DELETE FROM webhook_events WHERE provider_event_id = :eid"),
                {"eid": event_id},
            )
            await cleanup.execute(
                text("DELETE FROM render_jobs WHERE id = :jid"),
                {"jid": job_id},
            )
            await cleanup.commit()
        await engine.dispose()
