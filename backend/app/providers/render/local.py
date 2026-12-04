import json
import logging
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from app.core.config import Settings
from app.providers.render.base import RenderProvider, WorkerRenderPayload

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
    """Dispatches isolated render_worker subprocesses using local Blender CLI (Windows/Linux)."""

    provider_name = "local"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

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
        logger.info(
            "Dispatched isolated local worker pid=%s for job %s (mode=%s, device=%s)",
            proc.pid,
            payload.job_id,
            payload.mode,
            payload.cycles_device,
        )
        return provider_job_id
