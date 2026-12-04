from fastapi import APIRouter

from app.api.deps import SettingsDep

router = APIRouter(tags=["health"])


@router.get("/health")
async def health_check(settings: SettingsDep) -> dict[str, str]:
    return {
        "status": "ok",
        "environment": settings.app_env,
        "storage_provider": settings.storage_provider,
        "render_provider": settings.render_provider,
        "payment_gateway": settings.payment_gateway,
    }
