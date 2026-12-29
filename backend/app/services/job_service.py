import logging
import math
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import (
    DomainError,
    FileValidationError,
    InvalidStateTransitionError,
    JobNotFoundError,
    UnauthorizedJobAccessError,
)
from app.core.security import (
    create_worker_callback_token,
    generate_access_token,
    hash_client_ip,
    hash_token,
    verify_token_hash,
)
from app.db.models import (
    FrameStatus,
    JobFrame,
    JobStatus,
    PaymentMethod,
    PaymentStatus,
    RenderJob,
)
from app.db.repositories import FrameRepository, JobRepository
from app.providers.email.base import EmailProvider
from app.providers.inspect.base import InspectionProvider
from app.providers.inspect.local import LocalInspectionProvider
from app.providers.render.base import RenderProvider, WorkerFrameSpec, WorkerRenderPayload
from app.providers.render.local import LocalRenderProvider
from app.providers.storage.base import PresignedUrl, StorageProvider
from app.schemas.worker import (
    WorkerCompleteCallbackRequest,
    WorkerFrameCallbackRequest,
)
from app.services.blend_validator import (
    BlendCompression,
    sanitize_and_validate_filename,
    validate_blend_magic_bytes,
    validate_file_size,
)
from app.services.email_notification_service import EmailNotificationService
from app.services.inspection_service import (
    InspectionEvaluation,
    InspectionExecutionError,
    evaluate_inspection_report,
    run_blender_inspection,
)
from app.services.pricing_service import (
    STILL_PREVIEW_SCALE_FACTOR,
    calculate_price_quote,
    list_all_frame_numbers,
    select_sample_frames,
)
from app.services.rate_limit_service import PreviewRateLimitService
from app.services.render_budget import PREVIEW_SECONDS_ESTIMATE, ensure_render_capacity
from app.services.state_machine import transition_job, validate_transition

logger = logging.getLogger(__name__)

InspectRunner = Callable[..., Awaitable[dict[str, Any]]]

_FORMAT_EXTENSIONS: dict[str, str] = {
    "PNG": ".png",
    "JPEG": ".jpg",
    "OPEN_EXR": ".exr",
    "OPEN_EXR_MULTILAYER": ".exr",
    "TIFF": ".tif",
    "BMP": ".bmp",
    "TARGA": ".tga",
    "TARGA_RAW": ".tga",
    "WEBP": ".webp",
}

FULL_RENDER_STATUSES = frozenset(
    {JobStatus.QUEUED.value, JobStatus.RENDERING.value, JobStatus.PACKAGING.value}
)
WORKER_ACTIVE_STATUSES = FULL_RENDER_STATUSES | {JobStatus.PREVIEWING.value}

# Blender prints times with 10 ms resolution, so a trivial scene can report 0.00 s.
_MIN_PURE_RENDER_SEC = 0.01

_PROVIDER_PACKAGING_BUFFER_SEC = 120.0
_PRESIGNED_URL_SAFETY_BUFFER_SEC = 900


def _ext_for_format(fmt: str) -> str:
    return _FORMAT_EXTENSIONS.get(fmt.upper(), ".png")


def validate_job_scoped_storage_key(job_id: uuid.UUID, key: str | None) -> str | None:
    """Ensure worker-supplied storage keys stay strictly inside jobs/{job_id}/."""
    if key is None:
        return None
    cleaned = key.strip()
    if not cleaned:
        return None
    if "\\" in cleaned or "\x00" in cleaned or ".." in cleaned.split("/"):
        raise DomainError("Chave de armazenamento inválida reportada pelo worker.")
    expected_prefix = f"jobs/{job_id}/"
    if not cleaned.startswith(expected_prefix):
        raise DomainError(
            "Chave de armazenamento fora do escopo do job rejeitada por segurança."
        )
    return cleaned


