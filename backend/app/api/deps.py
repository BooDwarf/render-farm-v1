from typing import Annotated

from fastapi import Depends, Header, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_db_session
from app.providers.email.base import EmailProvider
from app.providers.factory import (
    create_email_provider,
    create_inspection_provider,
    create_payment_gateway,
    create_render_provider,
    create_storage_provider,
)
from app.providers.inspect.base import InspectionProvider
from app.providers.payment.base import PaymentGateway
from app.providers.render.base import RenderProvider
from app.providers.storage.base import StorageProvider
from app.services.auth_service import AuthService
from app.services.inspection_service import run_blender_inspection
from app.services.job_service import InspectRunner, JobService
from app.services.payment_service import PaymentService

DBSessionDep = Annotated[AsyncSession, Depends(get_db_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_storage_provider(settings: SettingsDep) -> StorageProvider:
    return create_storage_provider(settings)


def get_render_provider(settings: SettingsDep) -> RenderProvider:
    return create_render_provider(settings)


def get_inspection_provider(settings: SettingsDep) -> InspectionProvider:
    return create_inspection_provider(settings)


def get_payment_gateway(settings: SettingsDep) -> PaymentGateway:
    return create_payment_gateway(settings)


def get_email_provider(settings: SettingsDep) -> EmailProvider:
    return create_email_provider(settings)


def get_inspect_runner() -> InspectRunner:
    return run_blender_inspection


StorageDep = Annotated[StorageProvider, Depends(get_storage_provider)]
RenderProviderDep = Annotated[RenderProvider, Depends(get_render_provider)]
InspectionProviderDep = Annotated[InspectionProvider, Depends(get_inspection_provider)]
PaymentGatewayDep = Annotated[PaymentGateway, Depends(get_payment_gateway)]
EmailProviderDep = Annotated[EmailProvider, Depends(get_email_provider)]
InspectRunnerDep = Annotated[InspectRunner, Depends(get_inspect_runner)]


def get_job_service(
    session: DBSessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    render_provider: RenderProviderDep,
    inspection_provider: InspectionProviderDep,
    inspect_runner: InspectRunnerDep,
    email_provider: EmailProviderDep,
) -> JobService:
    # Preserve test override compatibility when a test overrides get_inspect_runner
    if inspect_runner is not run_blender_inspection:
        return JobService(
            session=session,
            storage=storage,
            settings=settings,
            render_provider=render_provider,
            inspect_runner=inspect_runner,
            email_provider=email_provider,
        )
    return JobService(
        session=session,
        storage=storage,
        settings=settings,
        render_provider=render_provider,
        inspection_provider=inspection_provider,
        email_provider=email_provider,
    )


JobServiceDep = Annotated[JobService, Depends(get_job_service)]


def get_payment_service(
    session: DBSessionDep,
    gateway: PaymentGatewayDep,
    job_service: JobServiceDep,
    settings: SettingsDep,
    email_provider: EmailProviderDep,
) -> PaymentService:
    return PaymentService(
        session=session,
        gateway=gateway,
        job_service=job_service,
        settings=settings,
        email_provider=email_provider,
    )


PaymentServiceDep = Annotated[PaymentService, Depends(get_payment_service)]


def get_job_access_token(
    x_job_token: Annotated[str | None, Header(alias="X-Job-Token")] = None,
    token: Annotated[str | None, Query()] = None,
) -> str | None:
    return x_job_token or token


JobAccessTokenDep = Annotated[str | None, Depends(get_job_access_token)]


def get_addon_api_key(
    x_renderfarm_addon_key: Annotated[str | None, Header(alias="X-RenderFarm-Addon-Key")] = None,
) -> str | None:
    value = (x_renderfarm_addon_key or "").strip()
    return value or None


AddonApiKeyDep = Annotated[str | None, Depends(get_addon_api_key)]


def require_email_enabled(settings: SettingsDep) -> None:
    if settings.is_demo:
        raise HTTPException(
            status_code=403,
            detail="A demonstração não envia e-mails. Use o botão de conta demo.",
        )
    if not settings.email_enabled:
        raise HTTPException(
            status_code=403,
            detail="Este site ainda não envia e-mails, então contas estão desativadas.",
        )


async def get_optional_current_user(
    request: Request,
    session: DBSessionDep,
    settings: SettingsDep,
    email_provider: EmailProviderDep,
) -> User | None:
    raw_cookie = request.cookies.get(settings.auth_session_cookie_name)
    if not raw_cookie:
        return None
    auth_service = AuthService(
        session=session,
        settings=settings,
        email_provider=email_provider,
    )
    return await auth_service.get_user_from_session_token(raw_cookie)


OptionalCurrentUserDep = Annotated[User | None, Depends(get_optional_current_user)]


async def get_current_user(user: OptionalCurrentUserDep) -> User:
    if user is None:
        raise HTTPException(status_code=401, detail="Autenticação necessária.")
    return user


CurrentUserDep = Annotated[User, Depends(get_current_user)]


async def get_current_admin(
    request: Request, user: OptionalCurrentUserDep, settings: SettingsDep
) -> User:
    """Require an authenticated rf_session whose e-mail exactly matches ADMIN_EMAILS.

    In the demo any visitor may look at the panel (every account there is fictitious), but only
    with GET: actions stay reserved to ADMIN_EMAILS.
    """
    if user is None:
        raise HTTPException(status_code=404, detail="Operação administrativa não encontrada.")
    if settings.is_demo:
        if request.method == "GET":
            return user
        raise HTTPException(
            status_code=403, detail="Na demonstração o painel administrativo é somente leitura."
        )
    admin_emails = settings.admin_emails_set
    if not admin_emails or user.email.strip().lower() not in admin_emails:
        raise HTTPException(status_code=403, detail="Acesso administrativo negado.")
    return user


CurrentAdminDep = Annotated[User, Depends(get_current_admin)]
