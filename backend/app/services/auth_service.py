"""Passwordless OTP authentication, session rotation, and anti-IDOR job claiming."""

from __future__ import annotations

import html
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import DomainError
from app.core.security import (
    extract_ip_prefix,
    generate_access_token,
    generate_otp_code,
    hash_client_ip,
    hash_otp_code,
    hash_token,
    verify_otp_hash,
    verify_token_hash,
)
from app.db.models import AuthOtpCode, User, UserSession
from app.db.repositories import (
    AuthOtpRepository,
    JobRepository,
    UserRepository,
    UserSessionRepository,
)
from app.providers.email.base import EmailProvider
from app.schemas.auth import ClaimJobInput
from app.services.email_notification_service import _render_html_shell
from app.services.recovery_service import RecoveryRateLimiter

logger = logging.getLogger(__name__)

GENERIC_OTP_REQUEST_MESSAGE = (
    "Enviamos um código de 6 dígitos para o seu e-mail. Ele vale por 10 minutos."
)


@dataclass(frozen=True, slots=True)
class VerifyOtpResult:
    user: User
    raw_session_token: str
    claimed_job_ids: list[UUID]
    rejected_claim_count: int


class AuthService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        email_provider: EmailProvider,
        rate_limiter: RecoveryRateLimiter | None = None,
    ) -> None:
        self.session = session
        self.settings = settings
        self.email_provider = email_provider
        self.rate_limiter = rate_limiter
        self.users = UserRepository(session)
        self.otps = AuthOtpRepository(session)
        self.sessions = UserSessionRepository(session)
        self.jobs = JobRepository(session)

    async def request_otp(
        self,
        *,
        email: str,
        client_ip: str | None = None,
    ) -> str:
        """Issue a fresh 6-digit OTP (10 min TTL, max 5 attempts) with rate limiting."""
        normalized_email = email.strip().lower()
        if self.rate_limiter is not None:
            email_key = hash_client_ip(normalized_email, self.settings.secret_key)
            ip_key = (
                hash_client_ip(client_ip, self.settings.secret_key)
                if client_ip
                else None
            )
            self.rate_limiter.check_and_record(email_key=email_key, ip_key=ip_key)

        now = datetime.now(UTC)
        ttl_minutes = max(1, int(self.settings.auth_otp_ttl_minutes))
        max_attempts = max(1, int(self.settings.auth_otp_max_attempts))

        await self.otps.invalidate_active_for_email(email=normalized_email, now=now)
        raw_code = generate_otp_code()
        otp_row = AuthOtpCode(
            email=normalized_email,
            code_hash=hash_otp_code(normalized_email, raw_code, self.settings.secret_key),
            attempts=0,
            max_attempts=max_attempts,
            expires_at=now + timedelta(minutes=ttl_minutes),
        )
        await self.otps.create(otp_row)
        await self.session.commit()

        frontend_url = self.settings.effective_frontend_base_url
        subject = f"{raw_code} é o seu código de acesso — RenderFarm"
        text_body = (
            f"Seu código de 6 dígitos para entrar no RenderFarm é:\n\n"
            f"  {raw_code}\n\n"
            f"Este código vale por {ttl_minutes} minutos e é de uso único.\n"
            "Se você não solicitou este acesso, basta ignorar esta mensagem."
        )
        html_body = _render_html_shell(
            title="Seu código de acesso",
            body_paragraphs=[
                f"Use o código abaixo para confirmar <code>{html.escape(normalized_email)}</code> "
                "e acessar o histórico dos seus pedidos no RenderFarm:",
                '<div style="margin:16px 0;padding:16px;background:#F6F5F3;'
                'border:1px solid #E3E0DB;border-radius:8px;text-align:center;'
                'font-family:ui-monospace,Menlo,monospace;font-size:28px;font-weight:700;'
                f'letter-spacing:0.22em;color:#1C1B19;">{raw_code}</div>',
                f"Este código vale por <strong>{ttl_minutes} minutos</strong> e expira após "
                f"{max_attempts} tentativas incorretas.",
            ],
            cta_label="Voltar ao RenderFarm",
            cta_url=f"{frontend_url}/conta/pedidos",
            footer_note=(
                "Se você não solicitou este código, pode ignorar este e-mail com segurança."
            ),
        )

        try:
            await self.email_provider.send_email(
                to_email=normalized_email,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
            )
        except Exception as exc:
            # Without the code nobody can log in, so say it failed instead of "check your inbox".
            logger.exception("Failed sending OTP email")
            raise DomainError(
                "Não foi possível enviar o código agora. Tente novamente em alguns minutos."
            ) from exc

        return GENERIC_OTP_REQUEST_MESSAGE

    async def open_session(
        self,
        user: User,
        raw_session_token: str,
        *,
        now: datetime,
        user_agent: str | None,
        client_ip: str | None,
    ) -> None:
        session_ttl_days = max(1, int(self.settings.auth_session_ttl_days))
        await self.sessions.create(
            UserSession(
                user_id=user.id,
                session_token_hash=hash_token(raw_session_token),
                user_agent=(user_agent or "")[:512] or None,
                ip_prefix=extract_ip_prefix(client_ip),
                expires_at=now + timedelta(days=session_ttl_days),
            )
        )

    async def verify_otp(
        self,
        *,
        email: str,
        code: str,
        claim_jobs: list[ClaimJobInput] | None = None,
        previous_session_token: str | None = None,
        user_agent: str | None = None,
        client_ip: str | None = None,
    ) -> VerifyOtpResult:
        """Verify 6-digit OTP, rotate session, and safely claim eligible guest jobs."""
        normalized_email = email.strip().lower()
        now = datetime.now(UTC)

        otp = await self.otps.get_latest_active_for_email(email=normalized_email, now=now)
        if otp is None:
            raise DomainError("Código inválido ou expirado. Solicite um novo código.")

        if int(otp.attempts) >= int(otp.max_attempts):
            await self.otps.invalidate_active_for_email(email=normalized_email, now=now)
            await self.session.commit()
            raise DomainError("Número máximo de tentativas excedido. Solicite um novo código.")

        if not verify_otp_hash(normalized_email, code, otp.code_hash, self.settings.secret_key):
            updated = await self.otps.record_failed_attempt(otp_id=otp.id, now=now)
            await self.session.commit()
            if updated is not None and int(updated.attempts) >= int(updated.max_attempts):
                raise DomainError(
                    "Código bloqueado após 5 tentativas incorretas. Solicite um novo código."
                )
            raise DomainError(
                "Código inválido ou expirado. Confira os 6 dígitos e tente novamente."
            )

        consumed = await self.otps.consume_atomic(otp_id=otp.id, now=now)
        if not consumed:
            await self.session.rollback()
            raise DomainError("Código já utilizado ou expirado. Solicite um novo código.")

        # Anti-session-fixation: revoke any pre-existing session cookie before issuing a new one
        if previous_session_token:
            await self.sessions.revoke_by_token_hash(
                token_hash=hash_token(previous_session_token),
                now=now,
            )

        user = await self.users.get_or_create_by_email(normalized_email, now=now)

        raw_session_token = generate_access_token()
        await self.open_session(
            user, raw_session_token, now=now, user_agent=user_agent, client_ip=client_ip
        )

        # Anti-IDOR claim:
        # 1) Unclaimed jobs matching the verified email
        claimed_ids: list[UUID] = list(
            await self.jobs.claim_unowned_jobs_by_email(
                email=normalized_email,
                user_id=user.id,
            )
        )
        claimed_set = set(claimed_ids)
        rejected_count = 0

        # 2) Explicit claim_jobs entries ONLY when unowned AND carrying a valid access_token
        for item in claim_jobs or []:
            if item.job_id in claimed_set:
                continue
            job = await self.jobs.get_by_id(item.job_id)
            if job is None:
                rejected_count += 1
                continue
            if job.user_id == user.id:
                claimed_ids.append(job.id)
                claimed_set.add(job.id)
                continue
            if job.user_id is not None:
                # Belongs to a different account — strictly forbidden (anti-IDOR)
                rejected_count += 1
                continue
            if not verify_token_hash(item.access_token, job.access_token_hash):
                # Invalid access_token — strictly rejected (anti-IDOR)
                rejected_count += 1
                continue
            job.user_id = user.id
            claimed_ids.append(job.id)
            claimed_set.add(job.id)

        await self.session.commit()
        return VerifyOtpResult(
            user=user,
            raw_session_token=raw_session_token,
            claimed_job_ids=claimed_ids,
            rejected_claim_count=rejected_count,
        )

    async def get_user_from_session_token(self, raw_session_token: str | None) -> User | None:
        if not raw_session_token or not raw_session_token.strip():
            return None
        now = datetime.now(UTC)
        session_row = await self.sessions.get_active_by_token_hash(
            token_hash=hash_token(raw_session_token.strip()),
            now=now,
        )
        if session_row is None:
            return None
        return session_row.user

    async def logout(self, raw_session_token: str | None) -> None:
        if not raw_session_token or not raw_session_token.strip():
            return
        now = datetime.now(UTC)
        await self.sessions.revoke_by_token_hash(
            token_hash=hash_token(raw_session_token.strip()),
            now=now,
        )
        await self.session.commit()
