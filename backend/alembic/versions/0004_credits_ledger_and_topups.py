"""Add credit_topups and append-only credit_ledger_entries tables with partial unique indexes.

Revision ID: 0004_credits_ledger_and_topups
Revises: 0003_accounts_and_sessions
Create Date: 2026-12-05 12:05:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004_credits_ledger_and_topups"
down_revision: str | Sequence[str] | None = "0003_accounts_and_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "credit_topups",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("amount_centavos", sa.BigInteger(), nullable=False),
        sa.Column("gateway", sa.String(length=64), nullable=False),
        sa.Column("payment_method", sa.String(length=32), nullable=False, server_default="pix"),
        sa.Column("external_payment_id", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="PENDING"),
        sa.Column("qr_code", sa.Text(), nullable=True),
        sa.Column("qr_code_base64", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("amount_centavos >= 1000", name="ck_credit_topups_min_amount"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_credit_topups_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_credit_topups")),
        sa.UniqueConstraint(
            "external_payment_id", name=op.f("uq_credit_topups_external_payment_id")
        ),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_credit_topups_idempotency_key")),
    )
    op.create_index(op.f("ix_credit_topups_user_id"), "credit_topups", ["user_id"])
    op.create_index(op.f("ix_credit_topups_status"), "credit_topups", ["status"])
    op.create_index(op.f("ix_credit_topups_created_at"), "credit_topups", ["created_at"])

    op.create_table(
        "credit_ledger_entries",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("entry_type", sa.String(length=32), nullable=False),
        sa.Column("amount_centavos", sa.BigInteger(), nullable=False),
        sa.Column("balance_after_centavos", sa.BigInteger(), nullable=False),
        sa.Column("job_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("topup_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("amount_centavos != 0", name="ck_credit_ledger_amount_nonzero"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_credit_ledger_entries_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["render_jobs.id"],
            name=op.f("fk_credit_ledger_entries_job_id_render_jobs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["topup_id"],
            ["credit_topups.id"],
            name=op.f("fk_credit_ledger_entries_topup_id_credit_topups"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_credit_ledger_entries")),
        sa.UniqueConstraint(
            "idempotency_key", name=op.f("uq_credit_ledger_entries_idempotency_key")
        ),
    )
    op.create_index(
        op.f("ix_credit_ledger_entries_user_id"), "credit_ledger_entries", ["user_id"]
    )
    op.create_index(
        op.f("ix_credit_ledger_entries_entry_type"), "credit_ledger_entries", ["entry_type"]
    )
    op.create_index(op.f("ix_credit_ledger_entries_job_id"), "credit_ledger_entries", ["job_id"])
    op.create_index(
        op.f("ix_credit_ledger_entries_topup_id"), "credit_ledger_entries", ["topup_id"]
    )
    op.create_index(
        op.f("ix_credit_ledger_entries_created_at"), "credit_ledger_entries", ["created_at"]
    )
    op.create_index(
        "uq_credit_ledger_job_hold",
        "credit_ledger_entries",
        ["job_id"],
        unique=True,
        sqlite_where=sa.text("entry_type = 'JOB_HOLD' AND job_id IS NOT NULL"),
        postgresql_where=sa.text("entry_type = 'JOB_HOLD' AND job_id IS NOT NULL"),
    )
    op.create_index(
        "uq_credit_ledger_job_refund",
        "credit_ledger_entries",
        ["job_id"],
        unique=True,
        sqlite_where=sa.text(
            "entry_type IN ('JOB_REFUND', 'JOB_PARTIAL_REFUND') AND job_id IS NOT NULL"
        ),
        postgresql_where=sa.text(
            "entry_type IN ('JOB_REFUND', 'JOB_PARTIAL_REFUND') AND job_id IS NOT NULL"
        ),
    )


def downgrade() -> None:
    op.drop_index("uq_credit_ledger_job_refund", table_name="credit_ledger_entries")
    op.drop_index("uq_credit_ledger_job_hold", table_name="credit_ledger_entries")
    op.drop_index(op.f("ix_credit_ledger_entries_created_at"), table_name="credit_ledger_entries")
    op.drop_index(op.f("ix_credit_ledger_entries_topup_id"), table_name="credit_ledger_entries")
    op.drop_index(op.f("ix_credit_ledger_entries_job_id"), table_name="credit_ledger_entries")
    op.drop_index(op.f("ix_credit_ledger_entries_entry_type"), table_name="credit_ledger_entries")
    op.drop_index(op.f("ix_credit_ledger_entries_user_id"), table_name="credit_ledger_entries")
    op.drop_table("credit_ledger_entries")

    op.drop_index(op.f("ix_credit_topups_created_at"), table_name="credit_topups")
    op.drop_index(op.f("ix_credit_topups_status"), table_name="credit_topups")
    op.drop_index(op.f("ix_credit_topups_user_id"), table_name="credit_topups")
    op.drop_table("credit_topups")
