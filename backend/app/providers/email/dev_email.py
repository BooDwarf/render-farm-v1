"""Local development EmailProvider: logs links to console and persists JSONL."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.providers.email.base import EmailProvider

logger = logging.getLogger(__name__)

_URL_PATTERN = re.compile(r"https?://[^\s<>\"']+")
_OTP_PATTERN = re.compile(r"(?<!\d)\d{6}(?!\d)")
_FILE_LOCK = threading.Lock()


def extract_links(text: str) -> list[str]:
    return list(dict.fromkeys(_URL_PATTERN.findall(text)))


def extract_otp_codes(text: str) -> list[str]:
    return list(dict.fromkeys(_OTP_PATTERN.findall(text)))


def read_dev_emails(log_path: Path, *, limit: int = 50) -> list[dict[str, Any]]:
    """Read locally captured development emails ordered newest-first."""
    if not log_path.is_file():
        return []
    entries: list[dict[str, Any]] = []
    with _FILE_LOCK:
        raw_lines = log_path.read_text(encoding="utf-8").splitlines()
    for line in raw_lines:
        stripped = line.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                entries.append(parsed)
        except json.JSONDecodeError:
            continue
    entries.reverse()
    return entries[: max(1, limit)]


class DevEmailProvider(EmailProvider):
    """Stores emails in `<local_storage_dir>/.dev_emails.jsonl` and logs links to stdout."""

    provider_name = "dev"

    def __init__(self, settings: Settings) -> None:
        self._app_env = settings.app_env
        self._from_email = settings.email_from
        self._log_path = settings.effective_dev_emails_path

    @property
    def log_path(self) -> Path:
        return self._log_path

    async def send_email(
        self,
        *,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
    ) -> None:
        if self._app_env in {"staging", "production"}:
            raise RuntimeError(
                "EMAIL_PROVIDER=dev não pode enviar e-mails em staging/production."
            )
        now_iso = datetime.now(UTC).isoformat()
        links = extract_links(text_body) or extract_links(html_body)
        otp_codes = extract_otp_codes(text_body)
        record: dict[str, Any] = {
            "timestamp": now_iso,
            "from_email": self._from_email,
            "to_email": to_email,
            "subject": subject,
            "text_body": text_body,
            "html_body": html_body,
            "links": links,
            "otp_codes": otp_codes,
        }

        def _append_record() -> None:
            with _FILE_LOCK:
                self._log_path.parent.mkdir(parents=True, exist_ok=True)
                with self._log_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(record, ensure_ascii=False) + "\n")

        await asyncio.to_thread(_append_record)

        links_display = " | ".join(links) if links else "(sem links)"
        otp_display = f" | OTP: {', '.join(otp_codes)}" if otp_codes else ""
        logger.info(
            "[DEV EMAIL] Para: %s | Assunto: %s%s | Links: %s",
            to_email,
            subject,
            otp_display,
            links_display,
        )
