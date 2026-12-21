import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.providers.inspect.base import InspectionProvider
from app.providers.storage.base import StorageProvider
from app.services.inspection_service import run_blender_inspection

InspectRunner = Callable[..., Awaitable[dict[str, Any]]]


class LocalInspectionProvider(InspectionProvider):
    """Runs Blender inspection in a sanitized local subprocess with concurrency & memory caps."""

    provider_name = "local"

    def __init__(
        self,
        settings: Settings,
        *,
        inspect_runner: InspectRunner = run_blender_inspection,
    ) -> None:
        self._settings = settings
        self._inspect_runner = inspect_runner

    async def inspect_blend(
        self,
        *,
        job_id: str,
        blend_key: str,
        storage: StorageProvider,
    ) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(prefix=f"rf_inspect_{job_id}_") as tmp_dir:
            local_blend = Path(tmp_dir) / "input.blend"
            await storage.download_to_path(blend_key, local_blend)
            return await self._inspect_runner(
                blender_executable=self._settings.blender_executable,
                blend_path=local_blend,
                timeout_seconds=self._settings.inspect_timeout_seconds,
                max_concurrency=self._settings.inspect_max_concurrency,
                memory_limit_mb=self._settings.inspect_memory_limit_mb,
            )
