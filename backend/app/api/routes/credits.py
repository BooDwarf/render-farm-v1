"""Authenticated credits wallet, append-only ledger, and Pix topup routes."""

from __future__ import annotations

import logging
import math
from uuid import UUID

from fastapi import APIRouter, Query

from app.api.deps import (
    CurrentUserDep,
    DBSessionDep,
    EmailProviderDep,
    JobServiceDep,
    PaymentGatewayDep,
    SettingsDep,
)
from app.db.repositories import CreditLedgerRepository
from app.schemas.credits import (
    CreatePixTopupRequest,
    CreditBalanceResponse,
    CreditLedgerItem,
    CreditLedgerPageResponse,
    CreditTopupResponse,
)
from app.services.credit_service import CreditService, should_auto_poll_topup

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/credits", tags=["credits"])


def _build_credit_service(
    *,
    session: DBSessionDep,
    settings: SettingsDep,
    gateway: PaymentGatewayDep,
    job_service: JobServiceDep,
    email_provider: EmailProviderDep,
) -> CreditService:
    return CreditService(
        session=session,
        settings=settings,
        gateway=gateway,
        job_service=job_service,
        email_provider=email_provider,
    )


def _topup_to_response(topup, balance_centavos: int) -> CreditTopupResponse:
    return CreditTopupResponse(
        id=topup.id,
        amount_centavos=int(topup.amount_centavos),
        gateway=topup.gateway,
        payment_method=topup.payment_method,
        external_payment_id=topup.external_payment_id,
        status=topup.status,
        qr_code=topup.qr_code,
        qr_code_base64=topup.qr_code_base64,
        expires_at=topup.expires_at,
        created_at=topup.created_at,
        paid_at=topup.paid_at,
        credit_balance_centavos=int(balance_centavos),
    )


@router.get("/balance", response_model=CreditBalanceResponse)
async def get_credit_balance(
    current_user: CurrentUserDep,
    settings: SettingsDep,
) -> CreditBalanceResponse:
    return CreditBalanceResponse(
        credit_balance_centavos=int(current_user.credit_balance_centavos),
        enable_card_payments=bool(settings.enable_card_payments),
        min_topup_centavos=int(settings.credit_topup_min_centavos),
        max_topup_centavos=int(settings.credit_topup_max_centavos),
    )


@router.get("/ledger", response_model=CreditLedgerPageResponse)
async def list_credit_ledger(
    current_user: CurrentUserDep,
    session: DBSessionDep,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
) -> CreditLedgerPageResponse:
    repo = CreditLedgerRepository(session)
    offset = (page - 1) * page_size
    entries, total = await repo.list_by_user(
        current_user.id,
        limit=page_size,
        offset=offset,
    )
    items = [
        CreditLedgerItem(
            id=entry.id,
            entry_type=entry.entry_type,
            amount_centavos=int(entry.amount_centavos),
            balance_after_centavos=int(entry.balance_after_centavos),
            job_id=entry.job_id,
            topup_id=entry.topup_id,
            description=entry.description,
            created_at=entry.created_at,
        )
        for entry in entries
    ]
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    return CreditLedgerPageResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


@router.post("/topups/pix", response_model=CreditTopupResponse, status_code=201)
async def create_pix_topup(
    payload: CreatePixTopupRequest,
    current_user: CurrentUserDep,
    session: DBSessionDep,
    settings: SettingsDep,
    gateway: PaymentGatewayDep,
    job_service: JobServiceDep,
    email_provider: EmailProviderDep,
) -> CreditTopupResponse:
    service = _build_credit_service(
        session=session,
        settings=settings,
        gateway=gateway,
        job_service=job_service,
        email_provider=email_provider,
    )
    topup = await service.create_pix_topup(
        user=current_user,
        amount_centavos=payload.amount_centavos,
    )
    return _topup_to_response(topup, int(current_user.credit_balance_centavos))


@router.get("/topups/{topup_id}", response_model=CreditTopupResponse)
async def get_credit_topup(
    topup_id: UUID,
    current_user: CurrentUserDep,
    session: DBSessionDep,
    settings: SettingsDep,
    gateway: PaymentGatewayDep,
    job_service: JobServiceDep,
    email_provider: EmailProviderDep,
) -> CreditTopupResponse:
    service = _build_credit_service(
        session=session,
        settings=settings,
        gateway=gateway,
        job_service=job_service,
        email_provider=email_provider,
    )
    topup = await service.get_user_topup(topup_id=topup_id, user=current_user)
    if should_auto_poll_topup(topup):
        try:
            sync_res = await service.sync_topup_internal(topup)
            return _topup_to_response(sync_res.topup, sync_res.balance_centavos)
        except Exception:
            logger.warning("Top-up %s could not be synced while polling", topup_id, exc_info=True)
    balance = await service.get_balance(current_user.id)
    return _topup_to_response(topup, balance)


@router.post("/topups/{topup_id}/sync", response_model=CreditTopupResponse)
async def sync_credit_topup(
    topup_id: UUID,
    current_user: CurrentUserDep,
    session: DBSessionDep,
    settings: SettingsDep,
    gateway: PaymentGatewayDep,
    job_service: JobServiceDep,
    email_provider: EmailProviderDep,
) -> CreditTopupResponse:
    service = _build_credit_service(
        session=session,
        settings=settings,
        gateway=gateway,
        job_service=job_service,
        email_provider=email_provider,
    )
    res = await service.sync_user_topup(topup_id=topup_id, user=current_user)
    return _topup_to_response(res.topup, res.balance_centavos)


@router.post("/topups/{topup_id}/mock-approve", response_model=CreditTopupResponse)
async def mock_approve_credit_topup(
    topup_id: UUID,
    current_user: CurrentUserDep,
    session: DBSessionDep,
    settings: SettingsDep,
    gateway: PaymentGatewayDep,
    job_service: JobServiceDep,
    email_provider: EmailProviderDep,
) -> CreditTopupResponse:
    """Dev-only endpoint (strictly blocked outside APP_ENV=development)."""
    service = _build_credit_service(
        session=session,
        settings=settings,
        gateway=gateway,
        job_service=job_service,
        email_provider=email_provider,
    )
    res = await service.mock_approve_topup_dev_only(topup_id=topup_id, user=current_user)
    return _topup_to_response(res.topup, res.balance_centavos)
