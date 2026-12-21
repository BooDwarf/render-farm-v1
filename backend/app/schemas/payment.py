from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class PixPaymentResponse(BaseModel):
    payment_id: UUID
    job_id: UUID
    gateway: str
    external_payment_id: str
    amount_cents: int
    status: str
    pix_qr_code: str | None = None
    pix_copy_paste: str | None = None
    paid_at: datetime | None = None
    created_at: datetime


class PaymentSyncResponse(BaseModel):
    job_id: UUID
    job_status: str
    payment_id: UUID
    payment_status: str
    dispatched: bool


class WebhookAckResponse(BaseModel):
    status: str
    provider_event_id: str | None = None
    dispatched: bool = False


class CleanupResponse(BaseModel):
    expired_jobs_count: int
    deleted_objects_count: int
    expired_job_ids: list[str]


class ReconcileResponse(BaseModel):
    synced_payments: int = 0
    synced_topups: int = 0
    retried_paid_dispatches: int = 0
    failed_stuck_jobs: int = 0
    refunded_payments: int = 0
    refunded_credit_jobs: int = 0
    cancelled_provider_jobs: int = 0
    actions: list[str] = Field(default_factory=list)
