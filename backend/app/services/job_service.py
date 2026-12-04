import logging
import tempfile
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import (
    DomainError,
    FileValidationError,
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
from app.db.models import FrameStatus, JobFrame, JobStatus, RenderJob
from app.db.repositories import FrameRepository, JobRepository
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


def _ext_for_format(fmt: str) -> str:
    return _FORMAT_EXTENSIONS.get(fmt.upper(), ".png")


class JobService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        storage: StorageProvider,
        settings: Settings,
        render_provider: RenderProvider | None = None,
        inspect_runner: InspectRunner = run_blender_inspection,
    ) -> None:
        self.session = session
        self.storage = storage
        self.settings = settings
        self.render_provider = render_provider or LocalRenderProvider(settings)
        self.inspect_runner = inspect_runner
        self.jobs = JobRepository(session)
        self.frames = FrameRepository(session)
        self.rate_limiter = PreviewRateLimitService(session, settings)

    async def create_job(
        self,
        *,
        customer_email: str,
        original_filename: str,
        file_size_bytes: int,
        client_ip: str | None = None,
    ) -> tuple[RenderJob, str, PresignedUrl]:
        safe_filename = sanitize_and_validate_filename(original_filename)
        validate_file_size(
            file_size_bytes,
            max_size_bytes=self.settings.max_upload_size_bytes,
        )

        job_id = uuid.uuid4()
        raw_access_token = generate_access_token()
        r2_input_key = f"jobs/{job_id}/input.blend"
        expires_at = datetime.now(UTC) + timedelta(hours=self.settings.job_expiration_hours)
        ip_hash = (
            hash_client_ip(client_ip, self.settings.secret_key)
            if client_ip
            else None
        )

        job = RenderJob(
            id=job_id,
            customer_email=customer_email.strip().lower(),
            client_ip_hash=ip_hash,
            access_token_hash=hash_token(raw_access_token),
            status=JobStatus.CREATED.value,
            original_filename=safe_filename,
            file_size_bytes=file_size_bytes,
            r2_input_key=r2_input_key,
            expires_at=expires_at,
        )
        await self.jobs.create(job)
        await self.session.commit()

        presigned = await self.storage.generate_presigned_upload_url(
            r2_input_key,
            content_type="application/octet-stream",
        )
        logger.info("Created render job %s for %s", job.id, job.customer_email)
        return job, raw_access_token, presigned

    async def get_authorized_job(
        self,
        job_id: uuid.UUID,
        access_token: str | None,
        *,
        with_relations: bool = False,
    ) -> RenderJob:
        job = await self.jobs.get_by_id(job_id, with_relations=with_relations)
        if job is None:
            raise JobNotFoundError("Job de renderização não encontrado.")
        if not access_token or not verify_token_hash(access_token, job.access_token_hash):
            raise UnauthorizedJobAccessError(
                "Token de acesso inválido ou ausente para este job."
            )
        return job

    async def confirm_upload(
        self,
        job_id: uuid.UUID,
        access_token: str | None,
    ) -> tuple[RenderJob, BlendCompression]:
        job = await self.get_authorized_job(job_id, access_token)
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

        job.file_size_bytes = actual_size
        transition_job(job, JobStatus.UPLOADED)
        await self.session.commit()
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
    ) -> tuple[RenderJob, InspectionEvaluation]:
        job = await self.get_authorized_job(job_id, access_token)
        if not job.r2_input_key:
            raise FileValidationError("Arquivo de entrada não configurado para este job.")

        transition_job(job, JobStatus.INSPECTING)
        await self.session.commit()

        try:
            with tempfile.TemporaryDirectory(prefix=f"rf_inspect_{job.id}_") as tmp_dir:
                local_blend = Path(tmp_dir) / "input.blend"
                await self.storage.download_to_path(job.r2_input_key, local_blend)

                raw_report = await self.inspect_runner(
                    blender_executable=self.settings.blender_executable,
                    blend_path=local_blend,
                    timeout_seconds=self.settings.inspect_timeout_seconds,
                )
        except InspectionExecutionError as exc:
            transition_job(job, JobStatus.FAILED, error_message=str(exc))
            await self.session.commit()
            logger.error("Inspection execution failed for job %s: %s", job.id, exc)
            raise
        except Exception as exc:
            err_msg = "Erro interno ao inspecionar o arquivo .blend."
            transition_job(job, JobStatus.FAILED, error_message=err_msg)
            await self.session.commit()
            logger.exception("Unexpected inspection error for job %s", job.id)
            raise InspectionExecutionError(err_msg) from exc

        evaluation = evaluate_inspection_report(
            raw_report,
            worker_blender_version=self.settings.modal_blender_version,
        )
        job.inspection_json = evaluation.normalized_report
        job.frame_start = evaluation.normalized_report["frame_start"]
        job.frame_end = evaluation.normalized_report["frame_end"]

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
    ) -> RenderJob:
        """Validate rate limit, seed JobFrame rows, and dispatch isolated preview worker."""
        job = await self.get_authorized_job(job_id, access_token, with_relations=True)
        validate_transition(job.status, JobStatus.PREVIEWING, job_id=str(job.id))

        if not job.r2_input_key or not job.inspection_json:
            raise DomainError("O job precisa ser inspecionado com sucesso antes da prévia.")

        ip_hash = (
            hash_client_ip(client_ip, self.settings.secret_key)
            if client_ip
            else job.client_ip_hash
        )
        if ip_hash and not job.client_ip_hash:
            job.client_ip_hash = ip_hash

        await self.rate_limiter.check_allowed(
            customer_email=job.customer_email,
            client_ip_hash=ip_hash,
        )

        inspection = job.inspection_json
        frame_start = int(inspection["frame_start"])
        frame_end = int(inspection["frame_end"])
        frame_step = int(inspection.get("frame_step", 1))
        total_frames = int(inspection["total_frames"])
        effective_format = str(inspection.get("effective_output_format", "PNG")).upper()
        is_still = total_frames == 1

        all_frames = list_all_frame_numbers(frame_start, frame_end, frame_step)
        sample_frames = select_sample_frames(frame_start, frame_end, frame_step)
        sample_set = set(sample_frames)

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

        job.sample_frames_json = sample_frames
        job.preview_requested_at = datetime.now(UTC)
        job.provider_name = self.render_provider.provider_name
        transition_job(job, JobStatus.PREVIEWING)
        await self.session.commit()

        payload = await self._build_preview_payload(
            job=job,
            sample_frames=sample_frames,
            effective_format=effective_format,
            is_still_image=is_still,
        )
        try:
            provider_job_id = await self.render_provider.submit_render(payload)
        except Exception as exc:
            transition_job(
                job,
                JobStatus.FAILED,
                error_message="Falha ao iniciar o worker de prévia.",
            )
            await self.session.commit()
            logger.exception("Failed to submit preview render for job %s", job.id)
            raise DomainError("Falha ao iniciar o worker de prévia.") from exc

        job.provider_job_id = provider_job_id
        await self.session.commit()
        return job

    async def dispatch_full_render(self, job: RenderJob) -> RenderJob:
        """Transition PAID -> QUEUED and dispatch full render reusing already-RENDERED frames."""
        validate_transition(job.status, JobStatus.QUEUED, job_id=str(job.id))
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

        job.provider_name = self.render_provider.provider_name
        transition_job(job, JobStatus.QUEUED)
        await self.session.commit()

        payload = await self._build_full_render_payload(
            job=job,
            job_frames=job_frames,
            effective_format=effective_format,
            is_still_image=is_still,
        )
        try:
            provider_job_id = await self.render_provider.submit_render(payload)
        except Exception as exc:
            transition_job(
                job,
                JobStatus.FAILED,
                error_message="Falha ao enfileirar o render completo no provedor de GPU.",
            )
            await self.session.commit()
            logger.exception("Failed to submit full render for job %s", job.id)
            raise DomainError("Falha ao iniciar renderização completa.") from exc

        job.provider_job_id = provider_job_id
        await self.session.commit()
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
        blend_dl = await self.storage.generate_presigned_download_url(job.r2_input_key)
        ext = _ext_for_format(effective_format)

        frame_specs: list[WorkerFrameSpec] = []
        for frame_num in sample_frames:
            clean_key = (
                None if is_still_image else f"jobs/{job.id}/frames/frame_{frame_num:06d}{ext}"
            )
            clean_upload = (
                await self.storage.generate_presigned_upload_url(clean_key)
                if clean_key
                else None
            )
            wm_key = f"jobs/{job.id}/previews/frame_{frame_num:06d}.jpg"
            wm_upload = await self.storage.generate_presigned_upload_url(
                wm_key,
                content_type="image/jpeg",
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

        cb_token = create_worker_callback_token(
            job.id,
            self.settings.secret_key,
            ttl_seconds=self.settings.worker_callback_ttl_seconds,
        )
        cb_base = f"{self.settings.app_base_url.rstrip('/')}/api/v1/internal/jobs/{job.id}"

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
        blend_dl = await self.storage.generate_presigned_download_url(job.r2_input_key)
        ext = _ext_for_format(effective_format)

        frame_specs: list[WorkerFrameSpec] = []
        for frame in job_frames:
            if frame.status == FrameStatus.RENDERED.value and frame.r2_clean_key:
                clean_dl = await self.storage.generate_presigned_download_url(frame.r2_clean_key)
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
                clean_upload = await self.storage.generate_presigned_upload_url(clean_key)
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
        )
        cb_token = create_worker_callback_token(
            job.id,
            self.settings.secret_key,
            ttl_seconds=self.settings.worker_callback_ttl_seconds,
        )
        cb_base = f"{self.settings.app_base_url.rstrip('/')}/api/v1/internal/jobs/{job.id}"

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

        frame = await self.frames.upsert_frame(
            job_id=job.id,
            frame_number=frame_number,
            status=payload.status,
            is_sample=payload.is_sample,
            r2_clean_key=payload.r2_clean_key,
            r2_watermarked_key=payload.r2_watermarked_key,
            pure_render_sec=payload.pure_render_sec,
        )
        await self.session.commit()
        return frame

    async def handle_worker_stage_callback(
        self,
        job_id: uuid.UUID,
        stage: str,
    ) -> RenderJob:
        job = await self.jobs.get_by_id(job_id)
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
        job = await self.jobs.get_by_id(job_id, with_relations=True)
        if job is None:
            raise JobNotFoundError("Job de renderização não encontrado.")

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
                sample_times = payload.pure_render_sec_list or [
                    f.pure_render_sec
                    for f in job.frames
                    if f.is_sample and f.pure_render_sec is not None
                ]
                if not sample_times:
                    transition_job(
                        job,
                        JobStatus.FAILED,
                        error_message="Não foi possível medir o tempo puro de render do Cycles.",
                    )
                    await self.session.commit()
                    return job

                quote = calculate_price_quote(
                    total_frames=total_frames,
                    sample_pure_render_secs=sample_times,
                    rendered_reusable_frames=rendered_samples,
                    is_still_image=is_still,
                    settings=self.settings,
                )
                job.pure_render_sec_per_frame = quote.pure_render_sec_per_frame
                job.estimated_total_gpu_sec = quote.estimated_total_gpu_sec
                job.quoted_price_cents = quote.quoted_price_cents
                job.max_budget_sec = quote.max_budget_sec
                transition_job(job, JobStatus.AWAITING_PAYMENT)
            else:
                transition_job(
                    job,
                    JobStatus.FAILED,
                    error_message=payload.error_message or "Falha ao gerar prévia do projeto.",
                )
        else:
            # Full render completion
            if payload.outcome == "COMPLETED":
                if job.status == JobStatus.QUEUED.value:
                    transition_job(job, JobStatus.RENDERING)
                if job.status == JobStatus.RENDERING.value:
                    transition_job(job, JobStatus.PACKAGING)
                job.r2_output_key = payload.output_zip_key
                transition_job(job, JobStatus.DONE)
            elif payload.outcome == "PAUSED_BUDGET_CAP":
                if job.status == JobStatus.QUEUED.value:
                    transition_job(job, JobStatus.RENDERING)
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
        return job
