from fastapi import APIRouter, HTTPException, Request

from app.api.deps import (
    DBSessionDep,
    EmailProviderDep,
    JobServiceDep,
    PaymentGatewayDep,
    SettingsDep,
)
from app.providers.payment.base import PaymentGateway
from app.providers.payment.mercadopago_pix import MercadoPagoPixGateway
from app.providers.payment.mock_pix import MockPixGateway
from app.schemas.payment import WebhookAckResponse
from app.services.payment_service import PaymentService

router = APIRouter(tags=["webhooks"])


def _resolve_gateway_for_webhook(
    gateway_name: str,
    default_gateway: PaymentGateway,
    settings: SettingsDep,
) -> PaymentGateway:
    normalized = gateway_name.strip().lower()
    if normalized == default_gateway.gateway_name:
        return default_gateway
    if normalized == "mercadopago":
        return MercadoPagoPixGateway(settings)
    if normalized == "mock":
        if settings.app_env == "production":
            raise HTTPException(status_code=404, detail="Mock gateway disabled in production.")
        return MockPixGateway(settings)
    raise HTTPException(status_code=404, detail=f"Gateway '{gateway_name}' não suportado.")


async def _handle_webhook(
    *,
    gateway_name: str,
    request: Request,
    session: DBSessionDep,
    default_gateway: PaymentGatewayDep,
    job_service: JobServiceDep,
    settings: SettingsDep,
    email_provider: EmailProviderDep,
) -> WebhookAckResponse:
    gateway = _resolve_gateway_for_webhook(gateway_name, default_gateway, settings)
    payment_service = PaymentService(
        session=session,
        gateway=gateway,
        job_service=job_service,
        settings=settings,
        email_provider=email_provider,
    )
    raw_body = await request.body()
    result = await payment_service.process_webhook(
        headers=dict(request.headers),
        query_params=dict(request.query_params),
        raw_body=raw_body,
    )
    if result.status == "payment_not_found_retry":
        raise HTTPException(
            status_code=503,
            detail="Payment not yet persisted locally; please retry webhook delivery.",
        )
    return WebhookAckResponse(
        status=result.status,
        provider_event_id=result.provider_event_id,
        dispatched=result.dispatched,
    )


@router.post("/api/v1/webhooks/mercadopago", response_model=WebhookAckResponse)
async def mercadopago_webhook(
    request: Request,
    session: DBSessionDep,
    default_gateway: PaymentGatewayDep,
    job_service: JobServiceDep,
    settings: SettingsDep,
    email_provider: EmailProviderDep,
) -> WebhookAckResponse:
    return await _handle_webhook(
        gateway_name="mercadopago",
        request=request,
        session=session,
        default_gateway=default_gateway,
        job_service=job_service,
        settings=settings,
        email_provider=email_provider,
    )


@router.post("/api/v1/webhooks/pix/{gateway}", response_model=WebhookAckResponse)
@router.post("/webhooks/pix/{gateway}", response_model=WebhookAckResponse, include_in_schema=False)
async def generic_pix_webhook(
    gateway: str,
    request: Request,
    session: DBSessionDep,
    default_gateway: PaymentGatewayDep,
    job_service: JobServiceDep,
    settings: SettingsDep,
    email_provider: EmailProviderDep,
) -> WebhookAckResponse:
    return await _handle_webhook(
        gateway_name=gateway,
        request=request,
        session=session,
        default_gateway=default_gateway,
        job_service=job_service,
        settings=settings,
        email_provider=email_provider,
    )
