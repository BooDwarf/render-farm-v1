"""Authenticated account endpoints (permanent job history across 24h storage expiry)."""

from __future__ import annotations

import math
from datetime import UTC, datetime

from fastapi import APIRouter, Query

from app.api.deps import CurrentUserDep, DBSessionDep, StorageDep
from app.db.models import (
    CreditLedgerEntryType,
    FrameStatus,
    JobStatus,
    PaymentStatus,
    RenderJob,
)
from app.db.repositories import CreditLedgerRepository, JobRepository
from app.schemas.auth import AccountJobItem, AccountJobsPageResponse

router = APIRouter(prefix="/api/v1/account", tags=["account"])


def _is_output_available(job: RenderJob, now: datetime) -> bool:
    if job.status not in {JobStatus.DONE.value, JobStatus.PAUSED_BUDGET_CAP.value}:
        return False
    if not job.r2_output_key:
        return False
    if job.expires_at is None:
        return True
    exp = (
        job.expires_at
        if job.expires_at.tzinfo is not None
        else job.expires_at.replace(tzinfo=UTC)
    )
    return exp > now


@router.get("/jobs", response_model=AccountJobsPageResponse)
async def list_account_jobs(
    current_user: CurrentUserDep,
    session: DBSessionDep,
    storage: StorageDep,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
) -> AccountJobsPageResponse:
    """List paginated history of jobs owned by the authenticated user."""
    repo = JobRepository(session)
    ledger_repo = CreditLedgerRepository(session)
    offset = (page - 1) * page_size
    jobs, total = await repo.list_jobs_by_user(
        current_user.id,
        limit=page_size,
        offset=offset,
    )
    credit_refunds = await ledger_repo.map_job_refunds([job.id for job in jobs])

    now = datetime.now(UTC)
    items: list[AccountJobItem] = []
    for job in jobs:
        inspection = job.inspection_json or {}
        total_frames = len(job.frames) or int(inspection.get("total_frames") or 0)
        rendered_frames = sum(
            1 for frame in job.frames if frame.status == FrameStatus.RENDERED.value
        )
        paid_payment = next(
            (
                p
                for p in reversed(job.payments)
                if p.status in {PaymentStatus.APPROVED.value, PaymentStatus.REFUNDED.value}
            ),
            None,
        )
        paid_amount_cents = (
            paid_payment.amount_cents
            if paid_payment is not None
            else (
                job.quoted_price_cents
                if job.payment_method is not None
                else None
            )
        )

        refunded_amount_cents: int | None = None
        refund_type: str | None = None
        credit_refund_entry = credit_refunds.get(job.id)
        if credit_refund_entry is not None:
            refunded_amount_cents = int(credit_refund_entry.amount_centavos)
            refund_type = (
                "partial"
                if credit_refund_entry.entry_type
                == CreditLedgerEntryType.JOB_PARTIAL_REFUND.value
                else "full"
            )
        elif paid_payment is not None and paid_payment.status == PaymentStatus.REFUNDED.value:
            refunded_amount_cents = int(paid_payment.amount_cents)
            refund_type = "full"

        files_available = _is_output_available(job, now)
        output_download_url: str | None = None
        if files_available and job.r2_output_key:
            dl = await storage.generate_presigned_download_url(
                job.r2_output_key,
                download_filename=f"render_{job.id}.zip",
            )
            output_download_url = dl.url

        items.append(
            AccountJobItem(
                id=job.id,
                original_filename=job.original_filename,
                status=job.status,
                total_frames=total_frames,
                rendered_frames=rendered_frames,
                quoted_price_cents=job.quoted_price_cents,
                paid_amount_cents=paid_amount_cents,
                payment_method=job.payment_method,
                refunded_amount_cents=refunded_amount_cents,
                refund_type=refund_type,
                files_available=files_available,
                had_delivered_output=bool(job.r2_output_key),
                output_download_url=output_download_url,
                expires_at=job.expires_at,
                created_at=job.created_at,
            )
        )

    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    return AccountJobsPageResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )
