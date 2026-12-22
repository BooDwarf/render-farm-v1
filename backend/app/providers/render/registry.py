"""Pluggable RenderProvider registry so GPU backends can be swapped without vendor lock-in."""

from __future__ import annotations

from collections.abc import Callable

from app.core.config import Settings
from app.providers.render.base import RenderProvider
from app.providers.render.http_provider import HttpRenderProvider
from app.providers.render.local import LocalRenderProvider
from app.providers.render.modal_provider import ModalRenderProvider

RenderProviderBuilder = Callable[[Settings], RenderProvider]

SUPPORTED_MODAL_GPUS = frozenset({"L4", "L40S"})

_REGISTRY: dict[str, RenderProviderBuilder] = {}


def register_render_provider(name: str, builder: RenderProviderBuilder) -> None:
    """Register a render provider factory under a normalized lowercase name."""
    normalized = name.strip().lower()
    if not normalized:
        raise ValueError("Provider name cannot be empty.")
    _REGISTRY[normalized] = builder


def get_render_provider_builder(name: str) -> RenderProviderBuilder | None:
    return _REGISTRY.get(name.strip().lower())


def list_registered_render_providers() -> list[str]:
    return sorted(_REGISTRY.keys())


def _build_local(settings: Settings) -> RenderProvider:
    return LocalRenderProvider(settings)


def _build_modal(settings: Settings) -> RenderProvider:
    from app.providers.factory import ProviderConfigurationError

    missing: list[str] = []
    if not settings.modal_app_name.strip():
        missing.append("MODAL_APP_NAME")
    if not settings.modal_function_name.strip():
        missing.append("MODAL_FUNCTION_NAME")
    if missing:
        raise ProviderConfigurationError(
            f"Configuração incompleta para RENDER_PROVIDER=modal. Faltam: {', '.join(missing)}."
        )
    gpu = str(settings.modal_gpu_type).strip().upper()
    if gpu not in SUPPORTED_MODAL_GPUS:
        raise ProviderConfigurationError(
            f"MODAL_GPU_TYPE '{settings.modal_gpu_type}' inválido. Use 'L4' ou 'L40S'."
        )
    return ModalRenderProvider(settings)


def _build_http(settings: Settings) -> RenderProvider:
    from app.providers.factory import ProviderConfigurationError

    missing: list[str] = []
    if not settings.http_worker_url.strip():
        missing.append("HTTP_WORKER_URL")
    if not settings.http_worker_token.strip():
        missing.append("HTTP_WORKER_TOKEN")
    if missing:
        raise ProviderConfigurationError(
            f"Configuração incompleta para RENDER_PROVIDER=http. Faltam: {', '.join(missing)}."
        )
    return HttpRenderProvider(settings)


def _build_replay(settings: Settings) -> RenderProvider:
    from app.providers.render.replay import ReplayRenderProvider

    upload_mode = settings.demo_upload_render_provider.strip().lower()
    upload_builder = get_render_provider_builder(upload_mode) if upload_mode else None
    return ReplayRenderProvider(
        settings, upload_provider=upload_builder(settings) if upload_builder else None
    )


register_render_provider("local", _build_local)
register_render_provider("replay", _build_replay)
register_render_provider("modal", _build_modal)
register_render_provider("http", _build_http)
