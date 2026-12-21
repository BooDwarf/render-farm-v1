from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import AliasChoices, BaseModel, Field, field_validator

from app.schemas.payment import PixPaymentResponse


class CreateJobRequest(BaseModel):
    customer_email: str = Field(..., min_length=5, max_length=320)
    original_filename: str = Field(..., min_length=1, max_length=255)
    file_size_bytes: int = Field(..., gt=0)
    cf_turnstile_token: str | None = Field(
        default=None,
        validation_alias=AliasChoices("cf_turnstile_token", "turnstile_token"),
    )

    @field_validator("customer_email")
    @classmethod
    def validate_email_format(cls, value: str) -> str:
        email = value.strip().lower()
        if "@" not in email or "." not in email.split("@")[-1]:
            raise ValueError("Informe um endereço de e-mail válido.")
        return email


class PresignedUploadSchema(BaseModel):
    url: str
    method: str
    expires_in_seconds: int
    headers: dict[str, str]


class CreateJobResponse(BaseModel):
    job_id: UUID
    access_token: str
    status: str
    original_filename: str
    file_size_bytes: int
    upload: PresignedUploadSchema
    expires_at: datetime


class ConfirmUploadResponse(BaseModel):
    job_id: UUID
    status: str
    compression: str
    file_size_bytes: int


class InspectJobResponse(BaseModel):
    job_id: UUID
    status: str
    accepted: bool
    inspection: dict[str, Any]
    error_message: str | None = None


class StartPreviewResponse(BaseModel):
    job_id: UUID
    status: str
    sample_frames: list[int]
    provider_name: str
    provider_job_id: str


class JobFrameResponse(BaseModel):
    frame_number: int
    status: str
    is_sample: bool
    pure_render_sec: float | None = None
    watermarked_url: str | None = None


class JobDetailResponse(BaseModel):
    id: UUID
    status: str
    customer_email: str
    original_filename: str
    file_size_bytes: int
    inspection: dict[str, Any] | None = None
    frame_start: int | None = None
    frame_end: int | None = None
    sample_frames: list[int] | None = None
    pure_render_sec_per_frame: float | None = None
    estimated_total_gpu_sec: float | None = None
    quoted_price_cents: int | None = None
    max_budget_sec: float | None = None
    provider_name: str | None = None
    payment_method: str | None = None
    output_download_url: str | None = None
    error_message: str | None = None
    expires_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    frames: list[JobFrameResponse] = Field(default_factory=list)
    latest_payment: PixPaymentResponse | None = None
