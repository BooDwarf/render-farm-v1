import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

# Native JSONB on PostgreSQL, standard JSON on SQLite for unit tests.
JSONB_COMPAT = JSON().with_variant(JSONB(), "postgresql")


class JobStatus(StrEnum):
    CREATED = "CREATED"
    UPLOADED = "UPLOADED"
    INSPECTING = "INSPECTING"
    INSPECTED = "INSPECTED"
    REJECTED = "REJECTED"
    PREVIEWING = "PREVIEWING"
    AWAITING_PAYMENT = "AWAITING_PAYMENT"
    PAID = "PAID"
    QUEUED = "QUEUED"
    RENDERING = "RENDERING"
    PACKAGING = "PACKAGING"
    DONE = "DONE"
    PAUSED_BUDGET_CAP = "PAUSED_BUDGET_CAP"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"


class FrameStatus(StrEnum):
    PENDING = "PENDING"
    RENDERED = "RENDERED"
    FAILED = "FAILED"


class PaymentStatus(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REFUNDED = "REFUNDED"
    EXPIRED = "EXPIRED"


class RenderJob(Base):
    __tablename__ = "render_jobs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    customer_email: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    client_ip_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    access_token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=JobStatus.CREATED.value,
        index=True,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)

    r2_input_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    r2_output_key: Mapped[str | None] = mapped_column(String(512), nullable=True)

    inspection_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB_COMPAT, nullable=True)
    frame_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    frame_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sample_frames_json: Mapped[list[int] | None] = mapped_column(JSONB_COMPAT, nullable=True)

    pure_render_sec_per_frame: Mapped[float | None] = mapped_column(Float, nullable=True)
    estimated_total_gpu_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    quoted_price_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_budget_sec: Mapped[float | None] = mapped_column(Float, nullable=True)

    provider_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    provider_job_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    preview_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    frames: Mapped[list["JobFrame"]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        order_by="JobFrame.frame_number",
    )
    payments: Mapped[list["Payment"]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        order_by="Payment.created_at",
    )


class JobFrame(Base):
    __tablename__ = "job_frames"
    __table_args__ = (
        UniqueConstraint("job_id", "frame_number", name="uq_job_frames_job_id_frame_number"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("render_jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    frame_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=FrameStatus.PENDING.value
    )
    is_sample: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    r2_clean_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    r2_watermarked_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    pure_render_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    job: Mapped["RenderJob"] = relationship(back_populates="frames")


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("render_jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    gateway: Mapped[str] = mapped_column(String(64), nullable=False)
    external_payment_id: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=PaymentStatus.PENDING.value
    )
    pix_qr_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    pix_copy_paste: Mapped[str | None] = mapped_column(Text, nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    job: Mapped["RenderJob"] = relationship(back_populates="payments")


class WebhookEvent(Base):
    __tablename__ = "webhook_events"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    gateway: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_event_id: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
