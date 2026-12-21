import logging
from typing import Any

import httpx

from app.core.config import Settings
from app.providers.inspect.base import InspectionProvider
from app.providers.storage.base import StorageProvider
from app.services.inspection_service import InspectionExecutionError

logger = logging.getLogger(__name__)


class HttpInspectionProvider(InspectionProvider):
    """Offloads .blend inspection to a remote isolated CPU worker via presigned GET URL."""

    provider_name = "http"

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = (settings.http_inspect_url or settings.http_worker_url).rstrip("/")
        self._token = settings.http_inspect_token or settings.http_worker_token
        self._timeout = settings.inspect_timeout_seconds
        self._http_client = http_client

    async def inspect_blend(
        self,
        *,
        job_id: str,
        blend_key: str,
        storage: StorageProvider,
    ) -> dict[str, Any]:
        # Short-lived presigned GET URL: remote CPU worker never receives R2 credentials
        ttl = max(300, self._timeout + 120)
        dl = await storage.generate_presigned_download_url(blend_key, expires_in_seconds=ttl)
        body = {
            "job_id": job_id,
            "blend_download_url": dl.url,
            "timeout_seconds": self._timeout,
        }
        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"

        url = f"{self._base_url}/inspect"
        try:
            if self._http_client is not None:
                resp = await self._http_client.post(
                    url,
                    json=body,
                    headers=headers,
                    timeout=float(self._timeout) + 30.0,
                )
            else:
                async with httpx.AsyncClient(timeout=float(self._timeout) + 30.0) as client:
                    resp = await client.post(url, json=body, headers=headers)
        except Exception as exc:
            logger.exception("Remote HTTP inspection request failed for job %s", job_id)
            raise InspectionExecutionError(
                "Falha ao conectar ao serviço remoto de inspeção do Blender."
            ) from exc

        if resp.status_code >= 400:
            logger.error(
                "Remote HTTP inspection returned %s for job %s: %s",
                resp.status_code,
                job_id,
                resp.text[:400],
            )
            raise InspectionExecutionError(
                "O serviço remoto falhou ao inspecionar o arquivo .blend."
            )

        data = resp.json()
        if not isinstance(data, dict):
            raise InspectionExecutionError("Resposta inválida do serviço remoto de inspeção.")
        return data
