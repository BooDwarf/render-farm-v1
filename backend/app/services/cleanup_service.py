"""Storage retention: expire old jobs, then delete their files.

The order matters for money safety:
1. claim_expired() moves the job to EXPIRED in one conditional UPDATE and commits. A payment
   that arrives at the same moment makes the claim fail, so a paid job never loses its files.
2. Only then are the files deleted. If storage fails, storage_purged_at stays NULL and the
   next run tries again.

The database row (filename, price, payment, delivery marker) is kept for the account history.
"""

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import RenderJob
from app.db.repositories import JobRepository
from app.providers.storage.base import StorageProvider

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
    def __init__(self, *, session: AsyncSession, storage: StorageProvider) -> None:
        self.session = session
        self.storage = storage
        self.jobs = JobRepository(session)

    async def cleanup_expired_jobs(self, *, now: datetime | None = None) -> CleanupResult:
        current = now or datetime.now(UTC)

        expired_ids: list[str] = []
        for job_id in await self.jobs.list_expired_job_ids(current):
            if await self.jobs.claim_expired(job_id=job_id, now=current):
                expired_ids.append(str(job_id))
            await self.session.commit()

        total_deleted = 0
        for job_id in await self.jobs.list_unpurged_expired_job_ids():
            try:
                total_deleted += await self._purge_files(job_id, now=current)
            except Exception:
                await self.session.rollback()
                logger.exception("Could not delete files of expired job %s; will retry.", job_id)

        return CleanupResult(
            expired_jobs_count=len(expired_ids),
            deleted_objects_count=total_deleted,
            expired_job_ids=expired_ids,
        )

    async def _purge_files(self, job_id: UUID, *, now: datetime) -> int:
        job = await self.jobs.get_for_update(job_id, with_relations=True)
        if job is None:
            return 0
        # Tracked keys first, then the whole jobs/<id>/ prefix for orphaned uploads.
        deleted = await self.storage.delete_objects(collect_job_storage_keys(job))
        deleted += await self.storage.delete_prefix(f"jobs/{job.id}/")
        job.storage_purged_at = now
        await self.session.commit()
        logger.info("Expired job %s and deleted %s storage object(s).", job_id, deleted)
        return deleted
