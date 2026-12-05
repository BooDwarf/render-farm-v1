import logging
from uuid import UUID

from fastapi import APIRouter, Request

from app.api.deps import (
    JobAccessTokenDep,
    JobServiceDep,
    PaymentServiceDep,
    SettingsDep,
    StorageDep,
)
from app.core.config import Settings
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
from app.schemas.payment import PaymentSyncResponse, PixPaymentResponse
from app.services.payment_service import should_auto_poll_payment
from app.services.rate_limit_service import verify_turnstile_token

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/jobs", tags=["jobs"])


def extract_client_ip(request: Request, settings: Settings) -> str | None:
    """Extract client IP safely; only trust X-Forwarded-For when behind a configured proxy."""
    peer_ip = request.client.host if request.client else None
    if not settings.trust_proxy_headers:
        return peer_ip

    trusted_proxies = settings.trusted_proxy_ips_set
    if trusted_proxies and (not peer_ip or peer_ip not in trusted_proxies):
        return peer_ip

    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
        if hops:
            # Walk backwards to pick the rightmost hop not belonging to our own trusted proxies
            for hop in reversed(hops):
                if hop not in trusted_proxies:
                    return hop
            return hops[0]
    return peer_ip


@router.post("", response_model=CreateJobResponse, status_code=201)
async def create_job(
    payload: CreateJobRequest,
    request: Request,
    service: JobServiceDep,
    settings: SettingsDep,
) -> CreateJobResponse:
    client_ip = extract_client_ip(request, settings)
    await verify_turnstile_token(
        token=payload.cf_turnstile_token,
        remote_ip=client_ip,
        settings=settings,
    )
    job, raw_token, presigned = await service.create_job(
        customer_email=payload.customer_email,
        original_filename=payload.original_filename,
        file_size_bytes=payload.file_size_bytes,
        client_ip=client_ip,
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
    settings: SettingsDep,
) -> StartPreviewResponse:
    job = await service.start_preview(
        job_id,
        access_token,
        client_ip=extract_client_ip(request, settings),
    )
    return StartPreviewResponse(
        job_id=job.id,
        status=job.status,
        sample_frames=list(job.sample_frames_json or []),
        provider_name=job.provider_name or "local",
        provider_job_id=job.provider_job_id or "",
    )


@router.post("/{job_id}/payments/pix", response_model=PixPaymentResponse, status_code=201)
async def create_pix_payment(
    job_id: UUID,
    access_token: JobAccessTokenDep,
    payment_service: PaymentServiceDep,
) -> PixPaymentResponse:
    payment = await payment_service.create_pix_payment(job_id, access_token)
    return PixPaymentResponse(
        payment_id=payment.id,
        job_id=payment.job_id,
        gateway=payment.gateway,
        external_payment_id=payment.external_payment_id,
        amount_cents=payment.amount_cents,
        status=payment.status,
        pix_qr_code=payment.pix_qr_code,
        pix_copy_paste=payment.pix_copy_paste,
        paid_at=payment.paid_at,
        created_at=payment.created_at,
    )


@router.post("/{job_id}/payments/sync", response_model=PaymentSyncResponse)
async def sync_pix_payment(
    job_id: UUID,
    access_token: JobAccessTokenDep,
    payment_service: PaymentServiceDep,
) -> PaymentSyncResponse:
    result = await payment_service.sync_job_payment(job_id, access_token)
    return PaymentSyncResponse(
        job_id=result.job.id,
        job_status=result.job.status,
        payment_id=result.payment.id,
        payment_status=result.payment.status,
        dispatched=result.dispatched,
    )


@router.post("/{job_id}/payments/mock-approve", response_model=PaymentSyncResponse)
async def mock_approve_pix_payment(
    job_id: UUID,
    access_token: JobAccessTokenDep,
    payment_service: PaymentServiceDep,
) -> PaymentSyncResponse:
    """Dev-only endpoint (PAYMENT_GATEWAY=mock, non-prod) to simulate Pix approval."""
    result = await payment_service.mock_approve_payment_dev_only(job_id, access_token)
    return PaymentSyncResponse(
        job_id=result.job.id,
        job_status=result.job.status,
        payment_id=result.payment.id,
        payment_status=result.payment.status,
        dispatched=result.dispatched,
    )


@router.get("/{job_id}", response_model=JobDetailResponse)
async def get_job(
    job_id: UUID,
    access_token: JobAccessTokenDep,
    service: JobServiceDep,
    payment_service: PaymentServiceDep,
    storage: StorageDep,
) -> JobDetailResponse:
    job = await service.get_authorized_job(job_id, access_token, with_relations=True)

    # Active polling fallback if AWAITING_PAYMENT for >15s without webhook arrival
    latest_payment = job.payments[-1] if job.payments else None
    if should_auto_poll_payment(job, latest_payment):
        try:
            await payment_service.sync_job_payment(job.id, access_token)
            job = await service.get_authorized_job(job_id, access_token, with_relations=True)
            latest_payment = job.payments[-1] if job.payments else None
        except Exception:
            logger.warning("Active payment polling failed transiently for job %s", job.id)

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

    latest_payment_dto = (
        PixPaymentResponse(
            payment_id=latest_payment.id,
            job_id=latest_payment.job_id,
            gateway=latest_payment.gateway,
            external_payment_id=latest_payment.external_payment_id,
            amount_cents=latest_payment.amount_cents,
            status=latest_payment.status,
            pix_qr_code=latest_payment.pix_qr_code,
            pix_copy_paste=latest_payment.pix_copy_paste,
            paid_at=latest_payment.paid_at,
            created_at=latest_payment.created_at,
        )
        if latest_payment is not None
        else None
    )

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
        latest_payment=latest_payment_dto,
    )