class JobService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        storage: StorageProvider,
        settings: Settings,
        render_provider: RenderProvider | None = None,
        inspect_runner: InspectRunner | None = None,
        inspection_provider: InspectionProvider | None = None,
        email_provider: EmailProvider | None = None,
    ) -> None:
        self.session = session
        self.storage = storage
        self.settings = settings
        self.render_provider = render_provider or LocalRenderProvider(settings)
        if inspection_provider is not None:
            self.inspection_provider = inspection_provider
        elif inspect_runner is not None:
            self.inspection_provider = LocalInspectionProvider(
                settings, inspect_runner=inspect_runner
            )
        else:
            self.inspection_provider = LocalInspectionProvider(
                settings, inspect_runner=run_blender_inspection
            )
        self.jobs = JobRepository(session)
        self.frames = FrameRepository(session)
        self.rate_limiter = PreviewRateLimitService(session, settings)
        self.email_provider = email_provider
        self.notifications = EmailNotificationService(
            session=session,
            settings=settings,
            email_provider=email_provider,
        )

    def _renewed_expiration(self) -> datetime:
        return datetime.now(UTC) + timedelta(hours=self.settings.job_expiration_hours)

    async def _fail_job(self, job: RenderJob, message: str) -> None:
        transition_job(job, JobStatus.FAILED, error_message=message)
        await self.session.commit()

    async def create_job(
        self,
        *,
        customer_email: str,
        original_filename: str,
        file_size_bytes: int,
        client_ip: str | None = None,
        user_id: uuid.UUID | None = None,
        sample_scene_id: str | None = None,
    ) -> tuple[RenderJob, str, PresignedUrl]:
        safe_filename = sanitize_and_validate_filename(original_filename)
        validate_file_size(
            file_size_bytes,
            max_size_bytes=self.settings.max_upload_size_bytes,
        )

        ip_hash = (
            hash_client_ip(client_ip, self.settings.secret_key)
            if client_ip
            else None
        )
        await self.rate_limiter.check_create_job_allowed(client_ip_hash=ip_hash)

        job_id = uuid.uuid4()
        raw_access_token = generate_access_token()
        r2_input_key = f"jobs/{job_id}/input.blend"
        expires_at = self._renewed_expiration()

        job = RenderJob(
            id=job_id,
            user_id=user_id,
            customer_email=customer_email.strip().lower(),
            client_ip_hash=ip_hash,
            access_token_hash=hash_token(raw_access_token),
            status=JobStatus.CREATED.value,
            original_filename=safe_filename,
            file_size_bytes=file_size_bytes,
            r2_input_key=r2_input_key,
            sample_scene_id=sample_scene_id,
            expires_at=expires_at,
        )
        await self.jobs.create(job)

        # Bind signed PUT URL to the declared file size to prevent oversized uploads.
        # Signed before the commit so a storage failure leaves no orphan job behind.
        presigned = await self.storage.generate_presigned_upload_url(
            r2_input_key,
            content_type="application/octet-stream",
            content_length=file_size_bytes,
        )
        await self.session.commit()
        logger.info("Created render job %s for %s", job.id, job.customer_email)
        return job, raw_access_token, presigned

    async def get_authorized_job(
        self,
        job_id: uuid.UUID,
        access_token: str | None = None,
        *,
        current_user_id: uuid.UUID | None = None,
        with_relations: bool = False,
    ) -> RenderJob:
        job = await self.jobs.get_by_id(job_id, with_relations=with_relations)
        if job is None:
            raise JobNotFoundError("Job de renderização não encontrado.")
        has_valid_token = bool(
            access_token and verify_token_hash(access_token, job.access_token_hash)
        )
        is_session_owner = bool(
            current_user_id is not None
            and job.user_id is not None
            and job.user_id == current_user_id
        )
        if not has_valid_token and not is_session_owner:
            raise UnauthorizedJobAccessError(
                "Token de acesso inválido ou ausente para este job."
            )
        return job

    async def confirm_upload(
        self,
        job_id: uuid.UUID,
        access_token: str | None,
        *,
        current_user_id: uuid.UUID | None = None,
    ) -> tuple[RenderJob, BlendCompression]:
        job = await self.get_authorized_job(
            job_id,
            access_token,
            current_user_id=current_user_id,
        )
        validate_transition(job.status, JobStatus.UPLOADED, job_id=str(job.id))

        if not job.r2_input_key:
            raise FileValidationError("Chave de armazenamento de entrada ausente para este job.")

        actual_size = await self.storage.get_object_size(job.r2_input_key)
        if actual_size is None:
            raise FileValidationError(
                "Arquivo ainda não encontrado no storage. Conclua o upload antes de confirmar."
            )

        try:
            validate_file_size(
                actual_size,
                max_size_bytes=self.settings.max_upload_size_bytes,
            )
            prefix = await self.storage.read_bytes_prefix(job.r2_input_key, max_bytes=65536)
            compression = validate_blend_magic_bytes(prefix)
        except FileValidationError as exc:
            await self.storage.delete_object(job.r2_input_key)
            transition_job(job, JobStatus.FAILED, error_message=str(exc))
            await self.session.commit()
            logger.warning("Rejected invalid upload for job %s: %s", job.id, exc)
            raise

        claimed = await self.jobs.claim_transition(
            job_id=job.id,
            from_status=JobStatus.CREATED,
            to_status=JobStatus.UPLOADED,
            extra_values={
                "file_size_bytes": actual_size,
                "updated_at": datetime.now(UTC),
            },
        )
        if not claimed:
            await self.session.rollback()
            fresh = await self.jobs.get_by_id(job.id)
            raise InvalidStateTransitionError(
                current_status=fresh.status if fresh else job.status,
                target_status=JobStatus.UPLOADED.value,
                job_id=str(job.id),
            )
        await self.session.commit()
        await self.session.refresh(job)
        logger.info(
            "Confirmed .blend upload for job %s (%s bytes, compression=%s)",
            job.id,
            actual_size,
            compression,
        )
        return job, compression

    async def inspect_job(
        self,
        job_id: uuid.UUID,
        access_token: str | None,
        *,
        current_user_id: uuid.UUID | None = None,
    ) -> tuple[RenderJob, InspectionEvaluation]:
        job = await self.get_authorized_job(
            job_id,
            access_token,
            current_user_id=current_user_id,
        )
        if not job.r2_input_key:
            raise FileValidationError("Arquivo de entrada não configurado para este job.")

        validate_transition(job.status, JobStatus.INSPECTING, job_id=str(job.id))
        claimed = await self.jobs.claim_transition(
            job_id=job.id,
            from_status=JobStatus.UPLOADED,
            to_status=JobStatus.INSPECTING,
            extra_values={"updated_at": datetime.now(UTC)},
        )
        if not claimed:
            await self.session.rollback()
            fresh = await self.jobs.get_by_id(job.id)
            raise InvalidStateTransitionError(
                current_status=fresh.status if fresh else job.status,
                target_status=JobStatus.INSPECTING.value,
                job_id=str(job.id),
            )
        await self.session.commit()
        await self.session.refresh(job)

        try:
            raw_report = await self.inspection_provider.inspect_blend(
                job_id=str(job.id),
                blend_key=job.r2_input_key,
                storage=self.storage,
            )
            evaluation = evaluate_inspection_report(
                raw_report,
                worker_blender_version=self.settings.modal_blender_version,
                max_frames=self.settings.max_frames,
                max_resolution_width=self.settings.max_resolution_width,
                max_resolution_height=self.settings.max_resolution_height,
                max_samples=self.settings.max_samples,
            )
            frame_start = int(evaluation.normalized_report["frame_start"])
            frame_end = int(evaluation.normalized_report["frame_end"])
        except InspectionExecutionError as exc:
            await self._fail_job(job, str(exc))
            logger.error("Inspection execution failed for job %s: %s", job.id, exc)
            raise
        except Exception as exc:
            # A malformed report must end in FAILED too, never leave the job in INSPECTING.
            err_msg = "Erro interno ao inspecionar o arquivo .blend."
            await self._fail_job(job, err_msg)
            logger.exception("Unexpected inspection error for job %s", job.id)
            raise InspectionExecutionError(err_msg) from exc

        job.inspection_json = evaluation.normalized_report
        job.frame_start = frame_start
        job.frame_end = frame_end

        if evaluation.accepted:
            transition_job(job, JobStatus.INSPECTED)
            logger.info("Job %s passed inspection (Cycles)", job.id)
        else:
            rejection_msg = " ".join(evaluation.rejection_reasons)
            transition_job(job, JobStatus.REJECTED, error_message=rejection_msg)
            logger.info("Job %s rejected in inspection: %s", job.id, rejection_msg)

        await self.session.commit()
        return job, evaluation

    async def start_preview(
        self,
        job_id: uuid.UUID,
        access_token: str | None,
        *,
        client_ip: str | None = None,
        current_user_id: uuid.UUID | None = None,
    ) -> RenderJob:
        """Atomically claim INSPECTED -> PREVIEWING, enforce limits, seed frames, and dispatch."""
        job = await self.get_authorized_job(
            job_id,
            access_token,
            current_user_id=current_user_id,
            with_relations=True,
        )
        validate_transition(job.status, JobStatus.PREVIEWING, job_id=str(job.id))

        if not job.r2_input_key or not job.inspection_json:
            raise DomainError("O job precisa ser inspecionado com sucesso antes da prévia.")

        ip_hash = (
            hash_client_ip(client_ip, self.settings.secret_key)
            if client_ip
            else job.client_ip_hash
        )

        await self.rate_limiter.check_allowed(
            customer_email=job.customer_email,
            client_ip_hash=ip_hash,
        )

        await ensure_render_capacity(
            self.session, self.settings, job, extra_seconds=PREVIEW_SECONDS_ESTIMATE
        )

        inspection = job.inspection_json
        frame_start = int(inspection["frame_start"])
        frame_end = int(inspection["frame_end"])
        frame_step = int(inspection.get("frame_step", 1))
        total_frames = int(inspection["total_frames"])
        effective_format = str(inspection.get("effective_output_format", "PNG")).upper()
        is_still = total_frames == 1

        if self.settings.max_frames > 0 and total_frames > self.settings.max_frames:
            raise DomainError(
                f"A cena excede o limite máximo de {self.settings.max_frames} frames por job."
            )

        all_frames = list_all_frame_numbers(frame_start, frame_end, frame_step)
        sample_frames = select_sample_frames(frame_start, frame_end, frame_step)
        sample_set = set(sample_frames)

        now = datetime.now(UTC)
        extra_claim: dict[str, Any] = {
            "sample_frames_json": sample_frames,
            "preview_requested_at": now,
            "provider_name": self.render_provider.provider_name,
            "updated_at": now,
        }
        if ip_hash and not job.client_ip_hash:
            extra_claim["client_ip_hash"] = ip_hash

        claimed = await self.jobs.claim_transition(
            job_id=job.id,
            from_status=JobStatus.INSPECTED,
            to_status=JobStatus.PREVIEWING,
            extra_values=extra_claim,
        )
        if not claimed:
            await self.session.rollback()
            fresh = await self.jobs.get_by_id(job.id)
            raise InvalidStateTransitionError(
                current_status=fresh.status if fresh else job.status,
                target_status=JobStatus.PREVIEWING.value,
                job_id=str(job.id),
            )

        existing_numbers = {f.frame_number for f in job.frames}
        for frame_num in all_frames:
            if frame_num not in existing_numbers:
                self.session.add(
                    JobFrame(
                        job_id=job.id,
                        frame_number=frame_num,
                        status=FrameStatus.PENDING.value,
                        is_sample=frame_num in sample_set,
                    )
                )

        await self.session.commit()
        await self.session.refresh(job)

        try:
            payload = await self._build_preview_payload(
                job=job,
                sample_frames=sample_frames,
                effective_format=effective_format,
                is_still_image=is_still,
            )
            await self._submit_and_record(job, payload)
        except Exception as exc:
            await self.jobs.claim_transition(
                job_id=job_id,
                from_status=JobStatus.PREVIEWING,
                to_status=JobStatus.FAILED,
                extra_values={"error_message": "Falha ao iniciar o worker de prévia."},
            )
            await self.session.commit()
            await self.session.refresh(job)
            logger.exception("Failed to submit preview render for job %s", job_id)
            raise DomainError("Falha ao iniciar o worker de prévia.") from exc
        return job

    async def _submit_and_record(self, job: RenderJob, payload: WorkerRenderPayload) -> None:
        """Submit to the provider and store its job id, cancelling if the id cannot be saved.

        Without the saved id nobody could poll or cancel that worker later, so an unrecorded
        submission is treated as a failed one.
        """
        job_id = job.id
        provider_job_id = await self.render_provider.submit_render(payload)
        try:
            await self.session.execute(
                update(RenderJob)
                .where(RenderJob.id == job_id)
                .values(provider_job_id=provider_job_id, error_message=None)
            )
            await self.session.commit()
            await self.session.refresh(job)
        except Exception:
            await self.session.rollback()
            try:
                await self.render_provider.cancel(provider_job_id)
            except Exception:
                logger.exception("Could not cancel unrecorded worker %s", provider_job_id)
            raise

    async def dispatch_full_render(self, job: RenderJob) -> RenderJob:
        """Atomically claim PAID -> QUEUED and dispatch full render reusing RENDERED frames.

        If provider dispatch fails transiently, rolls back status to PAID so the
        periodic ReconcileService can retry dispatch or issue an automatic refund.
        """
        job_id = job.id  # a rollback expires the ORM object, so keep the id apart
        validate_transition(job.status, JobStatus.QUEUED, job_id=str(job_id))
        if not job.r2_input_key or not job.inspection_json or not job.max_budget_sec:
            raise DomainError("Job sem orçamento ou inspeção válidos para renderização completa.")

        job_frames = await self.frames.list_by_job(job.id)
        if not job_frames:
            raise DomainError("Nenhum frame encontrado para este job.")

        effective_format = str(
            job.inspection_json.get("effective_output_format", "PNG")
        ).upper()
        total_frames = int(job.inspection_json.get("total_frames", len(job_frames)))
        is_still = total_frames == 1

        claimed = await self.jobs.claim_transition(
            job_id=job.id,
            from_status=JobStatus.PAID,
            to_status=JobStatus.QUEUED,
            extra_values={
                "provider_name": self.render_provider.provider_name,
                "updated_at": datetime.now(UTC),
            },
        )
        if not claimed:
            await self.session.rollback()
            fresh = await self.jobs.get_by_id(job.id)
            raise InvalidStateTransitionError(
                current_status=fresh.status if fresh else job.status,
                target_status=JobStatus.QUEUED.value,
                job_id=str(job.id),
            )
        await self.session.commit()
        await self.session.refresh(job)
        job_frames = await self.frames.list_by_job(job.id)

        try:
            payload = await self._build_full_render_payload(
                job=job,
                job_frames=job_frames,
                effective_format=effective_format,
                is_still_image=is_still,
            )
            await self._submit_and_record(job, payload)
        except Exception as exc:
            # Revert QUEUED -> PAID so the customer's paid job is recovered by ReconcileService
            # (retried or automatically refunded) instead of being lost in FAILED.
            await self.session.execute(
                update(RenderJob)
                .where(RenderJob.id == job_id)
                .where(RenderJob.status == JobStatus.QUEUED.value)
                .values(
                    status=JobStatus.PAID.value,
                    error_message=(
                        "Falha temporária ao despachar para GPU; reenfileiramento pendente."
                    ),
                    updated_at=datetime.now(UTC),
                )
            )
            await self.session.commit()
            await self.session.refresh(job)
            logger.exception(
                "Failed to submit full render for paid job %s; reverted to PAID",
                job_id,
            )
            raise DomainError("Falha ao iniciar renderização completa.") from exc

        return job

    async def _build_preview_payload(
        self,
        *,
        job: RenderJob,
        sample_frames: list[int],
        effective_format: str,
        is_still_image: bool,
    ) -> WorkerRenderPayload:
        assert job.r2_input_key is not None
        required_ttl = max(
            self.settings.presigned_url_expires_seconds,
            int(self.settings.preview_timeout_seconds) + _PRESIGNED_URL_SAFETY_BUFFER_SEC,
        )
        blend_dl = await self.storage.generate_presigned_download_url(
            job.r2_input_key,
            expires_in_seconds=required_ttl,
        )
        ext = _ext_for_format(effective_format)

        frame_specs: list[WorkerFrameSpec] = []
        for frame_num in sample_frames:
            clean_key = (
                None if is_still_image else f"jobs/{job.id}/frames/frame_{frame_num:06d}{ext}"
            )
            clean_upload = (
                await self.storage.generate_presigned_upload_url(
                    clean_key,
                    expires_in_seconds=required_ttl,
                )
                if clean_key
                else None
            )
            wm_key = f"jobs/{job.id}/previews/frame_{frame_num:06d}.jpg"
            wm_upload = await self.storage.generate_presigned_upload_url(
                wm_key,
                content_type="image/jpeg",
                expires_in_seconds=required_ttl,
            )
            frame_specs.append(
                WorkerFrameSpec(
                    frame_number=frame_num,
                    already_rendered=False,
                    clean_key=clean_key,
                    clean_upload_url=clean_upload.url if clean_upload else None,
                    watermarked_key=wm_key,
                    watermarked_upload_url=wm_upload.url,
                )
            )

        cb_ttl = max(self.settings.worker_callback_ttl_seconds, required_ttl)
        cb_token = create_worker_callback_token(
            job.id,
            self.settings.secret_key,
            ttl_seconds=cb_ttl,
        )
        cb_base = f"{self.settings.app_base_url.rstrip('/')}/api/v1/internal/jobs/{job.id}"
        provider_caps = self.render_provider.capabilities()

        return WorkerRenderPayload(
            job_id=str(job.id),
            mode="preview",
            blend_download_url=blend_dl.url,
            blender_executable=self.settings.blender_executable,
            cycles_device=self.settings.blender_cycles_device,
            effective_output_format=effective_format,
            is_still_image=is_still_image,
            resolution_scale_factor=STILL_PREVIEW_SCALE_FACTOR if is_still_image else 1.0,
            timeout_seconds=float(self.settings.preview_timeout_seconds),
            max_budget_sec=float(self.settings.preview_timeout_seconds),
            callback_base_url=cb_base,
            callback_token=cb_token,
            frames=frame_specs,
            strict_gpu=provider_caps.strict_gpu,
            max_output_zip_bytes=self.settings.max_output_zip_bytes,
            sample_scene_id=job.sample_scene_id,
        )

    async def _build_full_render_payload(
        self,
        *,
        job: RenderJob,
        job_frames: list[JobFrame],
        effective_format: str,
        is_still_image: bool,
    ) -> WorkerRenderPayload:
        assert job.r2_input_key is not None
        assert job.max_budget_sec is not None
        required_ttl = max(
            self.settings.presigned_url_expires_seconds,
            int(math.ceil(job.max_budget_sec)) + _PRESIGNED_URL_SAFETY_BUFFER_SEC,
        )
        blend_dl = await self.storage.generate_presigned_download_url(
            job.r2_input_key,
            expires_in_seconds=required_ttl,
        )
        ext = _ext_for_format(effective_format)

        frame_specs: list[WorkerFrameSpec] = []
        for frame in job_frames:
            if frame.status == FrameStatus.RENDERED.value and frame.r2_clean_key:
                clean_dl = await self.storage.generate_presigned_download_url(
                    frame.r2_clean_key,
                    expires_in_seconds=required_ttl,
                )
                frame_specs.append(
                    WorkerFrameSpec(
                        frame_number=frame.frame_number,
                        already_rendered=True,
                        clean_key=frame.r2_clean_key,
                        clean_download_url=clean_dl.url,
                    )
                )
            else:
                clean_key = f"jobs/{job.id}/frames/frame_{frame.frame_number:06d}{ext}"
                clean_upload = await self.storage.generate_presigned_upload_url(
                    clean_key,
                    expires_in_seconds=required_ttl,
                )
                frame_specs.append(
                    WorkerFrameSpec(
                        frame_number=frame.frame_number,
                        already_rendered=False,
                        clean_key=clean_key,
                        clean_upload_url=clean_upload.url,
                    )
                )

        zip_key = f"jobs/{job.id}/output/render_{job.id}.zip"
        zip_upload = await self.storage.generate_presigned_upload_url(
            zip_key,
            content_type="application/zip",
            expires_in_seconds=required_ttl,
        )
        cb_ttl = max(self.settings.worker_callback_ttl_seconds, required_ttl)
        cb_token = create_worker_callback_token(
            job.id,
            self.settings.secret_key,
            ttl_seconds=cb_ttl,
        )
        cb_base = f"{self.settings.app_base_url.rstrip('/')}/api/v1/internal/jobs/{job.id}"
        provider_caps = self.render_provider.capabilities()

        return WorkerRenderPayload(
            job_id=str(job.id),
            mode="full",
            blend_download_url=blend_dl.url,
            blender_executable=self.settings.blender_executable,
            cycles_device=self.settings.blender_cycles_device,
            effective_output_format=effective_format,
            is_still_image=is_still_image,
            resolution_scale_factor=1.0,
            timeout_seconds=float(job.max_budget_sec),
            max_budget_sec=float(job.max_budget_sec),
            callback_base_url=cb_base,
            callback_token=cb_token,
            frames=frame_specs,
            output_zip_key=zip_key,
            output_zip_upload_url=zip_upload.url,
            strict_gpu=provider_caps.strict_gpu,
            max_output_zip_bytes=self.settings.max_output_zip_bytes,
            sample_scene_id=job.sample_scene_id,
        )

    async def handle_worker_frame_callback(
        self,
        job_id: uuid.UUID,
        frame_number: int,
        payload: WorkerFrameCallbackRequest,
    ) -> JobFrame:
        job = await self.jobs.get_by_id(job_id)
        if job is None:
            raise JobNotFoundError("Job de renderização não encontrado.")

        # Validate frame belongs to this job's seeded frame set (reject arbitrary numbers)
        existing_frame = await self.frames.get_by_job_and_number(job.id, frame_number)
        if existing_frame is None:
            raise DomainError(
                f"Frame {frame_number} não pertence ao intervalo planejado deste job."
            )

        clean_key = validate_job_scoped_storage_key(job.id, payload.r2_clean_key)
        wm_key = validate_job_scoped_storage_key(job.id, payload.r2_watermarked_key)

        # Late callbacks (cancelled or already finished worker) must not rewrite delivered frames.
        already_rendered = existing_frame.status == FrameStatus.RENDERED.value
        if job.status not in WORKER_ACTIVE_STATUSES or (
            already_rendered and payload.status != FrameStatus.RENDERED.value
        ):
            logger.info(
                "Ignored late frame callback for job %s frame %s (job=%s, frame=%s).",
                job.id,
                frame_number,
                job.status,
                existing_frame.status,
            )
            return existing_frame

        frame = await self.frames.upsert_frame(
            job_id=job.id,
            frame_number=frame_number,
            status=payload.status,
            is_sample=payload.is_sample,
            r2_clean_key=clean_key,
            r2_watermarked_key=wm_key,
            pure_render_sec=payload.pure_render_sec,
        )
        await self.session.commit()
        return frame

    async def handle_worker_stage_callback(
        self,
        job_id: uuid.UUID,
        stage: str,
    ) -> RenderJob:
        job = await self.jobs.get_for_update(job_id)
        if job is None:
            raise JobNotFoundError("Job de renderização não encontrado.")
        target = JobStatus(stage)
        if job.status != target.value:
            transition_job(job, target)
            await self.session.commit()
        return job

    async def handle_worker_complete_callback(
        self,
        job_id: uuid.UUID,
        payload: WorkerCompleteCallbackRequest,
    ) -> RenderJob:
        job = await self.jobs.get_for_update(job_id, with_relations=True)
        if job is None:
            raise JobNotFoundError("Job de renderização não encontrado.")

        output_zip_key = validate_job_scoped_storage_key(job.id, payload.output_zip_key)

        # The callback must match the phase the job is in. Anything else is a repeated delivery
        # or a worker that was already given up on, and must not change money or files.
        expected_statuses = (
            {JobStatus.PREVIEWING.value} if payload.mode == "preview" else FULL_RENDER_STATUSES
        )
        if job.status not in expected_statuses:
            logger.warning(
                "Ignored %s completion callback for job %s in status %s.",
                payload.mode,
                job.id,
                job.status,
            )
            await self.session.commit()  # nothing changed; releases the row lock
            return job

        if payload.mode == "preview":
            if payload.outcome == "COMPLETED":
                inspection = job.inspection_json or {}
                total_frames = int(inspection.get("total_frames", len(job.frames) or 1))
                is_still = total_frames == 1
                rendered_samples = sum(
                    1
                    for f in job.frames
                    if f.is_sample and f.status == FrameStatus.RENDERED.value
                )
                measured = [float(s) for s in payload.pure_render_sec_list] or [
                    f.pure_render_sec
                    for f in job.frames
                    if f.is_sample and f.pure_render_sec is not None
                ]
                sample_times = [max(_MIN_PURE_RENDER_SEC, sec) for sec in measured]
                if not sample_times:
                    transition_job(
                        job,
                        JobStatus.FAILED,
                        error_message="Não foi possível medir o tempo puro de render do Cycles.",
                    )
                    await self.session.commit()
                    return job

                provider_caps = self.render_provider.capabilities()
                quote = calculate_price_quote(
                    total_frames=total_frames,
                    sample_pure_render_secs=sample_times,
                    sample_overhead_secs=[float(o) for o in payload.per_frame_overhead_sec_list],
                    rendered_reusable_frames=rendered_samples,
                    is_still_image=is_still,
                    settings=self.settings,
                    provider_hourly_usd=provider_caps.hourly_usd,
                )
                job.pure_render_sec_per_frame = quote.pure_render_sec_per_frame
                job.estimated_total_gpu_sec = quote.estimated_total_gpu_sec
                job.quoted_price_cents = quote.quoted_price_cents
                job.max_budget_sec = quote.max_budget_sec

                # Reject jobs whose budget exceeds the provider's hard execution timeout
                max_allowed_budget = max(
                    60.0, float(provider_caps.max_timeout_sec) - _PROVIDER_PACKAGING_BUFFER_SEC
                )
                if quote.max_budget_sec > max_allowed_budget:
                    max_minutes = int(max_allowed_budget // 60)
                    transition_job(
                        job,
                        JobStatus.FAILED,
                        error_message=(
                            f"O tempo estimado de renderização excede o limite máximo de "
                            f"{max_minutes} minutos por job do provedor atual. "
                            "Reduza o intervalo de frames ou as amostras e envie novamente."
                        ),
                    )
                    await self.session.commit()
                    return job

                transition_job(job, JobStatus.AWAITING_PAYMENT)
            else:
                transition_job(
                    job,
                    JobStatus.FAILED,
                    error_message=payload.error_message or "Falha ao gerar prévia do projeto.",
                )
        else:
            # Full render completion
            if payload.outcome == "COMPLETED" and not output_zip_key:
                # "Done" without a file to download is not a delivery: fail it so it is refunded.
                transition_job(
                    job,
                    JobStatus.FAILED,
                    error_message="O render terminou, mas o arquivo final não foi entregue.",
                )
            elif payload.outcome == "COMPLETED":
                if job.status == JobStatus.QUEUED.value:
                    transition_job(job, JobStatus.RENDERING)
                if job.status == JobStatus.RENDERING.value:
                    transition_job(job, JobStatus.PACKAGING)
                job.r2_output_key = output_zip_key
                job.expires_at = self._renewed_expiration()
                transition_job(job, JobStatus.DONE)
            elif payload.outcome == "PAUSED_BUDGET_CAP":
                if job.status == JobStatus.QUEUED.value:
                    transition_job(job, JobStatus.RENDERING)
                if output_zip_key:
                    job.r2_output_key = output_zip_key
                job.expires_at = self._renewed_expiration()
                transition_job(
                    job,
                    JobStatus.PAUSED_BUDGET_CAP,
                    error_message=(
                        payload.error_message
                        or "Teto rígido de tempo contratado atingido (overdraft = 0). "
                        "Os frames concluídos foram preservados."
                    ),
                )
            else:
                transition_job(
                    job,
                    JobStatus.FAILED,
                    error_message=payload.error_message or "Falha durante a renderização completa.",
                )

        await self.session.commit()

        # Best-effort credit refunds + lifecycle emails AFTER primary DB commit
        if payload.mode != "preview":
            if job.status == JobStatus.DONE.value:
                await self.notifications.notify_job_done(job)
            elif job.status == JobStatus.PAUSED_BUDGET_CAP.value:
                if job.payment_method == PaymentMethod.CREDITS.value:
                    from app.services.credit_service import CreditService

                    credit_svc = CreditService(
                        session=self.session,
                        settings=self.settings,
                        email_provider=self.email_provider,
                    )
                    try:
                        await credit_svc.refund_job_credits(job)
                    except Exception:
                        logger.exception(
                            "Immediate proportional credit refund failed for job %s; "
                            "ReconcileService will retry.",
                            job.id,
                        )
                await self.notifications.notify_job_paused_budget_cap(job)
            elif job.status == JobStatus.FAILED.value:
                if job.payment_method == PaymentMethod.CREDITS.value:
                    from app.services.credit_service import CreditService

                    refunded_credits = False
                    if not job.r2_output_key:
                        credit_svc = CreditService(
                            session=self.session,
                            settings=self.settings,
                            email_provider=self.email_provider,
                        )
                        try:
                            entry = await credit_svc.refund_job_credits(job)
                            refunded_credits = entry is not None
                        except Exception:
                            logger.exception(
                                "Immediate full credit refund failed for job %s; "
                                "ReconcileService will retry.",
                                job.id,
                            )
                    await self.notifications.notify_job_failed_after_payment(
                        job,
                        refunded=refunded_credits,
                    )
                else:
                    was_paid = any(
                        p.status in {PaymentStatus.APPROVED.value, PaymentStatus.REFUNDED.value}
                        for p in job.payments
                    )
                    if was_paid:
                        already_refunded = any(
                            p.status == PaymentStatus.REFUNDED.value for p in job.payments
                        )
                        await self.notifications.notify_job_failed_after_payment(
                            job,
                            refunded=already_refunded,
                        )

        return job
