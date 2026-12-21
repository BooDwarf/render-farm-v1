"""Secure anti-enumeration order recovery service (Frente A.2)."""

from __future__ import annotations

import html
import logging
import threading
import time
from collections import deque
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import DomainError, RateLimitExceededError
from app.core.security import generate_access_token, hash_client_ip, hash_token
from app.db.models import JobStatus, RecoveryToken, RenderJob
from app.db.repositories import JobRepository, RecoveryTokenRepository
from app.providers.email.base import EmailProvider
from app.schemas.recovery import RecoveredJobItem
from app.services.email_notification_service import _render_html_shell

logger = logging.getLogger(__name__)

GENERIC_RECOVERY_RESPONSE_MESSAGE = (
    "Se houver pedidos ativos para este e-mail, enviamos um link de acesso."
)


class RecoveryRateLimiter:
    """Sliding-window rate limiter enforcing max requests per IP AND per email.

    Applied identically whether or not the email has active jobs so attackers cannot
    use 429 differences as an email enumeration oracle.
    """

    def __init__(self, *, max_requests: int = 3, window_seconds: int = 900) -> None:
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check_and_record(
        self,
        *,
        email_key: str,
        ip_key: str | None,
        now_monotonic: float | None = None,
    ) -> None:
        if self._max_requests <= 0:
            return
        now = time.monotonic() if now_monotonic is None else now_monotonic
        cutoff = now - self._window_seconds
        keys = [f"email:{email_key}"]
        if ip_key:
            keys.append(f"ip:{ip_key}")

        with self._lock:
            for key in keys:
                bucket = self._buckets.setdefault(key, deque())
                while bucket and bucket[0] <= cutoff:
                    bucket.popleft()
                if len(bucket) >= self._max_requests:
                    raise RateLimitExceededError(
                        "Muitas solicitações de recuperação em pouco tempo. "
                        "Aguarde alguns minutos e tente novamente."
                    )

            for key in keys:
                self._buckets[key].append(now)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


class RecoveryService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        email_provider: EmailProvider,
        rate_limiter: RecoveryRateLimiter,
    ) -> None:
        self.session = session
        self.settings = settings
        self.email_provider = email_provider
        self.rate_limiter = rate_limiter
        self.jobs = JobRepository(session)
        self.recovery_tokens = RecoveryTokenRepository(session)

    async def request_recovery_email(
        self,
        *,
        email: str,
        client_ip: str | None = None,
    ) -> str:
        """Send a 15-minute single-use recovery link if active jobs exist; always generic reply."""
        normalized_email = email.strip().lower()
        email_key = hash_client_ip(normalized_email, self.settings.secret_key)
        ip_key = (
            hash_client_ip(client_ip, self.settings.secret_key)
            if client_ip
            else None
        )
        self.rate_limiter.check_and_record(email_key=email_key, ip_key=ip_key)

        now = datetime.now(UTC)
        active_jobs = await self.jobs.list_active_jobs_by_email(
            normalized_email,
            now=now,
            limit=10,
        )
        if not active_jobs:
            logger.info("Recovery requested for email with no active jobs (anti-enumeration 200).")
            return GENERIC_RECOVERY_RESPONSE_MESSAGE

        raw_code = generate_access_token()
        ttl_minutes = max(1, int(self.settings.recovery_token_ttl_minutes))
        expires_at = now + timedelta(minutes=ttl_minutes)

        token_row = RecoveryToken(
            token_hash=hash_token(raw_code),
            email=normalized_email,
            job_id=None,
            expires_at=expires_at,
        )
        await self.recovery_tokens.create(token_row)
        await self.session.commit()

        recovery_url = f"{self.settings.effective_frontend_base_url}/recuperar#code={raw_code}"
        count = len(active_jobs)
        count_label = "1 pedido ativo" if count == 1 else f"{count} pedidos ativos"

        subject = "Seu link de acesso aos pedidos — RenderFarm"
        text_body = (
            f"Encontramos {count_label} vinculados ao e-mail {normalized_email}.\n\n"
            f"Use o link abaixo (válido por {ttl_minutes} minutos, uso único) para retomar "
            "o acompanhamento ou baixar seus quadros:\n"
            f"{recovery_url}\n\n"
            "Se você não solicitou este acesso, basta ignorar este e-mail."
        )
        html_body = _render_html_shell(
            title="Acesse seus pedidos ativos",
            body_paragraphs=[
                f"Encontramos <strong>{html.escape(count_label)}</strong> vinculados a "
                f"<code>{html.escape(normalized_email)}</code>.",
                f"Clique no botão abaixo para retomar seus pedidos neste navegador. "
                f"Este link é de uso único e vale por {ttl_minutes} minutos.",
            ],
            cta_label="Retomar meus pedidos",
            cta_url=recovery_url,
            footer_note=(
                "Arquivos enviados e quadros finais são removidos automaticamente "
                f"{self.settings.job_expiration_hours} horas "
                "após a conclusão do render. Se você não solicitou este acesso, "
                "ignore esta mensagem."
            ),
        )

        try:
            await self.email_provider.send_email(
                to_email=normalized_email,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
            )
        except Exception:
            logger.exception("Failed sending recovery email to %s", normalized_email)
        return GENERIC_RECOVERY_RESPONSE_MESSAGE

    async def exchange_recovery_code(self, code: str) -> tuple[str, list[RecoveredJobItem]]:
        """Atomically consume a single-use code and return active jobs with fresh tokens."""
        cleaned = code.strip()
        if not cleaned:
            raise DomainError("Código de recuperação ausente ou inválido.")

        now = datetime.now(UTC)
        consumed = await self.recovery_tokens.consume_atomic(
            token_hash=hash_token(cleaned),
            now=now,
        )
        if consumed is None:
            raise DomainError(
                "Este link de acesso é inválido, expirou ou já foi utilizado. "
                "Solicite um novo link por e-mail."
            )

        target_jobs: list[RenderJob] = []
        if consumed.job_id is not None:
            job = await self.jobs.get_by_id(consumed.job_id)
            if job is not None and _is_job_active(job, now):
                target_jobs = [job]

        if not target_jobs:
            target_jobs = await self.jobs.list_active_jobs_by_email(
                consumed.email,
                now=now,
                limit=10,
            )

        items: list[RecoveredJobItem] = []
        for job in target_jobs:
            fresh_token = generate_access_token()
            job.access_token_hash = hash_token(fresh_token)
            items.append(
                RecoveredJobItem(
                    job_id=job.id,
                    filename=job.original_filename,
                    status=job.status,
                    created_at=job.created_at,
                    expires_at=job.expires_at,
                    access_token=fresh_token,
                )
            )

        await self.session.commit()
        return consumed.email, items


def _is_job_active(job: RenderJob, now: datetime) -> bool:
    if job.status == JobStatus.EXPIRED.value:
        return False
    if job.expires_at is None:
        return True
    exp = (
        job.expires_at
        if job.expires_at.tzinfo is not None
        else job.expires_at.replace(tzinfo=UTC)
    )
    return exp > now
