"""Add recovery_tokens table for secure single-use order recovery links.

Revision ID: 0002_recovery_tokens
Revises: 0001_initial_schema
Create Date: 2026-12-05 11:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002_recovery_tokens"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "recovery_tokens",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("job_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["render_jobs.id"],
            name=op.f("fk_recovery_tokens_job_id_render_jobs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recovery_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_recovery_tokens_token_hash")),
    )
    op.create_index(
        op.f("ix_recovery_tokens_token_hash"), "recovery_tokens", ["token_hash"], unique=True
    )
    op.create_index(op.f("ix_recovery_tokens_email"), "recovery_tokens", ["email"])
    op.create_index(op.f("ix_recovery_tokens_job_id"), "recovery_tokens", ["job_id"])
    op.create_index(op.f("ix_recovery_tokens_expires_at"), "recovery_tokens", ["expires_at"])


def downgrade() -> None:
    op.drop_index(op.f("ix_recovery_tokens_expires_at"), table_name="recovery_tokens")
    op.drop_index(op.f("ix_recovery_tokens_job_id"), table_name="recovery_tokens")
    op.drop_index(op.f("ix_recovery_tokens_email"), table_name="recovery_tokens")
    op.drop_index(op.f("ix_recovery_tokens_token_hash"), table_name="recovery_tokens")
    op.drop_table("recovery_tokens")
