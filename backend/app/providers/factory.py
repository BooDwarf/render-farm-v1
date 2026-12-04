"""Centralized provider factory driven by Settings (.env).

v1.0 scope invariants:
- Storage: LocalStorageProvider ("local") | R2StorageProvider ("r2")
- Render (1 GPU per job): LocalRenderProvider ("local") | ModalRenderProvider ("modal")
  (No RunPod/Vast, no multi-provider failover, no multi-GPU mode.)
- Payment: MockPixGateway ("mock") | MercadoPagoPixGateway ("mercadopago")
"""

from app.core.config import Settings
from app.core.exceptions import DomainError
from app.providers.payment.base import PaymentGateway
from app.providers.payment.mercadopago_pix import MercadoPagoPixGateway
from app.providers.payment.mock_pix import MockPixGateway
from app.providers.render.base import RenderProvider
from app.providers.render.local import LocalRenderProvider
from app.providers.render.modal_provider import ModalRenderProvider
from app.providers.storage.base import StorageProvider
from app.providers.storage.local import LocalStorageProvider
from app.providers.storage.r2 import R2StorageProvider

SUPPORTED_MODAL_GPUS = frozenset({"L4", "L40S"})


class ProviderConfigurationError(DomainError):
    """Raised when an unsupported provider or incomplete credentials are configured."""


def create_storage_provider(settings: Settings) -> StorageProvider:
    mode = str(settings.storage_provider).strip().lower()
    if mode == "local":
        return LocalStorageProvider(settings)
    if mode == "r2":
        missing: list[str] = []
        if not settings.r2_access_key_id:
            missing.append("R2_ACCESS_KEY_ID")
        if not settings.r2_secret_access_key:
            missing.append("R2_SECRET_ACCESS_KEY")
        if not settings.r2_bucket_name:
            missing.append("R2_BUCKET_NAME")
        if not settings.r2_endpoint_url and not settings.r2_account_id:
            missing.append("R2_ENDPOINT_URL ou R2_ACCOUNT_ID")
        if missing:
            raise ProviderConfigurationError(
                f"Configuração incompleta para STORAGE_PROVIDER=r2. Faltam: {', '.join(missing)}."
            )
        return R2StorageProvider(settings)

    raise ProviderConfigurationError(
        f"STORAGE_PROVIDER '{settings.storage_provider}' não suportado na v1.0. "
        "Use 'local' ou 'r2'."
    )


def create_render_provider(settings: Settings) -> RenderProvider:
    mode = str(settings.render_provider).strip().lower()
    if mode == "local":
        return LocalRenderProvider(settings)
    if mode == "modal":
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

    raise ProviderConfigurationError(
        f"RENDER_PROVIDER '{settings.render_provider}' não suportado na v1.0. "
        "Apenas 'local' e 'modal' são suportados."
    )


def create_payment_gateway(settings: Settings) -> PaymentGateway:
    mode = str(settings.payment_gateway).strip().lower()
    if mode == "mock":
        if settings.app_env == "production":
            raise ProviderConfigurationError(
                "PAYMENT_GATEWAY=mock não é permitido em produção. Configure 'mercadopago'."
            )
        return MockPixGateway(settings)
    if mode == "mercadopago":
        if not settings.mercadopago_access_token.strip():
            raise ProviderConfigurationError(
                "Configuração incompleta para PAYMENT_GATEWAY=mercadopago. "
                "Defina MERCADOPAGO_ACCESS_TOKEN no ambiente."
            )
        return MercadoPagoPixGateway(settings)

    raise ProviderConfigurationError(
        f"PAYMENT_GATEWAY '{settings.payment_gateway}' não suportado na v1.0. "
        "Use 'mock' ou 'mercadopago'."
    )
