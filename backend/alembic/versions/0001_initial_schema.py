"""Initial schema for render_jobs, job_frames, payments, and webhook_events.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-04 15:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONB_COMPAT = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "render_jobs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("customer_email", sa.String(length=320), nullable=False),
        sa.Column("client_ip_hash", sa.String(length=64), nullable=True),
        sa.Column("access_token_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="CREATED"),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("file_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("r2_input_key", sa.String(length=512), nullable=True),
        sa.Column("r2_output_key", sa.String(length=512), nullable=True),
        sa.Column("inspection_json", JSONB_COMPAT, nullable=True),
        sa.Column("frame_start", sa.Integer(), nullable=True),
        sa.Column("frame_end", sa.Integer(), nullable=True),
        sa.Column("sample_frames_json", JSONB_COMPAT, nullable=True),
        sa.Column("pure_render_sec_per_frame", sa.Float(), nullable=True),
        sa.Column("estimated_total_gpu_sec", sa.Float(), nullable=True),
        sa.Column("quoted_price_cents", sa.Integer(), nullable=True),
        sa.Column("max_budget_sec", sa.Float(), nullable=True),
        sa.Column("provider_name", sa.String(length=64), nullable=True),
        sa.Column("provider_job_id", sa.String(length=255), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("preview_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_render_jobs")),
    )
    op.create_index(op.f("ix_render_jobs_customer_email"), "render_jobs", ["customer_email"])
    op.create_index(op.f("ix_render_jobs_client_ip_hash"), "render_jobs", ["client_ip_hash"])
    op.create_index(op.f("ix_render_jobs_status"), "render_jobs", ["status"])
    op.create_index(
        op.f("ix_render_jobs_preview_requested_at"), "render_jobs", ["preview_requested_at"]
    )
    op.create_index(op.f("ix_render_jobs_expires_at"), "render_jobs", ["expires_at"])

    op.create_table(
        "job_frames",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("job_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("frame_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="PENDING"),
        sa.Column("is_sample", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("r2_clean_key", sa.String(length=512), nullable=True),
        sa.Column("r2_watermarked_key", sa.String(length=512), nullable=True),
        sa.Column("pure_render_sec", sa.Float(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["render_jobs.id"],
            name=op.f("fk_job_frames_job_id_render_jobs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_frames")),
        sa.UniqueConstraint("job_id", "frame_number", name="uq_job_frames_job_id_frame_number"),
    )
    op.create_index(op.f("ix_job_frames_job_id"), "job_frames", ["job_id"])

    op.create_table(
        "payments",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("job_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("gateway", sa.String(length=64), nullable=False),
        sa.Column("external_payment_id", sa.String(length=255), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="PENDING"),
        sa.Column("pix_qr_code", sa.Text(), nullable=True),
        sa.Column("pix_copy_paste", sa.Text(), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["render_jobs.id"],
            name=op.f("fk_payments_job_id_render_jobs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payments")),
        sa.UniqueConstraint("external_payment_id", name=op.f("uq_payments_external_payment_id")),
    )
    op.create_index(op.f("ix_payments_job_id"), "payments", ["job_id"])

    op.create_table(
        "webhook_events",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("gateway", sa.String(length=64), nullable=False),
        sa.Column("provider_event_id", sa.String(length=255), nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "processed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_webhook_events")),
        sa.UniqueConstraint(
            "provider_event_id", name=op.f("uq_webhook_events_provider_event_id")
        ),
    )


def downgrade() -> None:
    op.drop_table("webhook_events")
    op.drop_index(op.f("ix_payments_job_id"), table_name="payments")
    op.drop_table("payments")
    op.drop_index(op.f("ix_job_frames_job_id"), table_name="job_frames")
    op.drop_table("job_frames")
    op.drop_index(op.f("ix_render_jobs_expires_at"), table_name="render_jobs")
    op.drop_index(op.f("ix_render_jobs_preview_requested_at"), table_name="render_jobs")
    op.drop_index(op.f("ix_render_jobs_status"), table_name="render_jobs")
    op.drop_index(op.f("ix_render_jobs_client_ip_hash"), table_name="render_jobs")
    op.drop_index(op.f("ix_render_jobs_customer_email"), table_name="render_jobs")
    op.drop_table("render_jobs")
