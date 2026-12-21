import hmac
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException

from app.api.deps import (
    DBSessionDep,
    EmailProviderDep,
    JobServiceDep,
    PaymentGatewayDep,
    PaymentServiceDep,
    RenderProviderDep,
    SettingsDep,
    StorageDep,
)
from app.core.security import verify_worker_callback_token
from app.schemas.payment import CleanupResponse, ReconcileResponse
from app.schemas.worker import (
    WorkerCompleteCallbackRequest,
    WorkerFrameCallbackRequest,
    WorkerStageCallbackRequest,
)
from app.services.cleanup_service import CleanupService
from app.services.reconcile_service import ReconcileService

router = APIRouter(tags=["internal-worker"])


def _verify_callback_auth(
    *,
    job_id: UUID,
    authorization: str | None,
    secret_key: str,
) -> None:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing worker callback token.")
    token = authorization[7:].strip()
    if not verify_worker_callback_token(token, job_id, secret_key):
        raise HTTPException(status_code=403, detail="Invalid or expired worker callback token.")


def _verify_internal_admin_auth(
    *,
    expected_token: str,
    x_internal_token: str | None,
    authorization: str | None,
) -> None:
    provided: str | None = x_internal_token
    if not provided and authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    if not provided or not hmac.compare_digest(provided, expected_token):
        raise HTTPException(status_code=403, detail="Token interno inválido ou ausente.")


@router.post("/api/v1/internal/jobs/{job_id}/frames/{frame_number}")
async def report_frame_progress(
    job_id: UUID,
    frame_number: int,
    payload: WorkerFrameCallbackRequest,
    service: JobServiceDep,
    settings: SettingsDep,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> dict[str, object]:
    _verify_callback_auth(
        job_id=job_id,
        authorization=authorization,
        secret_key=settings.secret_key,
    )
    frame = await service.handle_worker_frame_callback(job_id, frame_number, payload)
    return {
        "job_id": str(job_id),
        "frame_number": frame.frame_number,
        "status": frame.status,
    }


@router.post("/api/v1/internal/jobs/{job_id}/stage")
async def report_job_stage(
    job_id: UUID,
    payload: WorkerStageCallbackRequest,
    service: JobServiceDep,
    settings: SettingsDep,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> dict[str, str]:
    _verify_callback_auth(
        job_id=job_id,
        authorization=authorization,
        secret_key=settings.secret_key,
    )
    job = await service.handle_worker_stage_callback(job_id, payload.stage)
    return {"job_id": str(job.id), "status": job.status}


@router.post("/api/v1/internal/jobs/{job_id}/complete")
async def report_job_complete(
    job_id: UUID,
    payload: WorkerCompleteCallbackRequest,
    service: JobServiceDep,
    settings: SettingsDep,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> dict[str, object]:
    _verify_callback_auth(
        job_id=job_id,
        authorization=authorization,
        secret_key=settings.secret_key,
    )
    job = await service.handle_worker_complete_callback(job_id, payload)
    return {
        "job_id": str(job.id),
        "status": job.status,
        "quoted_price_cents": job.quoted_price_cents,
        "max_budget_sec": job.max_budget_sec,
    }


@router.post("/api/v1/internal/cleanup", response_model=CleanupResponse)
@router.post("/internal/cleanup", response_model=CleanupResponse, include_in_schema=False)
async def trigger_expired_cleanup(
    session: DBSessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    x_internal_token: Annotated[str | None, Header(alias="X-Internal-Token")] = None,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> CleanupResponse:
    _verify_internal_admin_auth(
        expected_token=settings.internal_cleanup_token,
        x_internal_token=x_internal_token,
        authorization=authorization,
    )
    service = CleanupService(session=session, storage=storage)
    result = await service.cleanup_expired_jobs()
    return CleanupResponse(
        expired_jobs_count=result.expired_jobs_count,
        deleted_objects_count=result.deleted_objects_count,
        expired_job_ids=result.expired_job_ids,
    )


@router.post("/api/v1/internal/reconcile", response_model=ReconcileResponse)
@router.post("/internal/reconcile", response_model=ReconcileResponse, include_in_schema=False)
async def trigger_reconciliation(
    session: DBSessionDep,
    settings: SettingsDep,
    job_service: JobServiceDep,
    payment_service: PaymentServiceDep,
    render_provider: RenderProviderDep,
    payment_gateway: PaymentGatewayDep,
    email_provider: EmailProviderDep,
    x_internal_token: Annotated[str | None, Header(alias="X-Internal-Token")] = None,
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> ReconcileResponse:
    _verify_internal_admin_auth(
        expected_token=settings.internal_cleanup_token,
        x_internal_token=x_internal_token,
        authorization=authorization,
    )
    service = ReconcileService(
        session=session,
        settings=settings,
        job_service=job_service,
        payment_service=payment_service,
        render_provider=render_provider,
        payment_gateway=payment_gateway,
        email_provider=email_provider,
    )
    res = await service.reconcile()
    return ReconcileResponse(
        synced_payments=res.synced_payments,
        synced_topups=res.synced_topups,
        retried_paid_dispatches=res.retried_paid_dispatches,
        failed_stuck_jobs=res.failed_stuck_jobs,
        refunded_payments=res.refunded_payments,
        refunded_credit_jobs=res.refunded_credit_jobs,
        cancelled_provider_jobs=res.cancelled_provider_jobs,
        actions=res.actions,
    )
