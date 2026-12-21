import hmac
import logging
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request

from app.api.deps import (
    AddonApiKeyDep,
    CurrentUserDep,
    DBSessionDep,
    EmailProviderDep,
    JobAccessTokenDep,
    JobServiceDep,
    OptionalCurrentUserDep,
    PaymentGatewayDep,
    PaymentServiceDep,
    SettingsDep,
    StorageDep,
)
from app.core.config import Settings
from app.db.models import JobStatus, RenderJob
from app.schemas.credits import PayWithCreditsResponse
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
from app.services.credit_service import CreditService
from app.services.payment_service import should_auto_poll_payment
from app.services.rate_limit_service import verify_turnstile_token

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/jobs", tags=["jobs"])

BROWSER_IMAGE_SUFFIXES = (".png", ".jpg", ".webp")
MAX_PLAYER_FRAMES = 240


def extract_client_ip(request: Request, settings: Settings) -> str | None:
    """Extract client IP safely; only trust X-Forwarded-For when behind a configured proxy."""
    peer_ip = request.client.host if request.client else None
    if settings.client_ip_header:
        return (request.headers.get(settings.client_ip_header) or "").strip() or peer_ip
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


def _pick_playable_frames(job: RenderJob) -> set[UUID]:
    """Finished frames the browser player can show: at most 240, evenly spread over the job."""
    if job.status not in {JobStatus.DONE.value, JobStatus.PAUSED_BUDGET_CAP.value}:
        return set()
    ready = [
        frame.id
        for frame in job.frames
        if frame.r2_clean_key and frame.r2_clean_key.lower().endswith(BROWSER_IMAGE_SUFFIXES)
    ]
    step = -(-len(ready) // MAX_PLAYER_FRAMES) or 1
    return set(ready[::step])


def is_trusted_addon_key(provided: str | None, settings: Settings) -> bool:
    """Constant-time match of an X-RenderFarm-Addon-Key against configured add-on keys."""
    if not provided:
        return False
    matched = False
    for expected in settings.addon_api_keys_set:
        # Compare against every key so timing does not reveal which entry matched
        if hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
            matched = True
    return matched


@router.post("", response_model=CreateJobResponse, status_code=201)
async def create_job(
    payload: CreateJobRequest,
    request: Request,
    service: JobServiceDep,
    settings: SettingsDep,
    current_user: OptionalCurrentUserDep,
    addon_api_key: AddonApiKeyDep,
) -> CreateJobResponse:
    if not settings.uploads_enabled:
        raise HTTPException(
            status_code=403,
            detail="Esta demonstração usa cenas de exemplo. Escolha uma delas para testar.",
        )
    client_ip = extract_client_ip(request, settings)
    if is_trusted_addon_key(addon_api_key, settings):
        logger.info("Job creation authenticated via Blender add-on key (Turnstile skipped)")
    else:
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
        user_id=current_user.id if current_user is not None else None,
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
    current_user: OptionalCurrentUserDep,
) -> ConfirmUploadResponse:
    job, compression = await service.confirm_upload(
        job_id,
        access_token,
        current_user_id=current_user.id if current_user is not None else None,
    )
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
    current_user: OptionalCurrentUserDep,
) -> InspectJobResponse:
    job, evaluation = await service.inspect_job(
        job_id,
        access_token,
        current_user_id=current_user.id if current_user is not None else None,
    )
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
    current_user: OptionalCurrentUserDep,
) -> StartPreviewResponse:
    job = await service.start_preview(
        job_id,
        access_token,
        client_ip=extract_client_ip(request, settings),
        current_user_id=current_user.id if current_user is not None else None,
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
    current_user: OptionalCurrentUserDep,
) -> PixPaymentResponse:
    payment = await payment_service.create_pix_payment(
        job_id,
        access_token,
        current_user_id=current_user.id if current_user is not None else None,
    )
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


