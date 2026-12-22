class DomainError(Exception):
    """Base class for all domain-level errors."""


class InvalidStateTransitionError(DomainError):
    """Raised when attempting an illegal RenderJob state transition."""

    def __init__(self, current_status: str, target_status: str, job_id: str | None = None) -> None:
        self.current_status = current_status
        self.target_status = target_status
        self.job_id = job_id
        prefix = f"Job {job_id}: " if job_id else ""
        super().__init__(
            f"{prefix}Invalid state transition from '{current_status}' to '{target_status}'."
        )


class JobNotFoundError(DomainError):
    """Raised when a RenderJob does not exist."""


class UnauthorizedJobAccessError(DomainError):
    """Raised when an invalid or missing job access_token is supplied."""


class RateLimitExceededError(DomainError):
    """Raised when a user/IP exceeds the 24h preview limit."""


class FileValidationError(DomainError):
    """Raised when an uploaded .blend file fails validation."""


class InsufficientCreditsError(DomainError):
    """Raised when a user's credit balance cannot cover a job hold."""


class RenderCapacityError(DomainError):
    """Raised when the GPU budget cannot cover more work, before any money is taken."""


class AdminAdjustmentConflictError(DomainError):
    """Raised when an admin idempotency key is reused with different parameters."""
