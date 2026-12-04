from app.core.exceptions import InvalidStateTransitionError
from app.db.models import JobStatus, RenderJob

ALLOWED_TRANSITIONS: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.CREATED: frozenset({JobStatus.UPLOADED, JobStatus.FAILED, JobStatus.EXPIRED}),
    JobStatus.UPLOADED: frozenset({JobStatus.INSPECTING, JobStatus.FAILED, JobStatus.EXPIRED}),
    JobStatus.INSPECTING: frozenset({JobStatus.INSPECTED, JobStatus.REJECTED, JobStatus.FAILED}),
    JobStatus.INSPECTED: frozenset({JobStatus.PREVIEWING, JobStatus.FAILED, JobStatus.EXPIRED}),
    JobStatus.REJECTED: frozenset({JobStatus.EXPIRED}),
    JobStatus.PREVIEWING: frozenset({JobStatus.AWAITING_PAYMENT, JobStatus.FAILED}),
    JobStatus.AWAITING_PAYMENT: frozenset({JobStatus.PAID, JobStatus.FAILED, JobStatus.EXPIRED}),
    JobStatus.PAID: frozenset({JobStatus.QUEUED, JobStatus.FAILED}),
    JobStatus.QUEUED: frozenset({JobStatus.RENDERING, JobStatus.FAILED}),
    JobStatus.RENDERING: frozenset(
        {JobStatus.PACKAGING, JobStatus.PAUSED_BUDGET_CAP, JobStatus.FAILED}
    ),
    JobStatus.PACKAGING: frozenset(
        {JobStatus.DONE, JobStatus.PAUSED_BUDGET_CAP, JobStatus.FAILED}
    ),
    JobStatus.DONE: frozenset({JobStatus.EXPIRED}),
    JobStatus.PAUSED_BUDGET_CAP: frozenset({JobStatus.EXPIRED}),
    JobStatus.FAILED: frozenset({JobStatus.EXPIRED}),
    JobStatus.EXPIRED: frozenset(),
}


def can_transition(current: JobStatus | str, target: JobStatus | str) -> bool:
    """Return True if transitioning from current status to target status is allowed."""
    current_enum = JobStatus(current)
    target_enum = JobStatus(target)
    return target_enum in ALLOWED_TRANSITIONS[current_enum]


def validate_transition(
    current: JobStatus | str,
    target: JobStatus | str,
    *,
    job_id: str | None = None,
) -> JobStatus:
    """Validate a transition and return target JobStatus or raise InvalidStateTransitionError."""
    current_enum = JobStatus(current)
    target_enum = JobStatus(target)
    if target_enum not in ALLOWED_TRANSITIONS[current_enum]:
        raise InvalidStateTransitionError(
            current_status=current_enum.value,
            target_status=target_enum.value,
            job_id=job_id,
        )
    return target_enum


def transition_job(
    job: RenderJob,
    target: JobStatus | str,
    *,
    error_message: str | None = None,
) -> RenderJob:
    """Apply a validated state transition to a RenderJob instance."""
    next_status = validate_transition(
        job.status,
        target,
        job_id=str(job.id) if job.id else None,
    )
    job.status = next_status.value
    if error_message is not None:
        job.error_message = error_message
    return job
