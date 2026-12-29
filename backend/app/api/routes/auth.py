"""Passwordless OTP authentication routes (cookie rf_session HttpOnly/SameSite=Lax)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from app.api.deps import (
    CurrentUserDep,
    DBSessionDep,
    EmailProviderDep,
    SettingsDep,
    require_email_enabled,
)
from app.api.routes.jobs import extract_client_ip
from app.schemas.auth import (
    LogoutResponse,
    RequestOtpPayload,
    RequestOtpResponse,
    UserMeResponse,
    VerifyOtpPayload,
    VerifyOtpResponse,
)
from app.services.auth_service import AuthService
from app.services.rate_limit_service import verify_turnstile_token
from app.services.recovery_service import RecoveryRateLimiter

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _get_otp_rate_limiter(request: Request, settings: SettingsDep) -> RecoveryRateLimiter:
    limiter: RecoveryRateLimiter | None = getattr(request.app.state, "otp_rate_limiter", None)
    if limiter is None:
        limiter = RecoveryRateLimiter(
            max_requests=settings.auth_otp_rate_limit_max,
            window_seconds=max(60, settings.auth_otp_rate_limit_window_minutes * 60),
        )
        request.app.state.otp_rate_limiter = limiter
    return limiter


@router.post(
    "/request-otp",
    response_model=RequestOtpResponse,
    dependencies=[Depends(require_email_enabled)],
)
async def request_otp(
    payload: RequestOtpPayload,
    request: Request,
    session: DBSessionDep,
    settings: SettingsDep,
    email_provider: EmailProviderDep,
) -> RequestOtpResponse:
    client_ip = extract_client_ip(request, settings)
    await verify_turnstile_token(
        token=payload.turnstile_token,
        remote_ip=client_ip,
        settings=settings,
    )
    service = AuthService(
        session=session,
        settings=settings,
        email_provider=email_provider,
        rate_limiter=_get_otp_rate_limiter(request, settings),
    )
    message = await service.request_otp(email=payload.email, client_ip=client_ip)
    return RequestOtpResponse(message=message)


@router.post("/verify-otp", response_model=VerifyOtpResponse)
async def verify_otp(
    payload: VerifyOtpPayload,
    request: Request,
    response: Response,
    session: DBSessionDep,
    settings: SettingsDep,
    email_provider: EmailProviderDep,
) -> VerifyOtpResponse:
    service = AuthService(
        session=session,
        settings=settings,
        email_provider=email_provider,
    )
    previous_cookie = request.cookies.get(settings.auth_session_cookie_name)
    result = await service.verify_otp(
        email=payload.email,
        code=payload.code,
        claim_jobs=payload.claim_jobs,
        previous_session_token=previous_cookie,
        user_agent=request.headers.get("user-agent"),
        client_ip=extract_client_ip(request, settings),
    )

    response.set_cookie(
        key=settings.auth_session_cookie_name,
        value=result.raw_session_token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
        max_age=max(1, int(settings.auth_session_ttl_days)) * 86400,
    )
    return VerifyOtpResponse(
        user=UserMeResponse(
            id=result.user.id,
            email=result.user.email,
            credit_balance_centavos=int(result.user.credit_balance_centavos),
            created_at=result.user.created_at,
            last_login_at=result.user.last_login_at,
        ),
        claimed_job_ids=result.claimed_job_ids,
        rejected_claim_count=result.rejected_claim_count,
    )


@router.post("/logout", response_model=LogoutResponse)
async def logout(
    request: Request,
    response: Response,
    session: DBSessionDep,
    settings: SettingsDep,
    email_provider: EmailProviderDep,
) -> LogoutResponse:
    raw_cookie = request.cookies.get(settings.auth_session_cookie_name)
    if raw_cookie:
        service = AuthService(
            session=session,
            settings=settings,
            email_provider=email_provider,
        )
        await service.logout(raw_cookie)
    response.delete_cookie(
        key=settings.auth_session_cookie_name,
        path="/",
        samesite="lax",
    )
    return LogoutResponse(status="ok")


@router.get("/me", response_model=UserMeResponse)
async def get_me(current_user: CurrentUserDep) -> UserMeResponse:
    return UserMeResponse(
        id=current_user.id,
        email=current_user.email,
        credit_balance_centavos=int(current_user.credit_balance_centavos),
        created_at=current_user.created_at,
        last_login_at=current_user.last_login_at,
    )
