import asyncio
import logging
from collections.abc import Callable
from typing import Any

from app.core.config import Settings
from app.core.exceptions import DomainError
from app.providers.render.base import RenderProvider, WorkerRenderPayload

logger = logging.getLogger(__name__)

_ALLOWED_PAYLOAD_FIELDS = frozenset(
    {
        "job_id",
        "mode",
        "blend_download_url",
        "blender_executable",
        "cycles_device",
        "effective_output_format",
        "is_still_image",
        "resolution_scale_factor",
        "timeout_seconds",
        "max_budget_sec",
        "callback_base_url",
        "callback_token",
        "frames",
        "output_zip_key",
        "output_zip_upload_url",
    }
)

_FORBIDDEN_SECRET_SUBSTRINGS = (
    "database_url",
    "secret_key",
    "r2_access_key",
    "r2_secret_access",
    "mercadopago_access",
    "mercadopago_webhook",
    "internal_cleanup_token",
)

ModalFunctionLoader = Callable[[str, str], Any]


def _default_modal_function_loader(app_name: str, function_name: str) -> Any:
    """Resolve a deployed Modal function without importing modal at module load time."""
    try:
        import modal  # type: ignore[import-not-found]
    except ImportError as exc:
        raise DomainError(
            "SDK do Modal não instalado neste ambiente. "
            "Instale com `pip install -e '.[cloud]'` para usar RENDER_PROVIDER=modal."
        ) from exc

    if hasattr(modal.Function, "from_name"):
        return modal.Function.from_name(app_name, function_name)
    return modal.Function.lookup(app_name, function_name)


def sanitize_modal_payload(
    payload: WorkerRenderPayload,
    *,
    linux_blender_bin: str = "/usr/local/bin/blender",
) -> dict[str, Any]:
    """Serialize WorkerRenderPayload into an allowlisted dict safe for remote GPU execution."""
    raw = payload.to_dict()
    sanitized = {k: v for k, v in raw.items() if k in _ALLOWED_PAYLOAD_FIELDS}
    # Never send Windows local paths to the Linux Modal container
    sanitized["blender_executable"] = linux_blender_bin

    for key in sanitized:
        lowered = key.lower()
        if any(bad in lowered for bad in _FORBIDDEN_SECRET_SUBSTRINGS):
            raise DomainError(f"Chave sensível bloqueada no payload do worker: {key}")

    return sanitized


class ModalRenderProvider(RenderProvider):
    """Serverless 1-GPU-per-job execution backend powered by Modal.com (L4 / L40S)."""

    provider_name = "modal"

    def __init__(
        self,
        settings: Settings,
        *,
        function_loader: ModalFunctionLoader = _default_modal_function_loader,
    ) -> None:
        self._app_name = settings.modal_app_name
        self._function_name = settings.modal_function_name
        self._gpu_type = settings.modal_gpu_type
        self._linux_blender_bin = settings.modal_blender_executable
        self._function_loader = function_loader

    def _spawn_sync(self, payload_dict: dict[str, Any]) -> str:
        remote_fn = self._function_loader(self._app_name, self._function_name)
        call = remote_fn.spawn(payload_dict)
        object_id = getattr(call, "object_id", None)
        if not object_id:
            raise DomainError("Modal.com não retornou um identificador de execução válido.")
        return str(object_id)

    async def submit_render(self, payload: WorkerRenderPayload) -> str:
        """Spawn the remote Modal GPU function asynchronously without blocking FastAPI."""
        payload_dict = sanitize_modal_payload(
            payload,
            linux_blender_bin=self._linux_blender_bin,
        )
        try:
            call_id = await asyncio.to_thread(self._spawn_sync, payload_dict)
        except DomainError:
            raise
        except Exception as exc:
            logger.exception(
                "Failed to spawn Modal function %s/%s for job %s",
                self._app_name,
                self._function_name,
                payload.job_id,
            )
            raise DomainError(
                "Falha ao despachar job de renderização para o worker GPU no Modal.com."
            ) from exc

        logger.info(
            "Spawned Modal GPU job call_id=%s for job %s (mode=%s, gpu=%s)",
            call_id,
            payload.job_id,
            payload.mode,
            self._gpu_type,
        )
        return call_id
