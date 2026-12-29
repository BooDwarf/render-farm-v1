"""Settings the website needs to describe itself correctly (limits, prices, demo mode)."""

from fastapi import APIRouter
from pydantic import BaseModel

from app.api.deps import SettingsDep

router = APIRouter(prefix="/api/v1", tags=["config"])


class PublicConfigResponse(BaseModel):
    demo: bool
    uploads_enabled: bool
    email_enabled: bool
    max_upload_size_bytes: int
    max_frames: int
    retention_hours: int
    pix_expiration_minutes: int
    gpu_second_price_brl: float
    fixed_overhead_sec: float
    min_price_centavos: int
    budget_cap_multiplier: float


@router.get("/config", response_model=PublicConfigResponse)
async def get_public_config(settings: SettingsDep) -> PublicConfigResponse:
    return PublicConfigResponse(
        demo=settings.is_demo,
        uploads_enabled=settings.uploads_enabled,
        email_enabled=settings.email_enabled,
        max_upload_size_bytes=settings.max_upload_size_bytes,
        max_frames=settings.max_frames,
        retention_hours=settings.job_expiration_hours,
        pix_expiration_minutes=settings.pix_expiration_minutes,
        gpu_second_price_brl=settings.gpu_second_price_brl,
        fixed_overhead_sec=settings.fixed_overhead_sec,
        min_price_centavos=settings.effective_min_job_cents,
        budget_cap_multiplier=settings.budget_cap_multiplier,
    )
