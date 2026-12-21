import hashlib
import hmac
import json
import logging
import time
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app.core.config import Settings
from app.core.exceptions import DomainError
from app.db.models import PaymentStatus
from app.providers.payment.base import (
    ParsedWebhookEvent,
    PaymentGateway,
    PixChargeResult,
    PixRefundResult,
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


def _format_mp_datetime(dt: datetime) -> str:
    """Format an aware UTC datetime in Mercado Pago ISO-8601 millisecond format."""
    utc_dt = dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%S.000+00:00")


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
        self._pix_expiration_minutes = settings.pix_expiration_minutes
        self._timestamp_tolerance_sec = settings.webhook_timestamp_tolerance_seconds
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
        expires_at: datetime | None = None,
    ) -> PixChargeResult:
        effective_exp = expires_at or (
            datetime.now(UTC) + timedelta(minutes=max(5, self._pix_expiration_minutes))
        )
        body = {
            "transaction_amount": round(amount_cents / 100.0, 2),
            "description": description,
            "payment_method_id": "pix",
            "external_reference": job_id,
            "date_of_expiration": _format_mp_datetime(effective_exp),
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

    async def refund_payment(
        self,
        external_payment_id: str,
        *,
        amount_cents: int | None = None,
        idempotency_key: str | None = None,
    ) -> PixRefundResult:
        url = f"{self._api_base_url}/v1/payments/{external_payment_id}/refunds"
        body: dict[str, Any] = {}
        if amount_cents is not None and amount_cents > 0:
            body["amount"] = round(amount_cents / 100.0, 2)

        headers = self._auth_headers(
            idempotency_key=idempotency_key or f"refund-{external_payment_id}",
        )
        if self._http_client is not None:
            resp = await self._http_client.post(
                url,
                json=body if body else None,
                headers=headers,
                timeout=20.0,
            )
        else:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    url,
                    json=body if body else None,
                    headers=headers,
                )

        if resp.status_code >= 400:
            logger.error(
                "Mercado Pago refund_payment(%s) failed (%s): %s",
                external_payment_id,
                resp.status_code,
                resp.text[:500],
            )
            raise DomainError(
                "Não foi possível processar o estorno automático no Mercado Pago."
            )

        data: dict[str, Any] = resp.json()
        return PixRefundResult(
            external_payment_id=external_payment_id,
            refund_id=str(data.get("id", f"mp-refund-{external_payment_id}")),
            status=PaymentStatus.REFUNDED.value,
            raw_payload=data,
        )

    def verify_webhook_signature(
        self,
        *,
        headers: Mapping[str, str],
        query_params: Mapping[str, str],
        raw_body: bytes,
        now_ts: int | None = None,
    ) -> bool:
        """Verify Mercado Pago x-signature (ts=...,v1=...), timestamp tolerance & body binding."""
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

        # Reject replay attacks using stale/future timestamps outside tolerance window
        if self._timestamp_tolerance_sec > 0:
            try:
                ts_int = int(ts)
            except ValueError:
                return False
            # Support both seconds and millisecond timestamps (MP sometimes sends ms)
            if ts_int > 10_000_000_000:
                ts_int //= 1000
            current_ts = int(time.time()) if now_ts is None else now_ts
            if abs(current_ts - ts_int) > self._timestamp_tolerance_sec:
                logger.warning(
                    "Rejected Mercado Pago webhook with stale timestamp ts=%s (now=%s)",
                    ts,
                    current_ts,
                )
                return False

        data_id = query_params.get("data.id") or query_params.get("id") or ""
        if not data_id:
            return False

        # Ensure unsigned JSON body data.id matches the signed query data.id
        if raw_body:
            try:
                parsed = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return False
            if isinstance(parsed, dict):
                body_data = parsed.get("data")
                if (
                    isinstance(body_data, dict)
                    and body_data.get("id") is not None
                    and str(body_data["id"]).strip().lower() != data_id.strip().lower()
                ):
                    logger.warning(
                        "Webhook body data.id (%s) mismatches signed query data.id (%s)",
                        body_data["id"],
                        data_id,
                    )
                    return False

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

        # Prefer signed query param data.id over unsigned body field
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        ext_id = query_params.get("data.id") or query_params.get("id") or data.get("id")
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
