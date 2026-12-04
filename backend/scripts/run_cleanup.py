"""CLI script to purge expired RenderJob objects (>24h) and mark jobs EXPIRED.

Usage (PowerShell / Linux):
    python -m scripts.run_cleanup
"""

from __future__ import annotations

import asyncio
import logging

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import dispose_engine, get_session_factory
from app.providers.storage.local import LocalStorageProvider
from app.providers.storage.r2 import R2StorageProvider
from app.services.cleanup_service import CleanupService

logger = logging.getLogger("scripts.run_cleanup")


async def run_cleanup() -> None:
    settings = get_settings()
    configure_logging(debug=settings.app_debug)
    storage = (
        R2StorageProvider(settings)
        if settings.storage_provider == "r2"
        else LocalStorageProvider(settings)
    )

    session_factory = get_session_factory()
    try:
        async with session_factory() as session:
            service = CleanupService(session=session, storage=storage)
            result = await service.cleanup_expired_jobs()
            logger.info(
                "Cleanup finished: expired_jobs=%s deleted_objects=%s",
                result.expired_jobs_count,
                result.deleted_objects_count,
            )
    finally:
        await dispose_engine()


def main() -> None:
    asyncio.run(run_cleanup())


if __name__ == "__main__":
    main()
