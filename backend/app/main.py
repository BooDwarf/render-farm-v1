from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes.health import router as health_router
from app.api.routes.internal import router as internal_router
from app.api.routes.jobs import router as jobs_router
from app.api.routes.local_storage import router as local_storage_router
from app.api.routes.webhooks import router as webhooks_router
from app.core.config import get_settings
from app.core.exceptions import (
    DomainError,
    FileValidationError,
    InvalidStateTransitionError,
    JobNotFoundError,
    RateLimitExceededError,
    UnauthorizedJobAccessError,
)
from app.core.logging import configure_logging
from app.db.session import dispose_engine
from app.services.inspection_service import InspectionExecutionError


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    settings = get_settings()
    configure_logging(debug=settings.app_debug)
    settings.validate_runtime_security()
    yield
    await dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Mini Render Farm — Blender (Cycles) API",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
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

    @app.exception_handler(InvalidStateTransitionError)
    async def handle_invalid_transition(
        _request: Request, exc: InvalidStateTransitionError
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
    app.include_router(jobs_router, prefix="/api/v1")
    app.include_router(jobs_router, include_in_schema=False)
    app.include_router(webhooks_router)
    app.include_router(internal_router)
    app.include_router(local_storage_router)
    return app


app = create_app()
