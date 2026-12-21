from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class AdminOverviewResponse(BaseModel):
    jobs_by_status: dict[str, int]
    total_jobs: int
    pix_revenue_centavos: int
    credits_revenue_centavos: int
    total_revenue_centavos: int
    failed_jobs_count: int
    stuck_jobs_count: int
    total_user_credit_liability_centavos: int


class AdminJobItem(BaseModel):
    id: UUID
    user_id: UUID | None = None
    user_email: str
    original_filename: str
    status: str
    quoted_price_centavos: int | None = None
    estimated_gpu_seconds: float | None = None
    provider: str | None = None
    payment_method: str | None = None
    error_message: str | None = None
    is_stuck: bool = False
    created_at: datetime
    updated_at: datetime


class AdminJobsPageResponse(BaseModel):
    items: list[AdminJobItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class AdminCreditAdjustmentRequest(BaseModel):
    amount_centavos: int
    idempotency_key: str = Field(..., min_length=8, max_length=255)
    reason: str = Field(..., min_length=3, max_length=1000)


class AdminCreditAdjustmentResponse(BaseModel):
    ledger_entry_id: UUID
    user_id: UUID
    amount_centavos: int
    balance_after_centavos: int
    description: str | None = None
    idempotency_key: str
    created: bool
    created_at: datetime
