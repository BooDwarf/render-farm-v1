"""Stop selling renders before the month's GPU budget runs out.

The GPU provider stops all work when its spending limit is reached, and it offers no cheap way
to ask how much is left. So the API keeps its own conservative estimate: every order that was
paid (or has a Pix waiting) counts as its whole time cap, and every preview as a fixed amount.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import RenderCapacityError
from app.db.models import Payment, PaymentStatus, RenderJob

# A cold start plus the sample frames of an average scene.
PREVIEW_SECONDS_ESTIMATE = 120
# CPU and memory are billed on top of the GPU itself.
HOST_OVERHEAD = 1.3


async def estimated_month_spend_usd(
    session: AsyncSession, settings: Settings, *, exclude_job_id: object | None = None
) -> float:
    month_start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    previews = await session.scalar(
        select(func.count(RenderJob.id)).where(RenderJob.preview_requested_at >= month_start)
    )

    charged = select(Payment.job_id).where(
        Payment.created_at >= month_start,
        Payment.status.in_([PaymentStatus.PENDING.value, PaymentStatus.APPROVED.value]),
    )
    reserved = select(func.coalesce(func.sum(RenderJob.max_budget_sec), 0)).where(
        or_(RenderJob.paid_at >= month_start, RenderJob.id.in_(charged))
    )
    if exclude_job_id is not None:
        reserved = reserved.where(RenderJob.id != exclude_job_id)

    seconds = float(await session.scalar(reserved) or 0)
    seconds += float(previews or 0) * PREVIEW_SECONDS_ESTIMATE
    hourly = settings.modal_hourly_usd_for_gpu()
    return seconds * HOST_OVERHEAD * hourly / 3600


async def ensure_render_capacity(
    session: AsyncSession, settings: Settings, job: RenderJob, *, extra_seconds: float
) -> None:
    """Raise if rendering `extra_seconds` more for this order could exceed the budget."""
    budget = settings.render_monthly_budget_usd
    if budget <= 0:
        return
    spent = await estimated_month_spend_usd(session, settings, exclude_job_id=job.id)
    extra = extra_seconds * HOST_OVERHEAD * settings.modal_hourly_usd_for_gpu() / 3600
    if spent + extra > budget:
        raise RenderCapacityError(
            "A capacidade de renderização deste mês acabou, então não estamos aceitando "
            "pagamentos agora. Nada foi cobrado. Tente novamente no começo do próximo mês."
        )