@router.post("/{job_id}/pay-with-credits", response_model=PayWithCreditsResponse)
async def pay_job_with_credits(
    job_id: UUID,
    current_user: CurrentUserDep,
    access_token: JobAccessTokenDep,
    session: DBSessionDep,
    settings: SettingsDep,
    gateway: PaymentGatewayDep,
    job_service: JobServiceDep,
    email_provider: EmailProviderDep,
) -> PayWithCreditsResponse:
    credit_service = CreditService(
        session=session,
        settings=settings,
        gateway=gateway,
        job_service=job_service,
        email_provider=email_provider,
    )
    res = await credit_service.hold_job_credits(
        job_id=job_id,
        user=current_user,
        access_token=access_token,
    )
    return PayWithCreditsResponse(
        job_id=res.job.id,
        job_status=res.job.status,
        payment_method=res.job.payment_method or "credits",
        debited_centavos=res.debited_centavos,
        balance_after_centavos=res.balance_after_centavos,
        dispatched=res.dispatched,
    )


@router.post("/{job_id}/payments/sync", response_model=PaymentSyncResponse)
async def sync_pix_payment(
    job_id: UUID,
    access_token: JobAccessTokenDep,
    payment_service: PaymentServiceDep,
    current_user: OptionalCurrentUserDep,
) -> PaymentSyncResponse:
    result = await payment_service.sync_job_payment(
        job_id,
        access_token,
        current_user_id=current_user.id if current_user is not None else None,
    )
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
    current_user: OptionalCurrentUserDep,
) -> PaymentSyncResponse:
    """Dev-only endpoint (PAYMENT_GATEWAY=mock, non-prod) to simulate Pix approval."""
    result = await payment_service.mock_approve_payment_dev_only(
        job_id,
        access_token,
        current_user_id=current_user.id if current_user is not None else None,
    )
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
    current_user: OptionalCurrentUserDep,
) -> JobDetailResponse:
    user_id = current_user.id if current_user is not None else None
    job = await service.get_authorized_job(
        job_id,
        access_token,
        current_user_id=user_id,
        with_relations=True,
    )

    # Active polling fallback if AWAITING_PAYMENT for >15s without webhook arrival
    latest_payment = job.payments[-1] if job.payments else None
    if should_auto_poll_payment(job, latest_payment):
        try:
            await payment_service.sync_job_payment(
                job.id,
                access_token,
                current_user_id=user_id,
            )
            job = await service.get_authorized_job(
                job_id,
                access_token,
                current_user_id=user_id,
                with_relations=True,
            )
            latest_payment = job.payments[-1] if job.payments else None
        except Exception:
            logger.warning("Active payment polling failed transiently for job %s", job.id)

    is_expired = job.status == JobStatus.EXPIRED.value
    playable = _pick_playable_frames(job)
    frame_items: list[JobFrameResponse] = []
    for frame in job.frames:
        watermarked_url: str | None = None
        if frame.r2_watermarked_key and not is_expired:
            signed = await storage.generate_presigned_download_url(frame.r2_watermarked_key)
            watermarked_url = signed.url
        image_url: str | None = None
        if frame.id in playable and frame.r2_clean_key:
            image_url = (await storage.generate_presigned_download_url(frame.r2_clean_key)).url
        frame_items.append(
            JobFrameResponse(
                frame_number=frame.frame_number,
                status=frame.status,
                is_sample=frame.is_sample,
                pure_render_sec=frame.pure_render_sec,
                watermarked_url=watermarked_url,
                image_url=image_url,
            )
        )

    output_download_url: str | None = None
    if job.r2_output_key and not is_expired:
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
        payment_method=job.payment_method,
        output_download_url=output_download_url,
        error_message=job.error_message,
        expires_at=job.expires_at,
        created_at=job.created_at,
        updated_at=job.updated_at,
        is_sample=job.sample_scene_id is not None,
        frames=frame_items,
        latest_payment=latest_payment_dto,
    )
