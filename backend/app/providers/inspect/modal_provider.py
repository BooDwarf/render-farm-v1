import asyncio
import logging
from typing import Any

from app.core.config import Settings
from app.providers.inspect.base import InspectionProvider
from app.providers.render.modal_provider import (
    ModalFunctionLoader,
    _default_modal_function_loader,
)
from app.providers.storage.base import StorageProvider
from app.services.inspection_service import InspectionExecutionError

logger = logging.getLogger(__name__)


class ModalInspectionProvider(InspectionProvider):
    """Runs .blend inspection inside an isolated cheap Modal CPU container (zero secrets)."""

    provider_name = "modal"

    def __init__(
        self,
        settings: Settings,
        *,
        function_loader: ModalFunctionLoader = _default_modal_function_loader,
    ) -> None:
        self._app_name = settings.modal_app_name
        self._function_name = settings.modal_inspect_function_name
        self._timeout = settings.inspect_timeout_seconds
        self._function_loader = function_loader

    def _remote_call_sync(self, payload: dict[str, Any]) -> dict[str, Any]:
        fn = self._function_loader(self._app_name, self._function_name)
        result = fn.remote(payload)
        if not isinstance(result, dict):
            raise InspectionExecutionError("Resposta inesperada da função de inspeção no Modal.")
        return result

    async def inspect_blend(
        self,
        *,
        job_id: str,
        blend_key: str,
        storage: StorageProvider,
    ) -> dict[str, Any]:
        ttl = max(300, self._timeout + 120)
        dl = await storage.generate_presigned_download_url(blend_key, expires_in_seconds=ttl)
        payload = {
            "job_id": job_id,
            "blend_download_url": dl.url,
            "timeout_seconds": self._timeout,
        }
        try:
            return await asyncio.to_thread(self._remote_call_sync, payload)
        except InspectionExecutionError:
            raise
        except Exception as exc:
            logger.exception("Modal CPU inspection failed for job %s", job_id)
            raise InspectionExecutionError(
                "Falha ao executar inspeção isolada no Modal."
            ) from exc
