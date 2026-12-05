from typing import Annotated

from fastapi import Depends, Header, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.session import get_db_session
from app.providers.factory import (
    create_inspection_provider,
    create_payment_gateway,
    create_render_provider,
    create_storage_provider,
)
from app.providers.inspect.base import InspectionProvider
from app.providers.payment.base import PaymentGateway
from app.providers.render.base import RenderProvider
from app.providers.storage.base import StorageProvider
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


def get_inspect_runner() -> InspectRunner:
    return run_blender_inspection


StorageDep = Annotated[StorageProvider, Depends(get_storage_provider)]
RenderProviderDep = Annotated[RenderProvider, Depends(get_render_provider)]
InspectionProviderDep = Annotated[InspectionProvider, Depends(get_inspection_provider)]
PaymentGatewayDep = Annotated[PaymentGateway, Depends(get_payment_gateway)]
InspectRunnerDep = Annotated[InspectRunner, Depends(get_inspect_runner)]


def get_job_service(
    session: DBSessionDep,
    storage: StorageDep,
    settings: SettingsDep,
    render_provider: RenderProviderDep,
    inspection_provider: InspectionProviderDep,
    inspect_runner: InspectRunnerDep,
) -> JobService:
    # Preserve test override compatibility when a test overrides get_inspect_runner
    if inspect_runner is not run_blender_inspection:
        return JobService(
            session=session,
            storage=storage,
            settings=settings,
            render_provider=render_provider,
            inspect_runner=inspect_runner,
        )
    return JobService(
        session=session,
        storage=storage,
        settings=settings,
        render_provider=render_provider,
        inspection_provider=inspection_provider,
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
