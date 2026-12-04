from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException

from app.api.deps import JobServiceDep, SettingsDep
from app.core.security import verify_worker_callback_token
from app.schemas.worker import (
    WorkerCompleteCallbackRequest,
    WorkerFrameCallbackRequest,
    WorkerStageCallbackRequest,
)

router = APIRouter(prefix="/api/v1/internal/jobs", tags=["internal-worker"])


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


@router.post("/{job_id}/frames/{frame_number}")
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


@router.post("/{job_id}/stage")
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


@router.post("/{job_id}/complete")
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
