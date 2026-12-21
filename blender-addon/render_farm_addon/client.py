"""Stdlib-only HTTP client for the RenderFarm job submission contract.

Never imports bpy: it runs on a worker thread and is unit tested under plain
CPython. Contract (see backend/app/api/routes/jobs.py):

    1. POST /api/v1/jobs                      -> job_id, access_token, upload{url, headers}
    2. PUT  upload.url                        (exact bytes; Content-Length is signed)
    3. POST /api/v1/jobs/{id}/confirm-upload  X-Job-Token
    4. POST /api/v1/jobs/{id}/inspect         X-Job-Token
    5. open {frontend}/jobs/{id}#token=...    (same shape as buildShareJobUrl)

The add-on stops after inspect and never calls /preview: previews are rate
limited, and the artist should read the inspection report on the website first.
"""

from __future__ import annotations

import http.client
import json
import os
import ssl
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlsplit

USER_AGENT = "RenderFarmBlenderAddon/1.0"
ADDON_KEY_HEADER = "X-RenderFarm-Addon-Key"
JOB_TOKEN_HEADER = "X-Job-Token"
UPLOAD_CHUNK_BYTES = 1024 * 1024
DEFAULT_TIMEOUT_SEC = 30.0
INSPECT_TIMEOUT_SEC = 180.0

# Headers http.client manages itself; never copy them from the presigned response
_MANAGED_HEADERS = frozenset({"host", "content-length", "transfer-encoding", "connection"})

ProgressCallback = Callable[[str, float, str], None]


