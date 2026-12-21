"""Centralized provider factory driven by Settings (.env) and the pluggable provider registry.

- Storage: LocalStorageProvider ("local") | R2StorageProvider ("r2")
- Render: resolved via providers/render/registry.py ("local", "modal", "http", or custom)
- Inspection: LocalInspectionProvider | HttpInspectionProvider | ModalInspectionProvider
- Payment: MockPixGateway ("mock") | MercadoPagoPixGateway ("mercadopago")
- Email: DevEmailProvider ("dev") | ResendEmailProvider ("resend") | SMTPEmailProvider ("smtp")
"""

from app.core.config import Settings
from app.core.exceptions import DomainError
from app.providers.email.base import EmailProvider
from app.providers.email.dev_email import DevEmailProvider
from app.providers.email.resend_email import ResendEmailProvider
from app.providers.email.smtp_email import SMTPEmailProvider
from app.providers.inspect.base import InspectionProvider
from app.providers.inspect.http_provider import HttpInspectionProvider
from app.providers.inspect.local import LocalInspectionProvider
from app.providers.inspect.modal_provider import ModalInspectionProvider
from app.providers.payment.base import PaymentGateway
from app.providers.payment.mercadopago_pix import MercadoPagoPixGateway
from app.providers.payment.mock_pix import MockPixGateway
from app.providers.render.base import RenderProvider
from app.providers.render.registry import (
    SUPPORTED_MODAL_GPUS,
    get_render_provider_builder,
    list_registered_render_providers,
)
from app.providers.storage.base import StorageProvider
from app.providers.storage.local import LocalStorageProvider
from app.providers.storage.r2 import R2StorageProvider

__all__ = [
    "ProviderConfigurationError",
    "SUPPORTED_MODAL_GPUS",
    "create_storage_provider",
    "create_render_provider",
    "create_inspection_provider",
    "create_payment_gateway",
    "create_email_provider",
]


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
        f"STORAGE_PROVIDER '{settings.storage_provider}' não suportado. "
        "Use 'local' ou 'r2'."
    )


def create_render_provider(settings: Settings) -> RenderProvider:
    mode = str(settings.render_provider).strip().lower()
    builder = get_render_provider_builder(mode)
    if builder is None:
        supported = ", ".join(f"'{p}'" for p in list_registered_render_providers())
        raise ProviderConfigurationError(
            f"RENDER_PROVIDER '{settings.render_provider}' não suportado. "
            f"Provedores registrados: {supported}."
        )
    return builder(settings)


def create_inspection_provider(settings: Settings) -> InspectionProvider:
    mode = str(settings.inspection_provider).strip().lower()
    if mode == "local":
        return LocalInspectionProvider(settings)
    if mode == "http":
        url = (settings.http_inspect_url or settings.http_worker_url).strip()
        if not url:
            raise ProviderConfigurationError(
                "Configuração incompleta para INSPECTION_PROVIDER=http. "
                "Defina HTTP_INSPECT_URL ou HTTP_WORKER_URL."
            )
        return HttpInspectionProvider(settings)
    if mode == "modal":
        if not settings.modal_app_name.strip():
            raise ProviderConfigurationError(
                "Configuração incompleta para INSPECTION_PROVIDER=modal. Falta MODAL_APP_NAME."
            )
        return ModalInspectionProvider(settings)

    raise ProviderConfigurationError(
        f"INSPECTION_PROVIDER '{settings.inspection_provider}' não suportado. "
        "Use 'local', 'http' ou 'modal'."
    )


def create_payment_gateway(settings: Settings) -> PaymentGateway:
    mode = str(settings.payment_gateway).strip().lower()
    if mode == "mock":
        if settings.app_env in {"production", "staging"}:
            raise ProviderConfigurationError(
                "PAYMENT_GATEWAY=mock não é permitido em produção/staging. Configure 'mercadopago'."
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
        f"PAYMENT_GATEWAY '{settings.payment_gateway}' não suportado. "
        "Use 'mock' ou 'mercadopago'."
    )


def create_email_provider(settings: Settings) -> EmailProvider:
    mode = str(settings.email_provider).strip().lower()
    if mode == "dev":
        return DevEmailProvider(settings)
    if mode == "resend":
        if not settings.resend_api_key.strip():
            raise ProviderConfigurationError(
                "Configuração incompleta para EMAIL_PROVIDER=resend. "
                "Defina RESEND_API_KEY no ambiente."
            )
        return ResendEmailProvider(settings)
    if mode == "smtp":
        if not settings.smtp_host.strip():
            raise ProviderConfigurationError(
                "Configuração incompleta para EMAIL_PROVIDER=smtp. "
                "Defina SMTP_HOST no ambiente."
            )
        return SMTPEmailProvider(settings)

    raise ProviderConfigurationError(
        f"EMAIL_PROVIDER '{settings.email_provider}' não suportado. "
        "Use 'dev', 'resend' ou 'smtp'."
    )
