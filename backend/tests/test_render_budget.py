"""The site stops taking money before the GPU provider would stop rendering."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import RenderCapacityError
from app.core.security import generate_access_token, hash_token
from app.db.models import JobStatus, RenderJob
from app.services.render_budget import ensure_render_capacity


async def _job(session: AsyncSession, *, max_budget_sec: float) -> RenderJob:
    job = RenderJob(
        status=JobStatus.AWAITING_PAYMENT.value,
        customer_email="a@example.com",
        access_token_hash=hash_token(generate_access_token()),
        original_filename="cena.blend",
        file_size_bytes=1,
        max_budget_sec=max_budget_sec,
    )
    session.add(job)
    await session.commit()
    return job


@pytest.mark.asyncio
async def test_refuses_an_order_the_monthly_budget_cannot_cover(db_session: AsyncSession) -> None:
    job = await _job(db_session, max_budget_sec=3600)
    settings = Settings(render_monthly_budget_usd=0.50, modal_gpu_hourly_usd_l4=0.80)

    with pytest.raises(RenderCapacityError):
        await ensure_render_capacity(db_session, settings, job, extra_seconds=3600)
    await ensure_render_capacity(db_session, settings, job, extra_seconds=600)


@pytest.mark.asyncio
async def test_paid_orders_use_up_the_budget_and_zero_turns_the_check_off(
    db_session: AsyncSession,
) -> None:
    from datetime import UTC, datetime

    paid = await _job(db_session, max_budget_sec=3600)
    paid.paid_at = datetime.now(UTC)
    await db_session.commit()
    new = await _job(db_session, max_budget_sec=600)

    limited = Settings(render_monthly_budget_usd=1.10, modal_gpu_hourly_usd_l4=0.80)
    with pytest.raises(RenderCapacityError):
        await ensure_render_capacity(db_session, limited, new, extra_seconds=600)
    await ensure_render_capacity(
        db_session, Settings(render_monthly_budget_usd=0), new, extra_seconds=10**9
    )
