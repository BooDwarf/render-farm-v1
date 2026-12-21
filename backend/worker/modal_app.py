"""Modal.com serverless GPU & CPU container definition for Blender Cycles.

Deploy with (from backend/):
    modal deploy worker/modal_app.py

SECURITY INVARIANT:
This module NEVER imports `app.*`, SQLAlchemy, or boto3, and NEVER receives
DATABASE_URL, Pix secrets, or R2 master credentials. It delegates 100% of render
execution, Cycles log parsing, watermarking, and budget-cap enforcement directly
to `worker.render_worker.execute_worker_payload`, and runs `.blend` inspection
inside an isolated CPU container.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import httpx

from worker.render_worker import _download_file, execute_worker_payload

MODAL_APP_NAME = os.environ.get("MODAL_APP_NAME", "render-farm-cycles-worker")
MODAL_BLENDER_VERSION = os.environ.get("MODAL_BLENDER_VERSION", "5.3.0")
MODAL_BLENDER_SHA256 = os.environ.get("MODAL_BLENDER_SHA256", "").strip()
MODAL_GPU_TYPE = os.environ.get("MODAL_GPU_TYPE", "L4").upper()
MODAL_FUNCTION_TIMEOUT_SEC = int(os.environ.get("MODAL_FUNCTION_TIMEOUT_SECONDS", "3600"))
MODAL_BLENDER_BIN = "/usr/local/bin/blender"

INSPECT_START_MARKER = "<<<INSPECT_JSON>>>"
INSPECT_END_MARKER = "<<<END_INSPECT_JSON>>>"

SUPPORTED_MODAL_GPUS = frozenset({"L4", "L40S"})

_FORBIDDEN_SECRET_KEYS = frozenset(
    {
        "database_url",
        "secret_key",
        "r2_access_key_id",
        "r2_secret_access_key",
        "r2_account_id",
        "mercadopago_access_token",
        "mercadopago_webhook_secret",
        "internal_cleanup_token",
    }
)


def validate_modal_gpu(gpu_type: str) -> str:
    normalized = (gpu_type or "L4").strip().upper()
    if normalized not in SUPPORTED_MODAL_GPUS:
        allowed = sorted(SUPPORTED_MODAL_GPUS)
        raise ValueError(
            f"Unsupported Modal GPU type '{gpu_type}'. Allowed values: {allowed}"
        )
    return normalized


def build_blender_download_url(version: str = MODAL_BLENDER_VERSION) -> str:
    """Build official Blender Linux x64 release tarball URL for 4.2+ LTS or 5.x."""
    cleaned = version.strip()
    parts = cleaned.split(".")
    if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit():
        raise ValueError(f"Invalid Blender version string: {version!r}")
    major_minor = f"{parts[0]}.{parts[1]}"
    return (
        f"https://download.blender.org/release/Blender{major_minor}/"
        f"blender-{cleaned}-linux-x64.tar.xz"
    )


def build_blender_install_commands(
    version: str = MODAL_BLENDER_VERSION,
    *,
    sha256: str = MODAL_BLENDER_SHA256,
    blender_bin: str = MODAL_BLENDER_BIN,
) -> list[str]:
    """Build deterministic shell commands to download, verify checksum, and install Blender."""
    blender_url = build_blender_download_url(version)
    cmds = [f"curl -fsSL '{blender_url}' -o /tmp/blender.tar.xz"]
    cleaned_sha = sha256.strip().lower()
    if cleaned_sha:
        if len(cleaned_sha) != 64 or any(c not in "0123456789abcdef" for c in cleaned_sha):
            raise ValueError(f"Invalid SHA-256 hex digest for Blender tarball: {sha256!r}")
        cmds.append(f"echo '{cleaned_sha}  /tmp/blender.tar.xz' | sha256sum -c -")
    cmds.extend(
        [
            "mkdir -p /opt/blender",
            "tar -xJf /tmp/blender.tar.xz -C /opt/blender --strip-components=1",
            f"ln -sf /opt/blender/blender {blender_bin}",
            "rm -f /tmp/blender.tar.xz",
            f"{blender_bin} --version",
        ]
    )
    return cmds


def validate_isolated_payload(payload: dict[str, Any]) -> None:
    """Reject any payload accidentally containing forbidden backend secrets."""
    lowered_keys = {str(k).lower() for k in payload}
    leaked = lowered_keys & _FORBIDDEN_SECRET_KEYS
    if leaked:
        raise ValueError(f"Forbidden secret keys found in worker payload: {sorted(leaked)}")


def execute_modal_render(
    payload: dict[str, Any],
    *,
    blender_bin: str = MODAL_BLENDER_BIN,
) -> dict[str, Any]:
    """Sanitize container binary path and execute isolated render_worker."""
    validate_isolated_payload(payload)
    container_payload = dict(payload)
    container_payload["blender_executable"] = blender_bin
    container_payload.setdefault("cycles_device", "OPTIX")
    # Default strict_gpu=True on paid cloud GPU nodes (fail fast on VRAM OOM instead of CPU)
    container_payload.setdefault("strict_gpu", True)
    return execute_worker_payload(container_payload)


def execute_isolated_inspect(
    payload: dict[str, Any],
    *,
    blender_bin: str = MODAL_BLENDER_BIN,
    inspect_script: Path | None = None,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Download .blend via presigned GET URL and run inspect.py inside isolated container."""
    validate_isolated_payload(payload)
    download_url = str(payload["blend_download_url"])
    timeout_sec = int(payload.get("timeout_seconds", 30))
    script_path = inspect_script or (Path(__file__).resolve().parent / "inspect.py")

    owns_client = http_client is None
    client = http_client or httpx.Client(follow_redirects=True)
    try:
        with tempfile.TemporaryDirectory(prefix="rf_remote_inspect_") as tmp_dir:
            blend_path = Path(tmp_dir) / "input.blend"
            _download_file(client, download_url, blend_path)

            cmd = [
                blender_bin,
                "--background",
                "--factory-startup",
                "--disable-autoexec",
                str(blend_path),
                "--python",
                str(script_path),
            ]
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            try:
                stdout, stderr = proc.communicate(timeout=max(5, timeout_sec))
            except subprocess.TimeoutExpired as exc:
                proc.kill()
                proc.communicate()
                raise RuntimeError(f"Blender inspection timed out after {timeout_sec}s.") from exc

            if proc.returncode != 0:
                raise RuntimeError(
                    f"Blender inspection failed (rc={proc.returncode}): {stderr[-400:]}"
                )

            start_idx = stdout.find(INSPECT_START_MARKER)
            end_idx = stdout.find(INSPECT_END_MARKER, start_idx + len(INSPECT_START_MARKER))
            if start_idx == -1 or end_idx == -1:
                raise RuntimeError("Missing inspection JSON markers in Blender stdout.")
            raw = stdout[start_idx + len(INSPECT_START_MARKER) : end_idx].strip()
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise RuntimeError("Unexpected JSON payload from inspect.py.")
            return parsed
    finally:
        if owns_client:
            client.close()


