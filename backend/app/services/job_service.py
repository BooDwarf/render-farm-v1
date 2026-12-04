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
    FileValidationError,
    JobNotFoundError,
    UnauthorizedJobAccessError,
)
from app.core.security import (
    generate_access_token,
    hash_client_ip,
    hash_token,
    verify_token_hash,
)
from app.db.models import JobStatus, RenderJob
from app.db.repositories import JobRepository
from app.providers.storage.base import PresignedUrl, StorageProvider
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
from app.services.state_machine import transition_job, validate_transition

logger = logging.getLogger(__name__)

InspectRunner = Callable[..., Awaitable[dict[str, Any]]]


class JobService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        storage: StorageProvider,
        settings: Settings,
        inspect_runner: InspectRunner = run_blender_inspection,
    ) -> None:
        self.session = session
        self.storage = storage
        self.settings = settings
        self.inspect_runner = inspect_runner
        self.jobs = JobRepository(session)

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
