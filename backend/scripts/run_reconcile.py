"""CLI script to reconcile stuck jobs, sync pending Pix payments, and issue automatic refunds.

Usage (PowerShell / Linux):
    python -m scripts.run_reconcile
"""

from __future__ import annotations

import asyncio
import logging

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import dispose_engine
from app.services.maintenance import reconcile_once

logger = logging.getLogger("scripts.run_reconcile")


async def run_reconcile() -> None:
    settings = get_settings()
    configure_logging(debug=settings.app_debug)
    try:
        res = await reconcile_once(settings)
        logger.info(
            "Reconciliation finished: synced=%s retried_paid=%s failed_stuck=%s "
            "refunded=%s cancelled=%s",
            res.synced_payments,
            res.retried_paid_dispatches,
            res.failed_stuck_jobs,
            res.refunded_payments,
            res.cancelled_provider_jobs,
        )
    finally:
        await dispose_engine()


def main() -> None:
    asyncio.run(run_reconcile())


if __name__ == "__main__":
    main()
