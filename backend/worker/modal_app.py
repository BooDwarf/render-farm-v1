"""Modal.com serverless GPU container definition for Blender Cycles rendering.

Deploy with (from backend/):
    modal deploy worker/modal_app.py

SECURITY INVARIANT:
This module NEVER imports `app.*`, SQLAlchemy, or boto3, and NEVER receives
DATABASE_URL, Pix secrets, or R2 master credentials. It delegates 100% of render
execution, Cycles log parsing, watermarking, and budget-cap enforcement directly
to `worker.render_worker.execute_worker_payload`.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from worker.render_worker import execute_worker_payload

MODAL_APP_NAME = os.environ.get("MODAL_APP_NAME", "render-farm-cycles-worker")
MODAL_BLENDER_VERSION = os.environ.get("MODAL_BLENDER_VERSION", "5.3.0")
MODAL_GPU_TYPE = os.environ.get("MODAL_GPU_TYPE", "L4").upper()
MODAL_FUNCTION_TIMEOUT_SEC = int(os.environ.get("MODAL_FUNCTION_TIMEOUT_SECONDS", "3600"))
MODAL_BLENDER_BIN = "/usr/local/bin/blender"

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
    # Always use the Linux headless Blender binary inside the Modal image
    container_payload["blender_executable"] = blender_bin
    # Default to OPTIX on NVIDIA L4/L40S (render_worker falls back to CUDA -> CPU if needed)
    container_payload.setdefault("cycles_device", "OPTIX")
    return execute_worker_payload(container_payload)


def _build_modal_app() -> tuple[Any, Any]:
    """Instantiate Modal App + GPU function when the `modal` SDK is installed."""
    try:
        import modal  # type: ignore[import-not-found]
    except ImportError:
        return None, None

    gpu_type = validate_modal_gpu(MODAL_GPU_TYPE)
    blender_url = build_blender_download_url(MODAL_BLENDER_VERSION)
    worker_dir = Path(__file__).resolve().parent

    # NVIDIA CUDA runtime base provides CUDA/OptiX libraries for Blender Cycles on L4/L40S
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
        .run_commands(
            f"curl -fsSL '{blender_url}' -o /tmp/blender.tar.xz",
            "mkdir -p /opt/blender",
            "tar -xJf /tmp/blender.tar.xz -C /opt/blender --strip-components=1",
            f"ln -sf /opt/blender/blender {MODAL_BLENDER_BIN}",
            "rm -f /tmp/blender.tar.xz",
            f"{MODAL_BLENDER_BIN} --version",
        )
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

    return modal_app, run_cycles_render


app, run_cycles_render = _build_modal_app()
