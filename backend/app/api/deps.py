from typing import Annotated

from fastapi import Depends, Header, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.session import get_db_session
from app.providers.payment.base import PaymentGateway
from app.providers.payment.mercadopago_pix import MercadoPagoPixGateway
from app.providers.payment.mock_pix import MockPixGateway
from app.providers.render.base import RenderProvider
from app.providers.render.local import LocalRenderProvider
from app.providers.storage.base import StorageProvider
from app.providers.storage.local import LocalStorageProvider
from app.providers.storage.r2 import R2StorageProvider
from app.services.inspection_service import run_blender_inspection
from app.services.job_service import InspectRunner, JobService
from app.services.payment_service import PaymentService

DBSessionDep = Annotated[AsyncSession, Depends(get_db_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_storage_provider(settings: SettingsDep) -> StorageProvider:
    if settings.storage_provider == "r2":
        return R2StorageProvider(settings)
    return LocalStorageProvider(settings)


def get_render_provider(settings: SettingsDep) -> RenderProvider:
    # ModalProvider will be wired in Milestone 5
    return LocalRenderProvider(settings)


def get_payment_gateway(settings: SettingsDep) -> PaymentGateway:
    if settings.payment_gateway == "mercadopago":
        return MercadoPagoPixGateway(settings)
    return MockPixGateway(settings)


def get_inspect_runner() -> InspectRunner:
    return run_blender_inspection


StorageDep = Annotated[StorageProvider, Depends(get_storage_provider)]
RenderProviderDep = Annotated[RenderProvider, Depends(get_render_provider)]
PaymentGatewayDep = Annotated[PaymentGateway, Depends(get_payment_gateway)]
InspectRunnerDep = Annotated[InspectRunner, Depends(get_inspect_runner)]


def get_job_service(
    session: DBSessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    render_provider: RenderProviderDep,
    inspect_runner: InspectRunnerDep,
) -> JobService:
    return JobService(
        session=session,
        storage=storage,
        settings=settings,
        render_provider=render_provider,
        inspect_runner=inspect_runner,
    )


JobServiceDep = Annotated[JobService, Depends(get_job_service)]


def get_payment_service(
    session: DBSessionDep,
    gateway: PaymentGatewayDep,
    job_service: JobServiceDep,
    settings: SettingsDep,
) -> PaymentService:
    return PaymentService(
        session=session,
        gateway=gateway,
        job_service=job_service,
        settings=settings,
    )


PaymentServiceDep = Annotated[PaymentService, Depends(get_payment_service)]


def get_job_access_token(
    x_job_token: Annotated[str | None, Header(alias="X-Job-Token")] = None,
    token: Annotated[str | None, Query()] = None,
) -> str | None:
    return x_job_token or token


JobAccessTokenDep = Annotated[str | None, Depends(get_job_access_token)]
