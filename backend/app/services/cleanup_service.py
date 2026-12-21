import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import JobStatus, RenderJob
from app.db.repositories import ACTIVE_PROTECTED_JOB_STATUSES, JobRepository
from app.providers.storage.base import StorageProvider
from app.services.state_machine import can_transition, transition_job

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CleanupResult:
    expired_jobs_count: int
    deleted_objects_count: int
    expired_job_ids: list[str] = field(default_factory=list)


def collect_job_storage_keys(job: RenderJob) -> list[str]:
    """Collect every input, frame, preview, and output storage key associated with a job."""
    keys: list[str] = []
    if job.r2_input_key:
        keys.append(job.r2_input_key)
    if job.r2_output_key:
        keys.append(job.r2_output_key)
    for frame in job.frames:
        if frame.r2_clean_key:
            keys.append(frame.r2_clean_key)
        if frame.r2_watermarked_key:
            keys.append(frame.r2_watermarked_key)
    return list(dict.fromkeys(keys))


class CleanupService:
    """Deletes expired non-active job artifacts (>24h) and marks jobs EXPIRED.

    Storage files (.blend, frames, previews, .zip) are purged to keep storage costs near zero,
    while the RenderJob database row and metadata (filename, frames, pricing, payment_method,
    r2_output_key delivery marker) remain preserved permanently for account history.
    """

    def __init__(self, *, session: AsyncSession, storage: StorageProvider) -> None:
        self.session = session
        self.storage = storage
        self.jobs = JobRepository(session)

    async def cleanup_expired_jobs(self, *, now: datetime | None = None) -> CleanupResult:
        current = now or datetime.now(UTC)
        expired_jobs = await self.jobs.list_expired_jobs(current)
        if not expired_jobs:
            return CleanupResult(expired_jobs_count=0, deleted_objects_count=0, expired_job_ids=[])

        total_deleted = 0
        expired_ids: list[str] = []

        for job in expired_jobs:
            # Extra defense-in-depth: never purge active/paid jobs in flight
            if job.status in ACTIVE_PROTECTED_JOB_STATUSES:
                continue

            # 1. Delete all explicitly tracked keys (including any legacy/custom key paths)
            keys = collect_job_storage_keys(job)
            deleted_for_job = 0
            if keys:
                deleted_for_job += await self.storage.delete_objects(keys)

            # 2. Delete by prefix jobs/{id}/ to purge orphaned uploads, partial frames, etc.
            deleted_for_job += await self.storage.delete_prefix(f"jobs/{job.id}/")
            total_deleted += deleted_for_job

            if can_transition(job.status, JobStatus.EXPIRED):
                transition_job(job, JobStatus.EXPIRED)
            else:
                transition_job(
                    job,
                    JobStatus.FAILED,
                    error_message="Job expirado após período de retenção de 24h.",
                )
                transition_job(job, JobStatus.EXPIRED)

            expired_ids.append(str(job.id))
            logger.info(
                "Expired job %s and deleted %s storage object(s).",
                job.id,
                deleted_for_job,
            )

        await self.session.commit()
        return CleanupResult(
            expired_jobs_count=len(expired_ids),
            deleted_objects_count=total_deleted,
            expired_job_ids=expired_ids,
        )
