from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class CreditBalanceResponse(BaseModel):
    credit_balance_centavos: int
    enable_card_payments: bool = False
    min_topup_centavos: int = 1000
    max_topup_centavos: int = 200_000


class CreditLedgerItem(BaseModel):
    id: UUID
    entry_type: str
    amount_centavos: int
    balance_after_centavos: int
    job_id: UUID | None = None
    topup_id: UUID | None = None
    description: str | None = None
    created_at: datetime


class CreditLedgerPageResponse(BaseModel):
    items: list[CreditLedgerItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class CreatePixTopupRequest(BaseModel):
    amount_centavos: int = Field(..., ge=1000, le=200_000)


class CreditTopupResponse(BaseModel):
    id: UUID
    amount_centavos: int
    gateway: str
    payment_method: str
    external_payment_id: str | None = None
    status: str
    qr_code: str | None = None
    qr_code_base64: str | None = None
    expires_at: datetime | None = None
    created_at: datetime
    paid_at: datetime | None = None
    credit_balance_centavos: int


class PayWithCreditsResponse(BaseModel):
    job_id: UUID
    job_status: str
    payment_method: str
    debited_centavos: int
    balance_after_centavos: int
    dispatched: bool
