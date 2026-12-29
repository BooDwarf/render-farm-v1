"""Standard SMTP EmailProvider implementation."""

from __future__ import annotations

import asyncio
import logging
import smtplib
from collections.abc import Callable
from email.message import EmailMessage as StdEmailMessage
from typing import Any

from app.core.config import Settings
from app.providers.email.base import EmailProvider

logger = logging.getLogger(__name__)


class SMTPEmailProvider(EmailProvider):
    """Sends multipart text+HTML emails via standard SMTP."""

    provider_name = "smtp"

    def __init__(
        self,
        settings: Settings,
        *,
        smtp_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._host = settings.smtp_host.strip()
        self._port = int(settings.smtp_port)
        self._username = settings.smtp_username.strip()
        self._password = settings.smtp_password
        self._use_tls = bool(settings.smtp_use_tls)
        self._from_email = settings.email_from.strip()
        self._smtp_factory = smtp_factory or smtplib.SMTP

    async def send_email(
        self,
        *,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
    ) -> None:
        if not self._host:
            raise RuntimeError("SMTP_HOST não configurado para SMTPEmailProvider.")

        msg = StdEmailMessage()
        msg["Subject"] = subject
        msg["From"] = self._from_email
        msg["To"] = to_email
        msg.set_content(text_body, subtype="plain", charset="utf-8")
        msg.add_alternative(html_body, subtype="html", charset="utf-8")

        def _send_sync() -> None:
            with self._smtp_factory(self._host, self._port, timeout=15) as server:
                if self._use_tls:
                    server.starttls()
                if self._username:
                    server.login(self._username, self._password)
                server.send_message(msg)

        await asyncio.to_thread(_send_sync)
        logger.info("Sent email via SMTP to %s (subject=%r)", to_email, subject)
