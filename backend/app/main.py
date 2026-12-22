import asyncio
import contextlib
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes.account import router as account_router
from app.api.routes.admin import router as admin_router
from app.api.routes.auth import router as auth_router
from app.api.routes.credits import router as credits_router
from app.api.routes.demo import router as demo_router
from app.api.routes.dev import router as dev_router
from app.api.routes.health import router as health_router
from app.api.routes.internal import router as internal_router
from app.api.routes.jobs import router as jobs_router
from app.api.routes.local_storage import router as local_storage_router
from app.api.routes.public_config import router as public_config_router
from app.api.routes.recovery import router as recovery_router
from app.api.routes.webhooks import router as webhooks_router
from app.core.config import Settings, get_settings
from app.core.csrf import enforce_csrf_for_cookie_auth
from app.core.exceptions import (
    DomainError,
    FileValidationError,
    InsufficientCreditsError,
    InvalidStateTransitionError,
    JobNotFoundError,
    RateLimitExceededError,
    RenderCapacityError,
    UnauthorizedJobAccessError,
)
from app.core.logging import configure_logging
from app.core.security_headers import SecurityHeadersMiddleware
from app.db.session import dispose_engine
from app.services.inspection_service import InspectionExecutionError
from app.services.maintenance import maintenance_loop
from app.services.recovery_service import RecoveryRateLimiter
from app.web import mount_frontend


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    settings = get_settings()
    configure_logging(debug=settings.app_debug)
    settings.validate_runtime_security()
    maintenance = (
        asyncio.create_task(maintenance_loop(settings))
        if settings.maintenance_interval_seconds > 0
        else None
    )
    yield
    if maintenance is not None:
        maintenance.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await maintenance
    await dispose_engine()


def create_app(settings: Settings | None = None) -> FastAPI:
    active_settings = settings or get_settings()
    app = FastAPI(
        title="Mini Render Farm — Blender (Cycles) API",
        version="1.0.0",
        lifespan=lifespan,
        dependencies=[Depends(enforce_csrf_for_cookie_auth)],
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=active_settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(
        SecurityHeadersMiddleware,
        enable_hsts=(active_settings.app_env == "production"),
    )
    app.state.recovery_rate_limiter = RecoveryRateLimiter(
        max_requests=active_settings.recovery_rate_limit_max,
        window_seconds=max(60, active_settings.recovery_rate_limit_window_minutes * 60),
    )
    app.state.otp_rate_limiter = RecoveryRateLimiter(
        max_requests=active_settings.auth_otp_rate_limit_max,
        window_seconds=max(60, active_settings.auth_otp_rate_limit_window_minutes * 60),
    )

    app.state.demo_session_rate_limiter = RecoveryRateLimiter(
        max_requests=active_settings.demo_sessions_per_hour_per_ip,
        window_seconds=3600,
    )

    @app.exception_handler(JobNotFoundError)
    async def handle_not_found(_request: Request, exc: JobNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(UnauthorizedJobAccessError)
    async def handle_unauthorized(
        _request: Request, exc: UnauthorizedJobAccessError
    ) -> JSONResponse:
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.exception_handler(RateLimitExceededError)
    async def handle_rate_limit(_request: Request, exc: RateLimitExceededError) -> JSONResponse:
        return JSONResponse(status_code=429, content={"detail": str(exc)})

    @app.exception_handler(RenderCapacityError)
    async def handle_render_capacity(_request: Request, exc: RenderCapacityError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(InvalidStateTransitionError)
    async def handle_invalid_transition(
        _request: Request, exc: InvalidStateTransitionError
    ) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(InsufficientCreditsError)
    async def handle_insufficient_credits(
        _request: Request, exc: InsufficientCreditsError
    ) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(FileValidationError)
    async def handle_file_validation(_request: Request, exc: FileValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(InspectionExecutionError)
    async def handle_inspection_error(
        _request: Request, exc: InspectionExecutionError
    ) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(DomainError)
    async def handle_domain_error(_request: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(account_router)
    app.include_router(admin_router)
    app.include_router(credits_router)
    app.include_router(jobs_router, prefix="/api/v1")
    app.include_router(public_config_router)
    app.include_router(demo_router)
    app.include_router(recovery_router)
    app.include_router(dev_router)
    app.include_router(webhooks_router)
    app.include_router(internal_router)
    app.include_router(local_storage_router)
    if active_settings.serve_frontend:
        mount_frontend(app, Path(active_settings.frontend_dist_dir))
    else:
        # Old unversioned paths (/jobs/...). On the website /jobs/<id> is a page instead.
        app.include_router(jobs_router, include_in_schema=False)
    return app


app = create_app()
