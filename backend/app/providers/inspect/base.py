from abc import ABC, abstractmethod
from typing import Any

from app.providers.storage.base import StorageProvider


class InspectionProvider(ABC):
    """Abstract interface for running Blender inspection locally or on an isolated CPU worker."""

    provider_name: str

    @abstractmethod
    async def inspect_blend(
        self,
        *,
        job_id: str,
        blend_key: str,
        storage: StorageProvider,
    ) -> dict[str, Any]:
        """Inspect a .blend file in storage and return the raw inspect.py JSON report."""
