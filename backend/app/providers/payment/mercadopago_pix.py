import hashlib
import hmac
import logging
from collections.abc import Mapping
from datetime import datetime
from typing import Any

import httpx

from app.core.config import Settings
from app.core.exceptions import DomainError
from app.db.models import PaymentStatus
from app.providers.payment.base import (
    ParsedWebhookEvent,
    PaymentGateway,
    PixChargeResult,
    PixStatusResult,
)

logger = logging.getLogger(__name__)

MERCADOPAGO_API_BASE = "https://api.mercadopago.com"


def map_mercadopago_status(mp_status: str | None) -> str:
    """Map Mercado Pago payment statuses to our domain PaymentStatus values."""
    normalized = (mp_status or "").strip().lower()
    if normalized == "approved":
        return PaymentStatus.APPROVED.value
    if normalized in {"refunded", "charged_back"}:
        return PaymentStatus.REFUNDED.value
    if normalized in {"cancelled", "rejected"}:
        return PaymentStatus.EXPIRED.value
    return PaymentStatus.PENDING.value


def build_mercadopago_manifest(
    *,
    data_id: str,
    request_id: str,
    ts: str,
) -> str:
    """Build official Mercado Pago x-signature HMAC manifest string."""
    parts: list[str] = []
    if data_id:
        parts.append(f"id:{data_id.lower()};")
    if request_id:
        parts.append(f"request-id:{request_id};")
    if ts:
        parts.append(f"ts:{ts};")
    return "".join(parts)


class MercadoPagoPixGateway(PaymentGateway):
    """Mercado Pago Pix Sandbox/Production implementation using async httpx."""

    gateway_name = "mercadopago"

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
        api_base_url: str = MERCADOPAGO_API_BASE,
    ) -> None:
        self._access_token = settings.mercadopago_access_token
        self._webhook_secret = settings.mercadopago_webhook_secret
        self._app_env = settings.app_env
        self._http_client = http_client
        self._api_base_url = api_base_url.rstrip("/")

    def _auth_headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        if not self._access_token:
            raise DomainError(
                "MERCADOPAGO_ACCESS_TOKEN não está configurado no ambiente."
            )
        headers = {
            "Authorization": f"Bearer {self._access_token}",
            "Content-Type": "application/json",
        }
        if idempotency_key:
            headers["X-Idempotency-Key"] = idempotency_key
        return headers

    async def create_pix_charge(
        self,
        *,
        job_id: str,
        amount_cents: int,
        payer_email: str,
        description: str,
        idempotency_key: str,
    ) -> PixChargeResult:
        body = {
            "transaction_amount": round(amount_cents / 100.0, 2),
            "description": description,
            "payment_method_id": "pix",
            "external_reference": job_id,
            "payer": {
                "email": payer_email,
            },
        }
        url = f"{self._api_base_url}/v1/payments"

        if self._http_client is not None:
            resp = await self._http_client.post(
                url,
                json=body,
                headers=self._auth_headers(idempotency_key=idempotency_key),
                timeout=20.0,
            )
        else:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    url,
                    json=body,
                    headers=self._auth_headers(idempotency_key=idempotency_key),
                )

        if resp.status_code >= 400:
            logger.error(
                "Mercado Pago create_pix_charge failed (%s): %s",
                resp.status_code,
                resp.text[:500],
            )
            raise DomainError(
                "Não foi possível gerar a cobrança Pix no Mercado Pago. Tente novamente."
            )

        data: dict[str, Any] = resp.json()
        poi = data.get("point_of_interaction") or {}
        tx_data = poi.get("transaction_data") or {}
        qr_code = str(tx_data.get("qr_code_base64") or tx_data.get("qr_code") or "")
        copy_paste = str(tx_data.get("qr_code") or "")

        return PixChargeResult(
            external_payment_id=str(data["id"]),
            status=map_mercadopago_status(data.get("status")),
            pix_qr_code=qr_code,
            pix_copy_paste=copy_paste,
            raw_payload=data,
        )

    async def get_payment_status(self, external_payment_id: str) -> PixStatusResult:
        url = f"{self._api_base_url}/v1/payments/{external_payment_id}"

        if self._http_client is not None:
            resp = await self._http_client.get(
                url,
                headers=self._auth_headers(),
                timeout=15.0,
            )
        else:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(url, headers=self._auth_headers())

        if resp.status_code >= 400:
            logger.error(
                "Mercado Pago get_payment_status(%s) failed (%s): %s",
                external_payment_id,
                resp.status_code,
                resp.text[:500],
            )
            raise DomainError("Não foi possível consultar o status do pagamento Pix no gateway.")

        data: dict[str, Any] = resp.json()
        mapped_status = map_mercadopago_status(data.get("status"))
        paid_at: datetime | None = None
        if data.get("date_approved"):
            try:
                paid_at = datetime.fromisoformat(
                    str(data["date_approved"]).replace("Z", "+00:00")
                )
            except ValueError:
                paid_at = None

        return PixStatusResult(
            external_payment_id=str(data.get("id", external_payment_id)),
            status=mapped_status,
            paid_at=paid_at,
            raw_payload=data,
        )

    def verify_webhook_signature(
        self,
        *,
        headers: Mapping[str, str],
        query_params: Mapping[str, str],
        raw_body: bytes,
    ) -> bool:
        """Verify Mercado Pago x-signature header (ts=...,v1=...) using HMAC-SHA256."""
        del raw_body
        if not self._webhook_secret:
            if self._app_env == "production":
                logger.error("MERCADOPAGO_WEBHOOK_SECRET is unset in production!")
                return False
            logger.warning("MERCADOPAGO_WEBHOOK_SECRET is empty; rejecting unsigned webhook.")
            return False

        lowered = {k.lower(): v for k, v in headers.items()}
        sig_header = lowered.get("x-signature", "")
        request_id = lowered.get("x-request-id", "")
        if not sig_header:
            return False

        parts: dict[str, str] = {}
        for item in sig_header.split(","):
            if "=" in item:
                key, val = item.split("=", 1)
                parts[key.strip().lower()] = val.strip()

        ts = parts.get("ts", "")
        v1 = parts.get("v1", "")
        if not ts or not v1:
            return False

        data_id = query_params.get("data.id") or query_params.get("id") or ""
        manifest = build_mercadopago_manifest(
            data_id=data_id,
            request_id=request_id,
            ts=ts,
        )
        expected = hmac.new(
            self._webhook_secret.encode("utf-8"),
            manifest.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(v1, expected)

    def parse_webhook_event(
        self,
        *,
        payload: dict[str, Any],
        query_params: Mapping[str, str],
    ) -> ParsedWebhookEvent | None:
        event_type = str(payload.get("type") or query_params.get("type") or "").lower()
        action = str(payload.get("action") or "payment.updated")
        if event_type and event_type != "payment":
            return None

        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        ext_id = data.get("id") or query_params.get("data.id") or query_params.get("id")
        if not ext_id:
            return None

        raw_event_id = payload.get("id")
        if raw_event_id is not None:
            provider_event_id = f"mp:{raw_event_id}:{action}"
        else:
            provider_event_id = f"mp:{ext_id}:{action}"

        return ParsedWebhookEvent(
            provider_event_id=provider_event_id,
            external_payment_id=str(ext_id),
            action=action,
        )
