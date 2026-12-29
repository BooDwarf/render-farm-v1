"""Public demo endpoints. They only exist when APP_ENV=demo."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse

from app.api.deps import (
    DBSessionDep,
    EmailProviderDep,
    OptionalCurrentUserDep,
    RenderProviderDep,
    SettingsDep,
    StorageDep,
)
from app.api.routes.jobs import extract_client_ip
from app.core.security import hash_client_ip
from app.demo.scenes import get_scene, list_scenes
from app.demo.service import DemoService
from app.schemas.demo import DemoJobResponse, DemoScene
from app.services.recovery_service import RecoveryRateLimiter


def require_demo(settings: SettingsDep) -> None:
    if not settings.is_demo:
        raise HTTPException(status_code=404, detail="Disponível apenas na demonstração.")


router = APIRouter(prefix="/api/v1/demo", tags=["demo"], dependencies=[Depends(require_demo)])


@router.get("/scenes", response_model=list[DemoScene])
async def get_scenes(settings: SettingsDep) -> list[DemoScene]:
    return [
        DemoScene(
            id=scene.id,
            title=scene.title,
            description=scene.description,
            filename=scene.filename,
            total_frames=scene.total_frames,
            resolution_x=int(scene.inspection["resolution_x"]),
            resolution_y=int(scene.inspection["resolution_y"]),
            samples=int(scene.inspection["samples"]),
            average_frame_seconds=round(sum(scene.seconds.values()) / scene.total_frames, 1),
        )
        for scene in list_scenes(settings)
    ]


@router.get("/scenes/{scene_id}/blend")
async def download_blend(scene_id: str, settings: SettingsDep) -> FileResponse:
    scene = get_scene(settings, scene_id)
    return FileResponse(
        scene.blend_path, filename=scene.filename, media_type="application/octet-stream"
    )


@router.post("/scenes/{scene_id}/order", response_model=DemoJobResponse, status_code=201)
async def order_scene(
    scene_id: str,
    request: Request,
    session: DBSessionDep,
    settings: SettingsDep,
    storage: StorageDep,
    render_provider: RenderProviderDep,
    email_provider: EmailProviderDep,
    current_user: OptionalCurrentUserDep,
) -> DemoJobResponse:
    service = DemoService(
        session=session,
        settings=settings,
        storage=storage,
        render_provider=render_provider,
        email_provider=email_provider,
    )
    job, access_token = await service.order_sample(
        scene_id, user=current_user, client_ip=extract_client_ip(request, settings)
    )
    return DemoJobResponse(
        job_id=job.id,
        access_token=access_token,
        original_filename=job.original_filename,
        status=job.status,
    )


@router.post("/session", status_code=204)
async def start_demo_session(
    request: Request,
    session: DBSessionDep,
    settings: SettingsDep,
    storage: StorageDep,
    render_provider: RenderProviderDep,
    email_provider: EmailProviderDep,
) -> Response:
    """Log the visitor into a brand new account with demo credits."""
    client_ip = extract_client_ip(request, settings)
    limiter: RecoveryRateLimiter = request.app.state.demo_session_rate_limiter
    ip_key = hash_client_ip(client_ip or "unknown", settings.secret_key)
    limiter.check_and_record(email_key=ip_key, ip_key=None)
    service = DemoService(
        session=session,
        settings=settings,
        storage=storage,
        render_provider=render_provider,
        email_provider=email_provider,
    )
    token = await service.create_visitor(
        user_agent=request.headers.get("user-agent"), client_ip=client_ip
    )
    response = Response(status_code=204)
    response.set_cookie(
        key=settings.auth_session_cookie_name,
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
        max_age=settings.auth_session_ttl_days * 86400,
    )
    return response
