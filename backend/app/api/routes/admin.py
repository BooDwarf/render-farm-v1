"""Production operations API protected by exact ADMIN_EMAILS + rf_session auth."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select

from app.api.deps import (
    CurrentAdminDep,
    DBSessionDep,
    EmailProviderDep,
    JobServiceDep,
    PaymentGatewayDep,
    PaymentServiceDep,
    RenderProviderDep,
    SettingsDep,
    StorageDep,
    get_current_admin,
)
from app.core.exceptions import AdminAdjustmentConflictError
from app.db.models import (
    CreditLedgerEntry,
    CreditLedgerEntryType,
    JobStatus,
    Payment,
    PaymentMethod,
    PaymentStatus,
    RenderJob,
    User,
)
from app.schemas.admin import (
    AdminCreditAdjustmentRequest,
    AdminCreditAdjustmentResponse,
    AdminJobItem,
    AdminJobsPageResponse,
    AdminOverviewResponse,
)
from app.schemas.payment import CleanupResponse, ReconcileResponse
from app.services.cleanup_service import CleanupService
from app.services.credit_service import ADMIN_KEY_PREFIX, CreditService
from app.services.reconcile_service import ReconcileResult, ReconcileService

router = APIRouter(
    prefix="/api/v1/admin",
    tags=["admin"],
    dependencies=[Depends(get_current_admin)],
)


STUCK_CANDIDATE_STATUSES = (
    JobStatus.INSPECTING.value,
    JobStatus.PAID.value,
    JobStatus.QUEUED.value,
    JobStatus.RENDERING.value,
    JobStatus.PACKAGING.value,
    JobStatus.PREVIEWING.value,
)

CREDIT_JOB_REVENUE_ENTRY_TYPES = (
    CreditLedgerEntryType.JOB_HOLD.value,
    CreditLedgerEntryType.JOB_REFUND.value,
    CreditLedgerEntryType.JOB_PARTIAL_REFUND.value,
)


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _is_stuck(job: RenderJob, settings, now: datetime) -> bool:
    age = now - _as_utc(job.updated_at)
    if job.status == JobStatus.PAID.value:
        paid_age = now - _as_utc(job.paid_at or job.updated_at)
        return paid_age >= timedelta(seconds=settings.stuck_paid_seconds)
    if job.status == JobStatus.INSPECTING.value:
        return age >= timedelta(seconds=settings.stuck_inspecting_seconds)
    if job.status in {
        JobStatus.QUEUED.value,
        JobStatus.RENDERING.value,
        JobStatus.PACKAGING.value,
    }:
        budget = float(job.max_budget_sec or settings.modal_function_timeout_seconds)
        return age >= timedelta(seconds=budget + settings.stuck_rendering_grace_seconds)
    if job.status == JobStatus.PREVIEWING.value:
        reference = _as_utc(job.preview_requested_at or job.updated_at)
        return now - reference >= timedelta(
            seconds=settings.preview_timeout_seconds + settings.stuck_previewing_grace_seconds
        )
    return False


def _reconcile_response(result: ReconcileResult) -> ReconcileResponse:
    return ReconcileResponse(
        synced_payments=result.synced_payments,
        synced_topups=result.synced_topups,
        retried_paid_dispatches=result.retried_paid_dispatches,
        failed_stuck_jobs=result.failed_stuck_jobs,
        refunded_payments=result.refunded_payments,
        refunded_credit_jobs=result.refunded_credit_jobs,
        cancelled_provider_jobs=result.cancelled_provider_jobs,
        actions=result.actions,
    )


def _build_reconciler(
    *,
    session,
    settings,
    job_service,
    payment_service,
    render_provider,
    payment_gateway,
    email_provider,
) -> ReconcileService:
    return ReconcileService(
        session=session,
        settings=settings,
        job_service=job_service,
        payment_service=payment_service,
        render_provider=render_provider,
        payment_gateway=payment_gateway,
        email_provider=email_provider,
    )


@router.get("/overview", response_model=AdminOverviewResponse)
async def admin_overview(
    session: DBSessionDep,
    settings: SettingsDep,
) -> AdminOverviewResponse:
    now = datetime.now(UTC)
    status_stmt = select(RenderJob.status, func.count(RenderJob.id)).group_by(RenderJob.status)
    status_rows = (await session.execute(status_stmt)).all()
    jobs_by_status = {str(status): int(count) for status, count in status_rows}
    candidate_stmt = select(RenderJob).where(RenderJob.status.in_(STUCK_CANDIDATE_STATUSES))
    jobs = list((await session.execute(candidate_stmt)).scalars().all())

    # Only APPROVED Pix job payments count; REFUNDED money went back to the customer.
    pix_stmt = (
        select(func.coalesce(func.sum(Payment.amount_cents), 0))
        .join(RenderJob, RenderJob.id == Payment.job_id)
        .where(Payment.status == PaymentStatus.APPROVED.value)
        .where(
            or_(
                RenderJob.payment_method.is_(None),
                RenderJob.payment_method != PaymentMethod.CREDITS.value,
            )
        )
    )
    pix_revenue = int((await session.execute(pix_stmt)).scalar_one())

    # Credit job revenue = holds net of job refunds (holds are negative, refunds positive).
    credits_stmt = select(func.coalesce(func.sum(CreditLedgerEntry.amount_centavos), 0)).where(
        CreditLedgerEntry.entry_type.in_(CREDIT_JOB_REVENUE_ENTRY_TYPES)
    )
    credits_revenue = max(0, -int((await session.execute(credits_stmt)).scalar_one()))
    liability_stmt = select(func.coalesce(func.sum(User.credit_balance_centavos), 0))
    liability = int((await session.execute(liability_stmt)).scalar_one())

    failed = jobs_by_status.get(JobStatus.FAILED.value, 0)
    stuck = sum(1 for job in jobs if _is_stuck(job, settings, now))
    return AdminOverviewResponse(
        jobs_by_status=jobs_by_status,
        total_jobs=sum(jobs_by_status.values()),
        pix_revenue_centavos=pix_revenue,
        credits_revenue_centavos=credits_revenue,
        total_revenue_centavos=pix_revenue + credits_revenue,
        failed_jobs_count=failed,
        stuck_jobs_count=stuck,
        total_user_credit_liability_centavos=liability,
    )


@router.get("/jobs", response_model=AdminJobsPageResponse)
async def admin_jobs(
    session: DBSessionDep,
    settings: SettingsDep,
    status: str | None = Query(default=None, max_length=32),
    email: str | None = Query(default=None, max_length=320),
    user_id: UUID | None = Query(default=None),
    provider: str | None = Query(default=None, max_length=64),
    stuck_only: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
) -> AdminJobsPageResponse:
    stmt = select(RenderJob, User.email).outerjoin(User, User.id == RenderJob.user_id)
    if status:
        try:
            normalized_status = JobStatus(status.strip().upper()).value
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Status de job inválido.") from exc
        stmt = stmt.where(RenderJob.status == normalized_status)
    if email and email.strip():
        pattern = f"%{email.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(User.email).like(pattern),
                func.lower(RenderJob.customer_email).like(pattern),
            )
        )
    if user_id is not None:
        stmt = stmt.where(RenderJob.user_id == user_id)
    if provider and provider.strip():
        stmt = stmt.where(func.lower(RenderJob.provider_name) == provider.strip().lower())
    if stuck_only:
        stmt = stmt.where(RenderJob.status.in_(STUCK_CANDIDATE_STATUSES))

    stmt = stmt.order_by(RenderJob.created_at.desc(), RenderJob.id.desc())
    rows = list((await session.execute(stmt)).all())
    now = datetime.now(UTC)
    materialized = [
        (job, account_email or job.customer_email, _is_stuck(job, settings, now))
        for job, account_email in rows
    ]
    if stuck_only:
        materialized = [row for row in materialized if row[2]]

    total = len(materialized)
    offset = (page - 1) * page_size
    page_rows = materialized[offset : offset + page_size]
    items = [
        AdminJobItem(
            id=job.id,
            user_id=job.user_id,
            user_email=user_email,
            original_filename=(
                "arquivo-do-visitante.blend"
                if settings.is_demo and job.sample_scene_id is None
                else job.original_filename
            ),
            status=job.status,
            quoted_price_centavos=job.quoted_price_cents,
            estimated_gpu_seconds=job.estimated_total_gpu_sec,
            provider=job.provider_name,
            payment_method=job.payment_method,
            error_message=job.error_message,
            is_stuck=is_stuck,
            created_at=job.created_at,
            updated_at=job.updated_at,
        )
        for job, user_email, is_stuck in page_rows
    ]
    return AdminJobsPageResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=max(1, math.ceil(total / page_size)),
    )


@router.post("/jobs/{job_id}/reconcile", response_model=ReconcileResponse)
async def reconcile_admin_job(
    job_id: UUID,
    session: DBSessionDep,
    settings: SettingsDep,
    job_service: JobServiceDep,
    payment_service: PaymentServiceDep,
    render_provider: RenderProviderDep,
    payment_gateway: PaymentGatewayDep,
    email_provider: EmailProviderDep,
) -> ReconcileResponse:
    job = await session.get(RenderJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job não encontrado.")
    service = _build_reconciler(
        session=session,
        settings=settings,
        job_service=job_service,
        payment_service=payment_service,
        render_provider=render_provider,
        payment_gateway=payment_gateway,
        email_provider=email_provider,
    )
    return _reconcile_response(await service.reconcile(job_id=job_id))


@router.post("/maintenance/reconcile", response_model=ReconcileResponse)
async def reconcile_admin_all(
    session: DBSessionDep,
    settings: SettingsDep,
    job_service: JobServiceDep,
    payment_service: PaymentServiceDep,
    render_provider: RenderProviderDep,
    payment_gateway: PaymentGatewayDep,
    email_provider: EmailProviderDep,
) -> ReconcileResponse:
    service = _build_reconciler(
        session=session,
        settings=settings,
        job_service=job_service,
        payment_service=payment_service,
        render_provider=render_provider,
        payment_gateway=payment_gateway,
        email_provider=email_provider,
    )
    return _reconcile_response(await service.reconcile())


@router.post("/maintenance/cleanup", response_model=CleanupResponse)
async def cleanup_admin(
    session: DBSessionDep,
    storage: StorageDep,
) -> CleanupResponse:
    result = await CleanupService(session=session, storage=storage).cleanup_expired_jobs()
    return CleanupResponse(
        expired_jobs_count=result.expired_jobs_count,
        deleted_objects_count=result.deleted_objects_count,
        expired_job_ids=result.expired_job_ids,
    )


@router.post(
    "/users/{user_id}/adjust-credits",
    response_model=AdminCreditAdjustmentResponse,
)
async def adjust_admin_credits(
    user_id: UUID,
    payload: AdminCreditAdjustmentRequest,
    current_admin: CurrentAdminDep,
    session: DBSessionDep,
    settings: SettingsDep,
) -> AdminCreditAdjustmentResponse:
    target = await session.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Conta de usuário não encontrada.")
    service = CreditService(session=session, settings=settings)
    try:
        result = await service.adjust_credits_admin(
            user_id=user_id,
            amount_centavos=payload.amount_centavos,
            idempotency_key=payload.idempotency_key,
            reason=payload.reason,
            admin_email=current_admin.email,
        )
    except AdminAdjustmentConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    entry = result.entry
    return AdminCreditAdjustmentResponse(
        ledger_entry_id=entry.id,
        user_id=entry.user_id,
        amount_centavos=int(entry.amount_centavos),
        balance_after_centavos=int(entry.balance_after_centavos),
        description=entry.description,
        idempotency_key=entry.idempotency_key.removeprefix(ADMIN_KEY_PREFIX),
        created=result.created,
        created_at=entry.created_at,
    )
