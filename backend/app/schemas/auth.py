from datetime import datetime
from uuid import UUID

from pydantic import AliasChoices, BaseModel, Field, field_validator


def _normalize_and_validate_email(value: str) -> str:
    cleaned = value.strip().lower()
    parts = cleaned.split("@")
    if (
        len(parts) != 2
        or not parts[0]
        or not parts[1]
        or "." not in parts[1]
        or any(ch.isspace() for ch in cleaned)
    ):
        raise ValueError("Informe um endereço de e-mail válido.")
    return cleaned


class RequestOtpPayload(BaseModel):
    email: str = Field(..., min_length=5, max_length=320)
    turnstile_token: str | None = Field(
        default=None,
        validation_alias=AliasChoices("turnstile_token", "cf_turnstile_token"),
    )

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return _normalize_and_validate_email(value)


class RequestOtpResponse(BaseModel):
    message: str


class ClaimJobInput(BaseModel):
    job_id: UUID
    access_token: str = Field(..., min_length=8, max_length=256)


class VerifyOtpPayload(BaseModel):
    email: str = Field(..., min_length=5, max_length=320)
    code: str = Field(..., min_length=6, max_length=12)
    claim_jobs: list[ClaimJobInput] = Field(default_factory=list, max_length=20)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return _normalize_and_validate_email(value)

    @field_validator("code")
    @classmethod
    def validate_code(cls, value: str) -> str:
        digits = "".join(ch for ch in value.strip() if ch.isdigit())
        if len(digits) != 6:
            raise ValueError("Informe o código numérico de 6 dígitos.")
        return digits


class UserMeResponse(BaseModel):
    id: UUID
    email: str
    credit_balance_centavos: int
    created_at: datetime
    last_login_at: datetime | None = None


class VerifyOtpResponse(BaseModel):
    user: UserMeResponse
    claimed_job_ids: list[UUID] = Field(default_factory=list)
    rejected_claim_count: int = 0


class LogoutResponse(BaseModel):
    status: str = "ok"


class AccountJobItem(BaseModel):
    id: UUID
    original_filename: str
    status: str
    total_frames: int
    rendered_frames: int
    quoted_price_cents: int | None = None
    paid_amount_cents: int | None = None
    payment_method: str | None = None
    refunded_amount_cents: int | None = None
    refund_type: str | None = None
    files_available: bool
    had_delivered_output: bool
    output_download_url: str | None = None
    expires_at: datetime | None = None
    created_at: datetime


class AccountJobsPageResponse(BaseModel):
    items: list[AccountJobItem]
    total: int
    page: int
    page_size: int
    total_pages: int
