from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import RateLimitExceededError
from app.db.repositories import JobRepository


class PreviewRateLimitService:
    """Enforces max N preview renders per customer email OR IP hash within a sliding window."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.jobs = JobRepository(session)
        self.settings = settings

    async def check_allowed(
        self,
        *,
        customer_email: str,
        client_ip_hash: str | None,
        now: datetime | None = None,
    ) -> int:
        """Raise RateLimitExceededError if quota is reached; otherwise return remaining count."""
        max_previews = self.settings.preview_rate_limit_max
        if not self.settings.is_rate_limit_active:
            return max_previews

        current_time = now or datetime.now(UTC)
        window_hours = self.settings.preview_rate_limit_window_hours
        since = current_time - timedelta(hours=window_hours)

        recent_count = await self.jobs.count_recent_previews(
            customer_email=customer_email.strip().lower(),
            client_ip_hash=client_ip_hash,
            since=since,
        )
        if recent_count >= max_previews:
            raise RateLimitExceededError(
                f"Limite de {max_previews} prévias gratuitas a cada {window_hours} horas "
                "atingido para este e-mail ou endereço IP. Tente novamente mais tarde."
            )
        return max_previews - recent_count
