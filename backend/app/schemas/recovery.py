from datetime import datetime
from uuid import UUID

from pydantic import AliasChoices, BaseModel, Field, field_validator


class RecoveryRequestEmailPayload(BaseModel):
    email: str = Field(..., min_length=5, max_length=320)
    turnstile_token: str | None = Field(
        default=None,
        validation_alias=AliasChoices("turnstile_token", "cf_turnstile_token"),
    )

    @field_validator("email")
    @classmethod
    def validate_email_format(cls, value: str) -> str:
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


class RecoveryRequestEmailResponse(BaseModel):
    message: str


class RecoveryExchangePayload(BaseModel):
    code: str = Field(min_length=16, max_length=256)


class RecoveredJobItem(BaseModel):
    job_id: UUID
    filename: str
    status: str
    created_at: datetime
    expires_at: datetime | None
    access_token: str


class RecoveryExchangeResponse(BaseModel):
    email: str
    jobs: list[RecoveredJobItem]
