import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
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


class PaymentMethod(StrEnum):
    PIX_DIRECT = "pix_direct"
    CREDITS = "credits"


class CreditLedgerEntryType(StrEnum):
    TOPUP_PIX = "TOPUP_PIX"
    TOPUP_CARD = "TOPUP_CARD"
    JOB_HOLD = "JOB_HOLD"
    JOB_REFUND = "JOB_REFUND"
    JOB_PARTIAL_REFUND = "JOB_PARTIAL_REFUND"
    CHARGEBACK_REVERSAL = "CHARGEBACK_REVERSAL"
    ADMIN_ADJUSTMENT = "ADMIN_ADJUSTMENT"
    DEMO_GRANT = "DEMO_GRANT"


class CreditTopupStatus(StrEnum):
    PENDING = "PENDING"
    PAID = "PAID"
    EXPIRED = "EXPIRED"
    REFUNDED = "REFUNDED"
    FAILED = "FAILED"


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "credit_balance_centavos >= 0",
            name="ck_users_credit_balance_non_negative",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True, index=True)
    credit_balance_centavos: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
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
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    sessions: Mapped[list["UserSession"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    jobs: Mapped[list["RenderJob"]] = relationship(back_populates="user")


class AuthOtpCode(Base):
    __tablename__ = "auth_otp_codes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=5, server_default="5"
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class UserSession(Base):
    __tablename__ = "user_sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    session_token_hash: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, index=True
    )
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)
    ip_prefix: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="sessions")


class RenderJob(Base):
    __tablename__ = "render_jobs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    payment_method: Mapped[str | None] = mapped_column(String(32), nullable=True)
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

    # Set only for one-click demo orders; points to backend/demo/scenes/<id>.
    sample_scene_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Written once, in the same UPDATE that moves the job to PAID. paid_at never changes on
    # retries (unlike updated_at) and settled_payment_id names the one Pix charge that paid.
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    settled_payment_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    # NULL on an EXPIRED job means its files still have to be deleted from storage.
    storage_purged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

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

    user: Mapped["User | None"] = relationship(back_populates="jobs")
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


class RecoveryToken(Base):
    __tablename__ = "recovery_tokens"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    email: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("render_jobs.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class CreditTopup(Base):
    __tablename__ = "credit_topups"
    __table_args__ = (
        CheckConstraint("amount_centavos >= 1000", name="ck_credit_topups_min_amount"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    amount_centavos: Mapped[int] = mapped_column(BigInteger, nullable=False)
    gateway: Mapped[str] = mapped_column(String(64), nullable=False)
    payment_method: Mapped[str] = mapped_column(String(32), nullable=False, default="pix")
    external_payment_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True, unique=True
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=CreditTopupStatus.PENDING.value,
        index=True,
    )
    qr_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    qr_code_base64: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship()


class CreditLedgerEntry(Base):
    __tablename__ = "credit_ledger_entries"
    __table_args__ = (
        CheckConstraint("amount_centavos != 0", name="ck_credit_ledger_amount_nonzero"),
        Index(
            "uq_credit_ledger_job_hold",
            "job_id",
            unique=True,
            sqlite_where=text("entry_type = 'JOB_HOLD' AND job_id IS NOT NULL"),
            postgresql_where=text("entry_type = 'JOB_HOLD' AND job_id IS NOT NULL"),
        ),
        Index(
            "uq_credit_ledger_job_refund",
            "job_id",
            unique=True,
            sqlite_where=text(
                "entry_type IN ('JOB_REFUND', 'JOB_PARTIAL_REFUND') AND job_id IS NOT NULL"
            ),
            postgresql_where=text(
                "entry_type IN ('JOB_REFUND', 'JOB_PARTIAL_REFUND') AND job_id IS NOT NULL"
            ),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    entry_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    amount_centavos: Mapped[int] = mapped_column(BigInteger, nullable=False)
    balance_after_centavos: Mapped[int] = mapped_column(BigInteger, nullable=False)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("render_jobs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    topup_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("credit_topups.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )

    user: Mapped["User"] = relationship()
