from uuid import UUID

from fastapi import APIRouter, Request

from app.api.deps import JobAccessTokenDep, JobServiceDep, StorageDep
from app.schemas.job import (
    ConfirmUploadResponse,
    CreateJobRequest,
    CreateJobResponse,
    InspectJobResponse,
    JobDetailResponse,
    JobFrameResponse,
    PresignedUploadSchema,
    StartPreviewResponse,
)

router = APIRouter(prefix="/jobs", tags=["jobs"])


def _extract_client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client:
        return request.client.host
    return None


@router.post("", response_model=CreateJobResponse, status_code=201)
async def create_job(
    payload: CreateJobRequest,
    request: Request,
    service: JobServiceDep,
) -> CreateJobResponse:
    job, raw_token, presigned = await service.create_job(
        customer_email=payload.customer_email,
        original_filename=payload.original_filename,
        file_size_bytes=payload.file_size_bytes,
        client_ip=_extract_client_ip(request),
    )
    assert job.expires_at is not None
    return CreateJobResponse(
        job_id=job.id,
        access_token=raw_token,
        status=job.status,
        original_filename=job.original_filename,
        file_size_bytes=job.file_size_bytes,
        upload=PresignedUploadSchema(
            url=presigned.url,
            method=presigned.method,
            expires_in_seconds=presigned.expires_in_seconds,
            headers=presigned.headers,
        ),
        expires_at=job.expires_at,
    )


@router.post("/{job_id}/confirm-upload", response_model=ConfirmUploadResponse)
async def confirm_upload(
    job_id: UUID,
    access_token: JobAccessTokenDep,
    service: JobServiceDep,
) -> ConfirmUploadResponse:
    job, compression = await service.confirm_upload(job_id, access_token)
    return ConfirmUploadResponse(
        job_id=job.id,
        status=job.status,
        compression=compression,
        file_size_bytes=job.file_size_bytes,
    )


@router.post("/{job_id}/inspect", response_model=InspectJobResponse)
async def inspect_job(
    job_id: UUID,
    access_token: JobAccessTokenDep,
    service: JobServiceDep,
) -> InspectJobResponse:
    job, evaluation = await service.inspect_job(job_id, access_token)
    return InspectJobResponse(
        job_id=job.id,
        status=job.status,
        accepted=evaluation.accepted,
        inspection=evaluation.normalized_report,
        error_message=job.error_message,
    )


@router.post("/{job_id}/preview", response_model=StartPreviewResponse, status_code=202)
async def start_preview(
    job_id: UUID,
    request: Request,
    access_token: JobAccessTokenDep,
    service: JobServiceDep,
) -> StartPreviewResponse:
    job = await service.start_preview(
        job_id,
        access_token,
        client_ip=_extract_client_ip(request),
    )
    return StartPreviewResponse(
        job_id=job.id,
        status=job.status,
        sample_frames=list(job.sample_frames_json or []),
        provider_name=job.provider_name or "local",
        provider_job_id=job.provider_job_id or "",
    )


@router.get("/{job_id}", response_model=JobDetailResponse)
async def get_job(
    job_id: UUID,
    access_token: JobAccessTokenDep,
    service: JobServiceDep,
    storage: StorageDep,
) -> JobDetailResponse:
    job = await service.get_authorized_job(job_id, access_token, with_relations=True)

    frame_items: list[JobFrameResponse] = []
    for frame in job.frames:
        watermarked_url: str | None = None
        if frame.r2_watermarked_key:
            signed = await storage.generate_presigned_download_url(frame.r2_watermarked_key)
            watermarked_url = signed.url
        frame_items.append(
            JobFrameResponse(
                frame_number=frame.frame_number,
                status=frame.status,
                is_sample=frame.is_sample,
                pure_render_sec=frame.pure_render_sec,
                watermarked_url=watermarked_url,
            )
        )

    output_download_url: str | None = None
    if job.r2_output_key:
        dl = await storage.generate_presigned_download_url(
            job.r2_output_key,
            download_filename=f"render_{job.id}.zip",
        )
        output_download_url = dl.url

    return JobDetailResponse(
        id=job.id,
        status=job.status,
        customer_email=job.customer_email,
        original_filename=job.original_filename,
        file_size_bytes=job.file_size_bytes,
        inspection=job.inspection_json,
        frame_start=job.frame_start,
        frame_end=job.frame_end,
        sample_frames=job.sample_frames_json,
        pure_render_sec_per_frame=job.pure_render_sec_per_frame,
        estimated_total_gpu_sec=job.estimated_total_gpu_sec,
        quoted_price_cents=job.quoted_price_cents,
        max_budget_sec=job.max_budget_sec,
        provider_name=job.provider_name,
        output_download_url=output_download_url,
        error_message=job.error_message,
        expires_at=job.expires_at,
        created_at=job.created_at,
        updated_at=job.updated_at,
        frames=frame_items,
    )