class ApiError(Exception):
    """Non-2xx response. ``detail`` is the server's (PT-BR) message, shown verbatim."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


class SubmitCancelled(Exception):
    """Raised when the cancel event is set mid-submission."""


@dataclass(frozen=True)
class ClientConfig:
    api_url: str
    frontend_url: str
    customer_email: str
    addon_api_key: str = ""
    verify_tls: bool = True
    timeout_sec: float = DEFAULT_TIMEOUT_SEC


@dataclass
class SubmitResult:
    job_id: str
    access_token: str
    job_url: str
    accepted: bool
    status: str
    error_message: str | None = None
    rejection_reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def build_job_url(frontend_url: str, job_id: str, access_token: str) -> str:
    """Same shape as frontend buildShareJobUrl; the token stays in the fragment."""
    # encodeURIComponent leaves A-Z a-z 0-9 - _ . ! ~ * ' ( ) unescaped
    encoded = quote(access_token, safe="-_.!~*'()")
    return f"{frontend_url.rstrip('/')}/jobs/{job_id}#token={encoded}"


def parse_error_detail(status: int, raw: bytes) -> str:
    """Mirror of frontend requestJson error parsing (string or FastAPI 422 list)."""
    fallback = f"Request failed (HTTP {status})."
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        text = raw.decode("utf-8", errors="replace").strip()
        return text[:300] or fallback
    detail = data.get("detail") if isinstance(data, dict) else None
    if isinstance(detail, str) and detail.strip():
        return detail.strip()
    if isinstance(detail, list) and detail:
        first = detail[0]
        if isinstance(first, dict) and first.get("msg"):
            return str(first["msg"])
    return fallback


def _open_connection(
    url: str, *, verify_tls: bool, timeout: float
) -> tuple[http.client.HTTPConnection, str]:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError(f"Unsupported URL: {url!r}")
    path = parts.path or "/"
    if parts.query:
        path = f"{path}?{parts.query}"
    if parts.scheme == "https":
        context = ssl.create_default_context()
        if not verify_tls:
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        conn: http.client.HTTPConnection = http.client.HTTPSConnection(
            parts.hostname, parts.port, timeout=timeout, context=context
        )
    else:
        conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=timeout)
    return conn, path


class RenderFarmClient:
    """Blocking client. Call ``submit`` from a worker thread, never the UI thread."""

    def __init__(self, config: ClientConfig) -> None:
        self.config = config

    # -- low level -------------------------------------------------------
    def _request_json(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        url = f"{self.config.api_url.rstrip('/')}{path}"
        conn, request_path = _open_connection(
            url,
            verify_tls=self.config.verify_tls,
            timeout=timeout or self.config.timeout_sec,
        )
        payload = json.dumps(body).encode("utf-8") if body is not None else b""
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Content-Length": str(len(payload)),
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        if self.config.addon_api_key:
            headers[ADDON_KEY_HEADER] = self.config.addon_api_key
        headers.update(extra_headers or {})

        try:
            conn.request(method, request_path, body=payload, headers=headers)
            response = conn.getresponse()
            raw = response.read()
            status = response.status
        finally:
            conn.close()

        if status < 200 or status >= 300:
            raise ApiError(status, parse_error_detail(status, raw))
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    def upload_file(
        self,
        url: str,
        file_path: str,
        size_bytes: int,
        presigned_headers: dict[str, str],
        *,
        on_progress: Callable[[float], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        """PUT the exact bytes of ``file_path``.

        Content-Length is part of the presigned signature (local storage signs
        ``cl=<n>``; R2 signs ``ContentLength``), so it is sent explicitly and must
        equal the stat'd size. The browser client strips it because XHR sets it
        automatically; http.client does not.
        """
        conn, request_path = _open_connection(
            url, verify_tls=self.config.verify_tls, timeout=max(self.config.timeout_sec, 120.0)
        )
        headers = {
            key: value
            for key, value in (presigned_headers or {}).items()
            if key.lower() not in _MANAGED_HEADERS
        }
        headers["Content-Length"] = str(size_bytes)
        headers.setdefault("User-Agent", USER_AGENT)

        sent = 0
        try:
            conn.putrequest("PUT", request_path, skip_host=False, skip_accept_encoding=True)
            for key, value in headers.items():
                conn.putheader(key, value)
            conn.endheaders()

            with open(file_path, "rb") as handle:
                while sent < size_bytes:
                    if cancel_event is not None and cancel_event.is_set():
                        raise SubmitCancelled("Upload cancelled.")
                    chunk = handle.read(min(UPLOAD_CHUNK_BYTES, size_bytes - sent))
                    if not chunk:
                        break
                    conn.send(chunk)
                    sent += len(chunk)
                    if on_progress is not None:
                        on_progress(sent * 100.0 / size_bytes)

            if sent != size_bytes:
                raise OSError(
                    f"The file changed while uploading: expected {size_bytes} bytes, sent {sent}."
                )

            response = conn.getresponse()
            raw = response.read()
            status = response.status
        finally:
            conn.close()

        if status < 200 or status >= 300:
            raise ApiError(status, parse_error_detail(status, raw))
        if on_progress is not None:
            on_progress(100.0)

    # -- high level ------------------------------------------------------
    def submit(
        self,
        file_path: str,
        original_filename: str,
        *,
        on_progress: ProgressCallback | None = None,
        cancel_event: threading.Event | None = None,
    ) -> SubmitResult:
        """Run create -> PUT -> confirm-upload -> inspect. Stops before /preview.

        Overall progress: create 0-5%, upload 5-90%, confirm 90-93%, inspect 93-100%.
        """

        def report(phase: str, percent: float, message: str) -> None:
            if on_progress is not None:
                on_progress(phase, max(0.0, min(100.0, percent)), message)

        def check_cancel() -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise SubmitCancelled("Submission cancelled.")

        # Stat once: the presigned URL is bound to this exact byte count
        size_bytes = os.stat(file_path).st_size

        check_cancel()
        report("CREATING", 1.0, "Creating job...")
        created = self._request_json(
            "POST",
            "/api/v1/jobs",
            body={
                "customer_email": self.config.customer_email,
                "original_filename": original_filename,
                "file_size_bytes": size_bytes,
                "cf_turnstile_token": None,
            },
        )
        job_id = str(created["job_id"])
        access_token = str(created["access_token"])
        upload = created["upload"]
        token_headers = {JOB_TOKEN_HEADER: access_token}
        job_url = build_job_url(self.config.frontend_url, job_id, access_token)

        check_cancel()
        report("UPLOADING", 5.0, f"Uploading {size_bytes / (1024 * 1024):.1f} MB...")
        self.upload_file(
            str(upload["url"]),
            file_path,
            size_bytes,
            dict(upload.get("headers") or {}),
            on_progress=lambda pct: report("UPLOADING", 5.0 + pct * 0.85, f"Uploading {pct:.0f}%"),
            cancel_event=cancel_event,
        )

        check_cancel()
        report("CONFIRMING", 90.0, "Confirming upload...")
        self._request_json(
            "POST", f"/api/v1/jobs/{job_id}/confirm-upload", extra_headers=token_headers
        )

        check_cancel()
        report("INSPECTING", 93.0, "Inspecting scene on the server...")
        inspected = self._request_json(
            "POST",
            f"/api/v1/jobs/{job_id}/inspect",
            extra_headers=token_headers,
            timeout=INSPECT_TIMEOUT_SEC,
        )
        report_data = inspected.get("inspection") or {}
        result = SubmitResult(
            job_id=job_id,
            access_token=access_token,
            job_url=job_url,
            accepted=bool(inspected.get("accepted")),
            status=str(inspected.get("status", "")),
            error_message=inspected.get("error_message"),
            rejection_reasons=[str(r) for r in report_data.get("rejection_reasons") or []],
            warnings=[str(w) for w in report_data.get("warnings") or []],
        )
        report("DONE", 100.0, "Accepted" if result.accepted else "Rejected by inspection")
        return result
