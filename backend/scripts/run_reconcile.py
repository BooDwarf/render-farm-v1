"""CLI script to reconcile stuck jobs, sync pending Pix payments, and issue automatic refunds.

Usage (PowerShell / Linux):
    python -m scripts.run_reconcile
"""

from __future__ import annotations

import asyncio
import logging

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import dispose_engine, get_session_factory
from app.providers.factory import (
    create_inspection_provider,
    create_payment_gateway,
    create_render_provider,
    create_storage_provider,
)
from app.services.job_service import JobService
from app.services.payment_service import PaymentService
from app.services.reconcile_service import ReconcileService

logger = logging.getLogger("scripts.run_reconcile")


async def run_reconcile() -> None:
    settings = get_settings()
    configure_logging(debug=settings.app_debug)
    storage = create_storage_provider(settings)
    render_provider = create_render_provider(settings)
    inspection_provider = create_inspection_provider(settings)
    payment_gateway = create_payment_gateway(settings)

    session_factory = get_session_factory()
    try:
        async with session_factory() as session:
            job_service = JobService(
                session=session,
                storage=storage,
                settings=settings,
                render_provider=render_provider,
                inspection_provider=inspection_provider,
            )
            payment_service = PaymentService(
                session=session,
                gateway=payment_gateway,
                job_service=job_service,
                settings=settings,
            )
            service = ReconcileService(
                session=session,
                settings=settings,
                job_service=job_service,
                payment_service=payment_service,
                render_provider=render_provider,
                payment_gateway=payment_gateway,
            )
            res = await service.reconcile()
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
