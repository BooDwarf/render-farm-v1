"""Builds the services for background upkeep and runs them once or on a timer.

scripts/run_reconcile.py and scripts/run_cleanup.py use the *_once functions from a cron job.
Small deployments set MAINTENANCE_INTERVAL_SECONDS and let the API process run the loop.
"""

from __future__ import annotations

import asyncio
import logging

from app.core.config import Settings
from app.db.session import get_session_factory
from app.providers.factory import (
    create_email_provider,
    create_inspection_provider,
    create_payment_gateway,
    create_render_provider,
    create_storage_provider,
)
from app.services.cleanup_service import CleanupResult, CleanupService
from app.services.job_service import JobService
from app.services.payment_service import PaymentService
from app.services.reconcile_service import ReconcileResult, ReconcileService

logger = logging.getLogger(__name__)


async def reconcile_once(settings: Settings) -> ReconcileResult:
    render_provider = create_render_provider(settings)
    payment_gateway = create_payment_gateway(settings)
    email_provider = create_email_provider(settings)
    async with get_session_factory()() as session:
        job_service = JobService(
            session=session,
            storage=create_storage_provider(settings),
            settings=settings,
            render_provider=render_provider,
            inspection_provider=create_inspection_provider(settings),
            email_provider=email_provider,
        )
        payment_service = PaymentService(
            session=session,
            gateway=payment_gateway,
            job_service=job_service,
            settings=settings,
            email_provider=email_provider,
        )
        return await ReconcileService(
            session=session,
            settings=settings,
            job_service=job_service,
            payment_service=payment_service,
            render_provider=render_provider,
            payment_gateway=payment_gateway,
            email_provider=email_provider,
        ).reconcile()


async def cleanup_once(settings: Settings) -> CleanupResult:
    async with get_session_factory()() as session:
        return await CleanupService(
            session=session, storage=create_storage_provider(settings)
        ).cleanup_expired_jobs()


async def maintenance_loop(settings: Settings) -> None:
    """Reconcile, then clean up, forever. Reconcile goes first so refunds precede deletion."""
    while True:
        await asyncio.sleep(settings.maintenance_interval_seconds)
        for task in (reconcile_once, cleanup_once):
            try:
                await task(settings)
            except Exception:
                logger.exception("Background task %s failed; will retry.", task.__name__)
