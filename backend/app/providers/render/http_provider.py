"""Vendor-neutral HTTP RenderProvider.

Talks to any GPU host running `worker/Dockerfile` + `worker/http_server.py`
(RunPod, Vast.ai, Fly.io, AWS EC2, GCP, or bare-metal servers) using Bearer
token authentication and the exact same isolated presigned-URL payload.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.core.config import Settings
from app.core.exceptions import DomainError
from app.providers.render.base import (
    ProviderCapabilities,
    ProviderJobStatus,
    RenderProvider,
    WorkerRenderPayload,
)
from app.providers.render.modal_provider import sanitize_modal_payload

logger = logging.getLogger(__name__)


class HttpRenderProvider(RenderProvider):
    """Dispatches, polls, and cancels jobs on any vendor-neutral HTTP worker node."""

    provider_name = "http"

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._base_url = settings.http_worker_url.rstrip("/")
        self._token = settings.http_worker_token
        self._linux_blender_bin = settings.http_worker_blender_executable
        self._http_client = http_client

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_name=self.provider_name,
            gpu_type=self._settings.http_worker_gpu_type,
            hourly_usd=self._settings.http_worker_hourly_usd,
            max_timeout_sec=self._settings.http_worker_max_timeout_seconds,
            supports_cancel=True,
            strict_gpu=self._settings.effective_render_strict_gpu,
        )

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        timeout: float = 20.0,
    ) -> httpx.Response:
        url = f"{self._base_url}/{path.lstrip('/')}"
        if self._http_client is not None:
            return await self._http_client.request(
                method,
                url,
                json=json_body,
                headers=self._headers(),
                timeout=timeout,
            )
        async with httpx.AsyncClient(timeout=timeout) as client:
            return await client.request(
                method,
                url,
                json=json_body,
                headers=self._headers(),
            )

    async def submit_render(self, payload: WorkerRenderPayload) -> str:
        payload_dict = sanitize_modal_payload(
            payload,
            linux_blender_bin=self._linux_blender_bin,
            strict_gpu=self._settings.effective_render_strict_gpu,
        )
        try:
            resp = await self._request("POST", "/jobs", json_body=payload_dict, timeout=20.0)
        except Exception as exc:
            logger.exception("HTTP worker dispatch error for job %s", payload.job_id)
            raise DomainError(
                "Falha ao conectar ao worker HTTP de renderização."
            ) from exc

        if resp.status_code >= 400:
            logger.error(
                "HTTP worker rejected job %s (%s): %s",
                payload.job_id,
                resp.status_code,
                resp.text[:300],
            )
            raise DomainError(
                f"Worker HTTP rejeitou o despacho do job (status {resp.status_code})."
            )

        data = resp.json()
        provider_job_id = str(data.get("provider_job_id") or "")
        if not provider_job_id:
            raise DomainError("Worker HTTP não retornou um provider_job_id válido.")
        return provider_job_id

    async def get_status(self, provider_job_id: str) -> ProviderJobStatus:
        try:
            resp = await self._request("GET", f"/jobs/{provider_job_id}", timeout=10.0)
        except Exception as exc:
            return ProviderJobStatus(
                provider_job_id=provider_job_id,
                state="UNKNOWN",
                detail=str(exc),
            )
        if resp.status_code == 404:
            return ProviderJobStatus(
                provider_job_id=provider_job_id,
                state="FAILED",
                detail="Job not found on HTTP worker.",
            )
        if resp.status_code >= 400:
            return ProviderJobStatus(
                provider_job_id=provider_job_id,
                state="UNKNOWN",
                detail=f"HTTP {resp.status_code}",
            )
        data = resp.json()
        state = str(data.get("state", "UNKNOWN")).upper()
        if state not in {"QUEUED", "RUNNING", "COMPLETED", "FAILED", "CANCELLED", "UNKNOWN"}:
            state = "UNKNOWN"
        return ProviderJobStatus(
            provider_job_id=provider_job_id,
            state=state,  # type: ignore[arg-type]
            detail=data.get("detail"),
        )

    async def cancel(self, provider_job_id: str) -> bool:
        try:
            resp = await self._request("POST", f"/jobs/{provider_job_id}/cancel", timeout=10.0)
            return resp.status_code < 400
        except Exception as exc:
            logger.warning("Failed to cancel HTTP worker job %s: %s", provider_job_id, exc)
            return False
