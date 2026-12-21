from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class PixChargeResult:
    external_payment_id: str
    status: str  # PENDING | APPROVED | REFUNDED | EXPIRED
    pix_qr_code: str
    pix_copy_paste: str
    raw_payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PixStatusResult:
    external_payment_id: str
    status: str  # PENDING | APPROVED | REFUNDED | EXPIRED
    paid_at: datetime | None = None
    raw_payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PixRefundResult:
    external_payment_id: str
    refund_id: str
    status: str  # REFUNDED
    raw_payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ParsedWebhookEvent:
    provider_event_id: str
    external_payment_id: str
    action: str
    status_hint: str | None = None


class PaymentGateway(ABC):
    """Abstract Pix payment gateway interface (MockPixGateway, MercadoPagoPixGateway)."""

    gateway_name: str

    @abstractmethod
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
        """Create a Pix charge and return QR code + copy-paste payload."""

    @abstractmethod
    async def get_payment_status(self, external_payment_id: str) -> PixStatusResult:
        """Query the gateway directly for the current status of a payment."""

    @abstractmethod
    async def refund_payment(
        self,
        external_payment_id: str,
        *,
        amount_cents: int | None = None,
        idempotency_key: str | None = None,
    ) -> PixRefundResult:
        """Issue a full (or partial) refund for a paid Pix charge."""

    @abstractmethod
    def verify_webhook_signature(
        self,
        *,
        headers: Mapping[str, str],
        query_params: Mapping[str, str],
        raw_body: bytes,
    ) -> bool:
        """Verify incoming webhook authenticity."""

    @abstractmethod
    def parse_webhook_event(
        self,
        *,
        payload: dict[str, Any],
        query_params: Mapping[str, str],
    ) -> ParsedWebhookEvent | None:
        """Extract provider_event_id and external_payment_id from webhook body/query."""