def _build_modal_app() -> tuple[Any, Any, Any]:
    """Instantiate Modal App + GPU render function + isolated CPU inspect function."""
    try:
        import modal  # type: ignore[import-not-found]
    except ImportError:
        return None, None, None

    gpu_type = validate_modal_gpu(MODAL_GPU_TYPE)
    install_cmds = build_blender_install_commands(
        MODAL_BLENDER_VERSION,
        sha256=MODAL_BLENDER_SHA256,
        blender_bin=MODAL_BLENDER_BIN,
    )
    worker_dir = Path(__file__).resolve().parent

    image = (
        modal.Image.from_registry(
            "nvidia/cuda:12.4.1-runtime-ubuntu22.04",
            add_python="3.11",
        )
        .apt_install(
            "curl",
            "xz-utils",
            "libx11-6",
            "libxxf86vm1",
            "libxfixes3",
            "libxi6",
            "libxrender1",
            "libgl1",
            "libglu1-mesa",
            "libsm6",
            "libxkbcommon0",
            "libgomp1",
            "fonts-dejavu-core",
        )
        .run_commands(*install_cmds)
        .pip_install(
            "httpx>=0.27.2,<1.0.0",
            "pillow>=10.4.0,<12.0.0",
        )
        .add_local_dir(str(worker_dir), remote_path="/root/worker")
    )

    modal_app = modal.App(MODAL_APP_NAME)

    # retries=0 enforces overdraft=0 so Modal never silently re-runs past max_budget_sec
    @modal_app.function(
        image=image,
        gpu=gpu_type,
        timeout=MODAL_FUNCTION_TIMEOUT_SEC,
        retries=0,
    )
    def run_cycles_render(payload: dict[str, Any]) -> dict[str, Any]:
        return execute_modal_render(payload, blender_bin=MODAL_BLENDER_BIN)

    # Cheap isolated CPU container for .blend inspection (protects API from decompression bombs)
    @modal_app.function(
        image=image,
        cpu=2.0,
        memory=2048,
        timeout=120,
        retries=0,
    )
    def run_cycles_inspect(payload: dict[str, Any]) -> dict[str, Any]:
        return execute_isolated_inspect(payload, blender_bin=MODAL_BLENDER_BIN)

    return modal_app, run_cycles_render, run_cycles_inspect


app, run_cycles_render, run_cycles_inspect = _build_modal_app()
