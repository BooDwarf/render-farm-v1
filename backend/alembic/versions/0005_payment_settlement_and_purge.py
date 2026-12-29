"""Track payment settlement, storage purge, and demo sample scenes on render_jobs.

Revision ID: 0005_payment_settlement
Revises: 0004_credits_ledger_and_topups
Create Date: 2026-12-21 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0005_payment_settlement"
down_revision: str | Sequence[str] | None = "0004_credits_ledger_and_topups"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "render_jobs", sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "render_jobs", sa.Column("settled_payment_id", sa.Uuid(as_uuid=True), nullable=True)
    )
    op.add_column(
        "render_jobs", sa.Column("storage_purged_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "render_jobs", sa.Column("sample_scene_id", sa.String(length=64), nullable=True)
    )
    # Jobs expired by earlier versions already had their files deleted.
    op.execute("UPDATE render_jobs SET storage_purged_at = updated_at WHERE status = 'EXPIRED'")


def downgrade() -> None:
    op.drop_column("render_jobs", "sample_scene_id")
    op.drop_column("render_jobs", "storage_purged_at")
    op.drop_column("render_jobs", "settled_payment_id")
    op.drop_column("render_jobs", "paid_at")
