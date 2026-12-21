import json
import logging
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from app.core.config import Settings
from app.providers.render.base import (
    ProviderCapabilities,
    ProviderJobStatus,
    RenderProvider,
    WorkerRenderPayload,
)

logger = logging.getLogger(__name__)

BACKEND_ROOT = Path(__file__).resolve().parents[3]

# Allowlist of OS-level environment variables safe to pass to the isolated worker subprocess.
_SAFE_ENV_KEYS = frozenset(
    {
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "COMMONPROGRAMFILES",
        "HOME",
        "LANG",
        "LC_ALL",
        "CUDA_VISIBLE_DEVICES",
        "OPTIX_CACHE_PATH",
    }
)


def build_sanitized_worker_env() -> dict[str, str]:
    """Return a minimal env stripped of DB, R2, Pix, and app secrets."""
    env = {k: v for k, v in os.environ.items() if k.upper() in _SAFE_ENV_KEYS}
    env["PYTHONPATH"] = str(BACKEND_ROOT)
    env["PYTHONUTF8"] = "1"
    return env


class LocalRenderProvider(RenderProvider):
    """Dispatches isolated render_worker subprocesses using local Blender CLI (dev only)."""

    provider_name = "local"
    _processes: dict[str, subprocess.Popen[bytes]] = {}

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_name=self.provider_name,
            gpu_type=self._settings.blender_cycles_device,
            hourly_usd=self._settings.provider_hourly_usd,
            max_timeout_sec=self._settings.local_render_max_timeout_seconds,
            supports_cancel=True,
            strict_gpu=self._settings.effective_render_strict_gpu,
        )

    async def submit_render(self, payload: WorkerRenderPayload) -> str:
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".json",
            prefix=f"rf_payload_{payload.job_id}_",
            delete=False,
            encoding="utf-8",
        ) as fh:
            json.dump(payload.to_dict(), fh, ensure_ascii=False)
            payload_file = Path(fh.name)

        cmd = [
            sys.executable,
            "-m",
            "worker.render_worker",
            "--payload",
            str(payload_file),
            "--delete-payload",
        ]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(
            cmd,
            cwd=str(BACKEND_ROOT),
            env=build_sanitized_worker_env(),
            creationflags=creationflags,
        )
        provider_job_id = f"local-{proc.pid}"
        self._processes[provider_job_id] = proc
        logger.info(
            "Dispatched isolated local worker pid=%s for job %s (mode=%s, device=%s)",
            proc.pid,
            payload.job_id,
            payload.mode,
            payload.cycles_device,
        )
        return provider_job_id

    async def get_status(self, provider_job_id: str) -> ProviderJobStatus:
        proc = self._processes.get(provider_job_id)
        if proc is None:
            return ProviderJobStatus(provider_job_id=provider_job_id, state="UNKNOWN")
        rc = proc.poll()
        if rc is None:
            return ProviderJobStatus(provider_job_id=provider_job_id, state="RUNNING")
        if rc == 0:
            return ProviderJobStatus(provider_job_id=provider_job_id, state="COMPLETED")
        return ProviderJobStatus(
            provider_job_id=provider_job_id,
            state="FAILED",
            detail=f"Local worker exited with code {rc}",
        )

    async def cancel(self, provider_job_id: str) -> bool:
        proc = self._processes.get(provider_job_id)
        if proc is None or proc.poll() is not None:
            return False
        proc.kill()
        return True
