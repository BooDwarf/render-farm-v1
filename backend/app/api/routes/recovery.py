"""Order recovery API routes (email request + atomic single-use exchange)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.api.deps import DBSessionDep, EmailProviderDep, SettingsDep, require_email_enabled
from app.api.routes.jobs import extract_client_ip
from app.schemas.recovery import (
    RecoveryExchangePayload,
    RecoveryExchangeResponse,
    RecoveryRequestEmailPayload,
    RecoveryRequestEmailResponse,
)
from app.services.rate_limit_service import verify_turnstile_token
from app.services.recovery_service import RecoveryRateLimiter, RecoveryService

router = APIRouter(prefix="/api/v1/recovery", tags=["recovery"])


def _get_rate_limiter(request: Request, settings: SettingsDep) -> RecoveryRateLimiter:
    limiter: RecoveryRateLimiter | None = getattr(
        request.app.state, "recovery_rate_limiter", None
    )
    if limiter is None:
        limiter = RecoveryRateLimiter(
            max_requests=settings.recovery_rate_limit_max,
            window_seconds=max(60, settings.recovery_rate_limit_window_minutes * 60),
        )
        request.app.state.recovery_rate_limiter = limiter
    return limiter


@router.post(
    "/request-email",
    response_model=RecoveryRequestEmailResponse,
    dependencies=[Depends(require_email_enabled)],
)
async def request_recovery_email(
    payload: RecoveryRequestEmailPayload,
    request: Request,
    session: DBSessionDep,
    settings: SettingsDep,
    email_provider: EmailProviderDep,
) -> RecoveryRequestEmailResponse:
    client_ip = extract_client_ip(request, settings)
    await verify_turnstile_token(
        token=payload.turnstile_token,
        remote_ip=client_ip,
        settings=settings,
    )
    service = RecoveryService(
        session=session,
        settings=settings,
        email_provider=email_provider,
        rate_limiter=_get_rate_limiter(request, settings),
    )
    message = await service.request_recovery_email(
        email=str(payload.email),
        client_ip=client_ip,
    )
    return RecoveryRequestEmailResponse(message=message)


@router.post("/exchange", response_model=RecoveryExchangeResponse)
async def exchange_recovery_code(
    payload: RecoveryExchangePayload,
    request: Request,
    session: DBSessionDep,
    settings: SettingsDep,
    email_provider: EmailProviderDep,
) -> RecoveryExchangeResponse:
    service = RecoveryService(
        session=session,
        settings=settings,
        email_provider=email_provider,
        rate_limiter=_get_rate_limiter(request, settings),
    )
    email, jobs = await service.exchange_recovery_code(payload.code)
    return RecoveryExchangeResponse(email=email, jobs=jobs)
