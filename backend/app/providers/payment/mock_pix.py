import base64
import hashlib
import hmac
import io
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from PIL import Image, ImageDraw

from app.core.config import Settings
from app.db.models import PaymentStatus
from app.providers.payment.base import (
    ParsedWebhookEvent,
    PaymentGateway,
    PixChargeResult,
    PixRefundResult,
    PixStatusResult,
)


def _generate_mock_qr_base64(seed_text: str) -> str:
    """Generate a lightweight deterministic placeholder QR PNG encoded in base64."""
    digest = hashlib.sha256(seed_text.encode("utf-8")).digest()
    grid = 21
    cell = 8
    margin = 16
    size = grid * cell + margin * 2
    img = Image.new("RGB", (size, size), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    for row in range(grid):
        for col in range(grid):
            in_finder = (
                (row < 7 and col < 7)
                or (row < 7 and col >= grid - 7)
                or (row >= grid - 7 and col < 7)
            )
            if in_finder:
                border = (
                    row in {0, 6, grid - 1, grid - 7}
                    or col in {0, 6, grid - 1, grid - 7}
                    or (2 <= row <= 4 and 2 <= col <= 4)
                    or (2 <= row <= 4 and grid - 5 <= col <= grid - 3)
                    or (grid - 5 <= row <= grid - 3 and 2 <= col <= 4)
                )
                filled = border
            else:
                bit_idx = (row * grid + col) % (len(digest) * 8)
                filled = bool((digest[bit_idx // 8] >> (bit_idx % 8)) & 1)
            if filled:
                x0 = margin + col * cell
                y0 = margin + row * cell
                draw.rectangle([(x0, y0), (x0 + cell - 1, y0 + cell - 1)], fill=(15, 23, 42))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


class MockPixGateway(PaymentGateway):
    """In-memory Pix gateway for local development and automated testing."""

    gateway_name = "mock"

    # Class-level stores so multiple FastAPI requests share mock payment state in dev
    _statuses: dict[str, tuple[str, datetime | None]] = {}
    _refunds: dict[str, list[dict[str, Any]]] = {}

    def __init__(self, settings: Settings) -> None:
        self._secret_key = settings.secret_key

    @classmethod
    def reset_store(cls) -> None:
        cls._statuses.clear()
        cls._refunds.clear()

    @classmethod
    def mark_approved(cls, external_payment_id: str, paid_at: datetime | None = None) -> None:
        cls._statuses[external_payment_id] = (
            PaymentStatus.APPROVED.value,
            paid_at or datetime.now(UTC),
        )

    @classmethod
    def mark_status(cls, external_payment_id: str, status: PaymentStatus | str) -> None:
        status_val = PaymentStatus(status).value
        paid_at = datetime.now(UTC) if status_val == PaymentStatus.APPROVED.value else None
        cls._statuses[external_payment_id] = (status_val, paid_at)

    @classmethod
    def get_refunds(cls, external_payment_id: str) -> list[dict[str, Any]]:
        return list(cls._refunds.get(external_payment_id, []))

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
        del payer_email, description, idempotency_key
        external_id = f"mock_pix_{uuid.uuid4().hex[:16]}"
        amount_brl = f"{amount_cents / 100:.2f}"
        copy_paste = (
            f"00020126580014BR.GOV.BCB.PIX0136{external_id}"
            f"520400005303986540{len(amount_brl):02d}{amount_brl}"
            f"5802BR5918RENDER FARM CYCLES6009SAO PAULO62140510{job_id[:10]}6304MOCK"
        )
        qr_b64 = _generate_mock_qr_base64(copy_paste)
        self._statuses[external_id] = (PaymentStatus.PENDING.value, None)

        return PixChargeResult(
            external_payment_id=external_id,
            status=PaymentStatus.PENDING.value,
            pix_qr_code=qr_b64,
            pix_copy_paste=copy_paste,
            raw_payload={
                "id": external_id,
                "amount_cents": amount_cents,
                "mode": "mock",
                "expires_at": expires_at.isoformat() if expires_at else None,
            },
        )

    async def get_payment_status(self, external_payment_id: str) -> PixStatusResult:
        status, paid_at = self._statuses.get(
            external_payment_id,
            (PaymentStatus.PENDING.value, None),
        )
        return PixStatusResult(
            external_payment_id=external_payment_id,
            status=status,
            paid_at=paid_at,
            raw_payload={"id": external_payment_id, "status": status, "mode": "mock"},
        )

    async def refund_payment(
        self,
        external_payment_id: str,
        *,
        amount_cents: int | None = None,
        idempotency_key: str | None = None,
    ) -> PixRefundResult:
        refund_id = f"mock_ref_{uuid.uuid4().hex[:12]}"
        self._statuses[external_payment_id] = (PaymentStatus.REFUNDED.value, None)
        record = {
            "refund_id": refund_id,
            "external_payment_id": external_payment_id,
            "amount_cents": amount_cents,
            "idempotency_key": idempotency_key,
        }
        self._refunds.setdefault(external_payment_id, []).append(record)
        return PixRefundResult(
            external_payment_id=external_payment_id,
            refund_id=refund_id,
            status=PaymentStatus.REFUNDED.value,
            raw_payload=record,
        )

    def sign_payload(self, raw_body: bytes) -> str:
        return hmac.new(
            self._secret_key.encode("utf-8"),
            raw_body,
            hashlib.sha256,
        ).hexdigest()

    def verify_webhook_signature(
        self,
        *,
        headers: Mapping[str, str],
        query_params: Mapping[str, str],
        raw_body: bytes,
    ) -> bool:
        del query_params
        lowered = {k.lower(): v for k, v in headers.items()}
        sig = lowered.get("x-mock-signature") or lowered.get("x-signature")
        if not sig:
            return False
        expected = self.sign_payload(raw_body)
        return hmac.compare_digest(sig.strip(), expected)

    def parse_webhook_event(
        self,
        *,
        payload: dict[str, Any],
        query_params: Mapping[str, str],
    ) -> ParsedWebhookEvent | None:
        del query_params
        event_id = payload.get("event_id") or payload.get("id")
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        ext_id = payload.get("external_payment_id") or data.get("id")
        if not event_id or not ext_id:
            return None
        action = str(payload.get("action") or "payment.updated")
        status_hint = payload.get("status")
        return ParsedWebhookEvent(
            provider_event_id=f"mock:{event_id}",
            external_payment_id=str(ext_id),
            action=action,
            status_hint=str(status_hint).upper() if status_hint else None,
        )
