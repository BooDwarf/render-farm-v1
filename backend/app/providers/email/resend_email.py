"""Resend HTTPS API EmailProvider implementation."""

from __future__ import annotations

import logging

import httpx

from app.core.config import Settings
from app.providers.email.base import EmailProvider

logger = logging.getLogger(__name__)

RESEND_API_URL = "https://api.resend.com/emails"


class ResendEmailProvider(EmailProvider):
    """Sends transactional emails through Resend HTTPS API."""

    provider_name = "resend"

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = settings.resend_api_key.strip()
        self._from_email = settings.email_from.strip()
        self._http_client = http_client

    async def send_email(
        self,
        *,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
    ) -> None:
        if not self._api_key:
            raise RuntimeError("RESEND_API_KEY não configurado para ResendEmailProvider.")

        payload = {
            "from": self._from_email,
            "to": [to_email],
            "subject": subject,
            "html": html_body,
            "text": text_body,
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        if self._http_client is not None:
            response = await self._http_client.post(
                RESEND_API_URL,
                json=payload,
                headers=headers,
                timeout=15.0,
            )
        else:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(
                    RESEND_API_URL,
                    json=payload,
                    headers=headers,
                )

        if response.status_code >= 300:
            raise RuntimeError(
                f"Resend retornou HTTP {response.status_code}: {response.text[:300]}"
            )
        logger.info("Sent email via Resend to %s (subject=%r)", to_email, subject)
