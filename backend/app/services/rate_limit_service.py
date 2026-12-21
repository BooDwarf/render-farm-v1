import logging
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import DomainError, RateLimitExceededError
from app.db.repositories import JobRepository

logger = logging.getLogger(__name__)

TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


async def verify_turnstile_token(
    *,
    token: str | None,
    remote_ip: str | None,
    settings: Settings,
    http_client: httpx.AsyncClient | None = None,
) -> None:
    """Verify Cloudflare Turnstile captcha token when TURNSTILE_SECRET_KEY is configured."""
    secret = settings.turnstile_secret_key.strip()
    if not secret:
        return
    if not token or not token.strip():
        raise DomainError(
            "Verificação anti-robô obrigatória. Recarregue a página e tente novamente."
        )

    form = {"secret": secret, "response": token.strip()}
    if remote_ip:
        form["remoteip"] = remote_ip

    try:
        if http_client is not None:
            resp = await http_client.post(TURNSTILE_VERIFY_URL, data=form, timeout=10.0)
        else:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(TURNSTILE_VERIFY_URL, data=form)
        data = resp.json()
    except Exception as exc:
        logger.warning("Turnstile verification request failed: %s", exc)
        raise DomainError(
            "Não foi possível validar a verificação anti-robô. Tente novamente."
        ) from exc

    if not data.get("success"):
        raise DomainError("Verificação anti-robô inválida ou expirada. Tente novamente.")


class PreviewRateLimitService:
    """Enforces per-email/IP preview caps, per-IP job-create caps, and global daily spend cap."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.jobs = JobRepository(session)
        self.settings = settings

    async def check_create_job_allowed(
        self,
        *,
        client_ip_hash: str | None,
        now: datetime | None = None,
    ) -> int:
        """Limit job creation requests per IP to prevent storage/DB spam."""
        max_creates = self.settings.job_create_rate_limit_max
        if not self.settings.is_rate_limit_active or not client_ip_hash or max_creates <= 0:
            return max_creates

        current_time = now or datetime.now(UTC)
        window_hours = self.settings.job_create_rate_limit_window_hours
        since = current_time - timedelta(hours=window_hours)
        recent = await self.jobs.count_recent_created_jobs(
            client_ip_hash=client_ip_hash,
            since=since,
        )
        if recent >= max_creates:
            raise RateLimitExceededError(
                f"Limite de {max_creates} envios a cada {window_hours} horas atingido "
                "para este endereço IP. Tente novamente mais tarde."
            )
        return max_creates - recent

    async def check_allowed(
        self,
        *,
        customer_email: str,
        client_ip_hash: str | None,
        now: datetime | None = None,
    ) -> int:
        """Raise RateLimitExceededError if per-user or global daily preview quota is reached."""
        max_previews = self.settings.preview_rate_limit_max
        if not self.settings.is_rate_limit_active:
            return max_previews

        current_time = now or datetime.now(UTC)

        # Global daily free-preview spend guard
        global_cap = self.settings.daily_global_preview_limit
        if global_cap > 0:
            global_since = current_time - timedelta(hours=24)
            global_count = await self.jobs.count_daily_global_previews(since=global_since)
            if global_count >= global_cap:
                raise RateLimitExceededError(
                    "Limite diário global de prévias gratuitas atingido no momento. "
                    "Tente novamente em breve."
                )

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
