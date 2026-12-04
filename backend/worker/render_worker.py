"""Isolated Blender Cycles render worker.

SECURITY INVARIANT:
This module NEVER imports `app.*`, SQLAlchemy, or boto3, and NEVER reads
DATABASE_URL, Pix keys, or R2 master credentials. It operates strictly on
job-scoped presigned URLs and an ephemeral HMAC callback token.

Can be executed as a standalone process (LocalProvider) or called directly
inside a serverless Linux GPU container (ModalProvider).
"""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import tempfile
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from worker.cycles_parser import parse_pure_cycles_render_time
from worker.watermark import create_watermarked_preview

logger = logging.getLogger("render_worker")

DEVICE_UNAVAILABLE_EXIT_CODE = 42
DEVICE_UNAVAILABLE_MARKER = "<<<DEVICE_UNAVAILABLE>>>"

_GPU_ERROR_MARKERS = (
    "cuda_error_out_of_memory",
    "out of memory",
    "system is out of gpu",
    "failed to create cuda context",
    "optix",
    "illegal address",
    "no compatible gpus",
    "<<<device_unavailable>>>",
    "failed loading cuda",
    "invalid device",
)

# Embedded bpy configuration script written to an isolated temp directory at runtime.
# Uses only bpy + stdlib and always runs under --factory-startup --disable-autoexec.
_CONFIGURE_CYCLES_SCRIPT = r'''
import argparse
import sys
import bpy

def parse_args():
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", default="OPTIX", choices=["OPTIX", "CUDA", "CPU"])
    parser.add_argument("--format", default="PNG")
    parser.add_argument("--scale-factor", type=float, default=1.0)
    return parser.parse_args(argv)

def configure():
    args = parse_args()
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.render.image_settings.file_format = args.format
    scene.render.use_file_extension = True

    if 0.0 < args.scale_factor < 1.0:
        current_pct = int(scene.render.resolution_percentage or 100)
        scene.render.resolution_percentage = max(1, int(round(current_pct * args.scale_factor)))

    if args.device == "CPU":
        scene.cycles.device = "CPU"
        return

    prefs = bpy.context.preferences.addons.get("cycles")
    if prefs is None:
        print(
            "<<<DEVICE_UNAVAILABLE>>> Cycles addon preferences missing",
            file=sys.stderr,
            flush=True,
        )
        sys.exit(42)

    cycles_prefs = prefs.preferences
    try:
        cycles_prefs.compute_device_type = args.device
        cycles_prefs.get_devices()
    except Exception as exc:
        print(
            f"<<<DEVICE_UNAVAILABLE>>> Failed to select {args.device}: {exc}",
            file=sys.stderr,
            flush=True,
        )
        sys.exit(42)

    enabled_gpu = 0
    for dev in cycles_prefs.devices:
        if dev.type == args.device:
            dev.use = True
            enabled_gpu += 1
        else:
            dev.use = False

    if enabled_gpu == 0:
        print(
            f"<<<DEVICE_UNAVAILABLE>>> No active {args.device} GPU found",
            file=sys.stderr,
            flush=True,
        )
        sys.exit(42)

    scene.cycles.device = "GPU"

configure()
'''

_FORMAT_EXTENSIONS: dict[str, str] = {
    "PNG": ".png",
    "JPEG": ".jpg",
    "OPEN_EXR": ".exr",
    "OPEN_EXR_MULTILAYER": ".exr",
    "TIFF": ".tif",
    "BMP": ".bmp",
    "TARGA": ".tga",
    "TARGA_RAW": ".tga",
    "WEBP": ".webp",
}


@dataclass(frozen=True, slots=True)
class BlenderFrameRunResult:
    returncode: int
    stdout: str
    stderr: str
    wall_sec: float
    timed_out: bool
    output_file: Path | None


BlenderRunner = Callable[
    [list[str], float, Path, int],
    BlenderFrameRunResult,
]


def device_fallback_chain(preferred_device: str) -> list[str]:
    """Return ordered Cycles device fallback sequence: OPTIX -> CUDA -> CPU."""
    normalized = (preferred_device or "OPTIX").upper()
    if normalized == "OPTIX":
        return ["OPTIX", "CUDA", "CPU"]
    if normalized == "CUDA":
        return ["CUDA", "CPU"]
    return ["CPU"]


def is_gpu_or_vram_error(returncode: int, stdout: str, stderr: str) -> bool:
    """Detect whether a Blender failure should trigger GPU -> CUDA -> CPU fallback."""
    if returncode == DEVICE_UNAVAILABLE_EXIT_CODE:
        return True
    combined = f"{stdout}\n{stderr}".lower()
    return any(marker in combined for marker in _GPU_ERROR_MARKERS)


def extension_for_format(file_format: str) -> str:
    return _FORMAT_EXTENSIONS.get(file_format.upper(), ".png")


def build_render_command(
    *,
    blender_executable: str,
    blend_path: Path,
    config_script_path: Path,
    output_pattern: Path,
    frame_number: int,
    device: str,
    output_format: str,
    scale_factor: float = 1.0,
) -> list[str]:
    """Build hardened Blender render CLI command with mandatory security flags."""
    return [
        blender_executable,
        "--background",
        "--factory-startup",
        "--disable-autoexec",
        str(blend_path),
        "--python",
        str(config_script_path),
        "--render-output",
        str(output_pattern),
        "--render-frame",
        str(frame_number),
        "--",
        "--device",
        device,
        "--format",
        output_format,
        "--scale-factor",
        f"{scale_factor:.4f}",
    ]


def _find_rendered_frame(output_dir: Path, frame_number: int) -> Path | None:
    pattern_prefix = f"frame_{frame_number:06d}"
    for candidate in sorted(output_dir.iterdir()):
        if candidate.is_file() and candidate.name.startswith(pattern_prefix):
            return candidate
    # Fallback: check any newly generated file containing the frame number
    candidates = [
        p
        for p in sorted(output_dir.iterdir())
        if p.is_file() and str(frame_number) in p.stem
    ]
    return candidates[0] if candidates else None


def _default_blender_runner(
    cmd: list[str],
    timeout_sec: float,
    output_dir: Path,
    frame_number: int,
) -> BlenderFrameRunResult:
    started = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        stdout, stderr = proc.communicate(timeout=max(0.5, timeout_sec))
        wall_sec = round(time.monotonic() - started, 4)
        output_file = (
            _find_rendered_frame(output_dir, frame_number) if proc.returncode == 0 else None
        )
        return BlenderFrameRunResult(
            returncode=proc.returncode,
            stdout=stdout,
            stderr=stderr,
            wall_sec=wall_sec,
            timed_out=False,
            output_file=output_file,
        )
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
        wall_sec = round(time.monotonic() - started, 4)
        return BlenderFrameRunResult(
            returncode=-9,
            stdout=stdout or "",
            stderr=stderr or "",
            wall_sec=wall_sec,
            timed_out=True,
            output_file=None,
        )


def _download_file(client: httpx.Client, url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with client.stream("GET", url, timeout=300.0) as resp:
        resp.raise_for_status()
        with dest.open("wb") as fh:
            for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                fh.write(chunk)
    return dest


def _upload_file(
    client: httpx.Client,
    url: str,
    source: Path,
    content_type: str = "application/octet-stream",
) -> None:
    data = source.read_bytes()
    resp = client.put(
        url,
        content=data,
        headers={"Content-Type": content_type},
        timeout=300.0,
    )
    resp.raise_for_status()


def _post_callback(
    client: httpx.Client,
    callback_base_url: str,
    path: str,
    callback_token: str,
    body: dict[str, Any],
) -> None:
    url = f"{callback_base_url.rstrip('/')}/{path.lstrip('/')}"
    resp = client.post(
        url,
        json=body,
        headers={"Authorization": f"Bearer {callback_token}"},
        timeout=30.0,
    )
    resp.raise_for_status()


def _render_frame_with_fallback(
    *,
    blender_executable: str,
    blend_path: Path,
    config_script_path: Path,
    frame_dir: Path,
    frame_number: int,
    active_devices: list[str],
    output_format: str,
    scale_factor: float,
    remaining_sec: float,
    blender_runner: BlenderRunner,
) -> tuple[BlenderFrameRunResult, str]:
    """Run Blender for one frame trying OPTIX -> CUDA -> CPU on GPU/VRAM errors."""
    frame_dir.mkdir(parents=True, exist_ok=True)
    output_pattern = frame_dir / "frame_######"
    started = time.monotonic()

    last_result: BlenderFrameRunResult | None = None
    last_device = active_devices[0]

    for idx, device in enumerate(active_devices):
        elapsed = time.monotonic() - started
        left = remaining_sec - elapsed
        if left <= 0.5:
            return (
                BlenderFrameRunResult(
                    returncode=-9,
                    stdout="",
                    stderr="Budget cap exceeded before fallback retry.",
                    wall_sec=round(elapsed, 4),
                    timed_out=True,
                    output_file=None,
                ),
                device,
            )

        cmd = build_render_command(
            blender_executable=blender_executable,
            blend_path=blend_path,
            config_script_path=config_script_path,
            output_pattern=output_pattern,
            frame_number=frame_number,
            device=device,
            output_format=output_format,
            scale_factor=scale_factor,
        )
        logger.info(
            "Rendering frame %s with device=%s (budget_left=%.1fs)",
            frame_number,
            device,
            left,
        )
        result = blender_runner(cmd, left, frame_dir, frame_number)
        last_result = result
        last_device = device

        if result.timed_out:
            return result, device
        if result.returncode == 0 and result.output_file is not None:
            return result, device

        has_next = idx + 1 < len(active_devices)
        if has_next and is_gpu_or_vram_error(result.returncode, result.stdout, result.stderr):
            logger.warning(
                "Device %s failed for frame %s (rc=%s). Falling back to %s.",
                device,
                frame_number,
                result.returncode,
                active_devices[idx + 1],
            )
            continue
        return result, device

    assert last_result is not None
    return last_result, last_device


def execute_worker_payload(
    payload: dict[str, Any],
    *,
    http_client: httpx.Client | None = None,
    blender_runner: BlenderRunner = _default_blender_runner,
) -> dict[str, Any]:
    """Execute a preview or full render job payload using only presigned URLs."""
    job_id = str(payload["job_id"])
    mode = str(payload["mode"])  # "preview" | "full"
    blender_executable = str(payload.get("blender_executable", "blender"))
    preferred_device = str(payload.get("cycles_device", "OPTIX"))
    output_format = str(payload.get("effective_output_format", "PNG")).upper()
    scale_factor = float(payload.get("resolution_scale_factor", 1.0))
    is_still_preview = bool(payload.get("is_still_image", False)) and mode == "preview"
    budget_limit_sec = float(
        payload["timeout_seconds"] if mode == "preview" else payload["max_budget_sec"]
    )
    callback_base_url = str(payload["callback_base_url"])
    callback_token = str(payload["callback_token"])
    frames: list[dict[str, Any]] = list(payload.get("frames") or [])

    owns_client = http_client is None
    client = http_client or httpx.Client(follow_redirects=True)

    active_devices = device_fallback_chain(preferred_device)
    used_device = active_devices[0]
    pure_times: list[float] = []
    rendered_frames_count = 0
    reused_frames_count = 0

    try:
        with tempfile.TemporaryDirectory(prefix=f"rf_worker_{job_id}_") as tmp_root_str:
            tmp_root = Path(tmp_root_str)
            blend_path = tmp_root / "input.blend"
            config_script_path = tmp_root / "configure_cycles.py"
            config_script_path.write_text(_CONFIGURE_CYCLES_SCRIPT, encoding="utf-8")

            if mode == "full":
                _post_callback(
                    client,
                    callback_base_url,
                    "stage",
                    callback_token,
                    {"stage": "RENDERING"},
                )

            # Download input .blend via presigned URL (only if at least one frame needs rendering)
            needs_blender = any(not bool(f.get("already_rendered")) for f in frames)
            if needs_blender:
                _download_file(client, str(payload["blend_download_url"]), blend_path)

            package_dir = tmp_root / "package"
            package_dir.mkdir(parents=True, exist_ok=True)
            packaged_files: list[Path] = []

            # Start strict budget clock for rendering (overdraft = 0)
            render_clock_start = time.monotonic()

            for frame_spec in frames:
                frame_num = int(frame_spec["frame_number"])
                already_rendered = bool(frame_spec.get("already_rendered", False))

                # Full render frame reuse ("Teste que vira entrega")
                if mode == "full" and already_rendered and frame_spec.get("clean_download_url"):
                    ext = extension_for_format(output_format)
                    reused_path = package_dir / f"frame_{frame_num:06d}{ext}"
                    _download_file(client, str(frame_spec["clean_download_url"]), reused_path)
                    packaged_files.append(reused_path)
                    reused_frames_count += 1
                    logger.info(
                        "Reused already-rendered sample frame %s for job %s",
                        frame_num,
                        job_id,
                    )
                    continue

                elapsed_sec = time.monotonic() - render_clock_start
                remaining_sec = budget_limit_sec - elapsed_sec
                if remaining_sec <= 0.5:
                    outcome = "PAUSED_BUDGET_CAP" if mode == "full" else "FAILED"
                    msg = (
                        "Teto de tempo contratado atingido (overdraft = 0). "
                        f"{rendered_frames_count + reused_frames_count} frame(s) foram preservados."
                        if mode == "full"
                        else f"A geração de prévia excedeu o limite de {int(budget_limit_sec)}s."
                    )
                    _post_callback(
                        client,
                        callback_base_url,
                        "complete",
                        callback_token,
                        {
                            "mode": mode,
                            "outcome": outcome,
                            "pure_render_sec_list": pure_times,
                            "device_used": used_device,
                            "error_message": msg,
                        },
                    )
                    return {
                        "outcome": outcome,
                        "rendered_frames": rendered_frames_count,
                        "reused_frames": reused_frames_count,
                        "pure_render_sec_list": pure_times,
                        "device_used": used_device,
                    }

                frame_work_dir = tmp_root / f"f_{frame_num:06d}"
                # Render PNG for still preview when source format is EXR (Pillow compatibility)
                render_fmt = (
                    "PNG" if (is_still_preview and "EXR" in output_format) else output_format
                )

                result, chosen_device = _render_frame_with_fallback(
                    blender_executable=blender_executable,
                    blend_path=blend_path,
                    config_script_path=config_script_path,
                    frame_dir=frame_work_dir,
                    frame_number=frame_num,
                    active_devices=active_devices,
                    output_format=render_fmt,
                    scale_factor=scale_factor if is_still_preview else 1.0,
                    remaining_sec=remaining_sec,
                    blender_runner=blender_runner,
                )
                used_device = chosen_device
                # Stick to fallback device for subsequent frames in this job
                if chosen_device in active_devices:
                    active_devices = active_devices[active_devices.index(chosen_device) :]

                if result.timed_out:
                    outcome = "PAUSED_BUDGET_CAP" if mode == "full" else "FAILED"
                    msg = (
                        "Teto rígido de tempo contratado atingido durante a renderização "
                        f"do frame {frame_num} (overdraft = 0). "
                        "Os frames já concluídos foram preservados."
                        if mode == "full"
                        else (
                            f"Tempo limite da prévia ({int(budget_limit_sec)}s) "
                            f"atingido no frame {frame_num}."
                        )
                    )
                    _post_callback(
                        client,
                        callback_base_url,
                        "complete",
                        callback_token,
                        {
                            "mode": mode,
                            "outcome": outcome,
                            "pure_render_sec_list": pure_times,
                            "device_used": used_device,
                            "error_message": msg,
                        },
                    )
                    return {
                        "outcome": outcome,
                        "rendered_frames": rendered_frames_count,
                        "reused_frames": reused_frames_count,
                        "pure_render_sec_list": pure_times,
                        "device_used": used_device,
                    }

                if result.returncode != 0 or result.output_file is None:
                    err_excerpt = (result.stderr or result.stdout)[-400:].strip()
                    msg = f"Falha ao renderizar o frame {frame_num} no Cycles."
                    if err_excerpt:
                        logger.error("Blender render failure frame %s: %s", frame_num, err_excerpt)
                    _post_callback(
                        client,
                        callback_base_url,
                        "complete",
                        callback_token,
                        {
                            "mode": mode,
                            "outcome": "FAILED",
                            "pure_render_sec_list": pure_times,
                            "device_used": used_device,
                            "error_message": msg,
                        },
                    )
                    return {
                        "outcome": "FAILED",
                        "rendered_frames": rendered_frames_count,
                        "reused_frames": reused_frames_count,
                        "pure_render_sec_list": pure_times,
                        "device_used": used_device,
                    }

                parsed_timing = parse_pure_cycles_render_time(
                    result.stdout,
                    frame_number=frame_num,
                )
                pure_sec = (
                    parsed_timing.pure_render_sec
                    if parsed_timing is not None
                    else max(0.01, result.wall_sec)
                )
                pure_times.append(pure_sec)

                clean_key_reported: str | None = None
                watermarked_key_reported: str | None = None

                if mode == "preview":
                    if not is_still_preview and frame_spec.get("clean_upload_url"):
                        _upload_file(
                            client,
                            str(frame_spec["clean_upload_url"]),
                            result.output_file,
                        )
                        clean_key_reported = str(frame_spec.get("clean_key") or "")

                    if frame_spec.get("watermarked_upload_url"):
                        wm_path = frame_work_dir / f"preview_{frame_num:06d}.jpg"
                        create_watermarked_preview(result.output_file, wm_path)
                        _upload_file(
                            client,
                            str(frame_spec["watermarked_upload_url"]),
                            wm_path,
                            content_type="image/jpeg",
                        )
                        watermarked_key_reported = str(frame_spec.get("watermarked_key") or "")

                    frame_status = "PENDING" if is_still_preview else "RENDERED"
                    _post_callback(
                        client,
                        callback_base_url,
                        f"frames/{frame_num}",
                        callback_token,
                        {
                            "status": frame_status,
                            "is_sample": True,
                            "r2_clean_key": clean_key_reported,
                            "r2_watermarked_key": watermarked_key_reported,
                            "pure_render_sec": pure_sec,
                        },
                    )
                    rendered_frames_count += 1
                else:
                    # Full render mode: upload clean frame and keep for ZIP packaging
                    if frame_spec.get("clean_upload_url"):
                        _upload_file(
                            client,
                            str(frame_spec["clean_upload_url"]),
                            result.output_file,
                        )
                        clean_key_reported = str(frame_spec.get("clean_key") or "")

                    _post_callback(
                        client,
                        callback_base_url,
                        f"frames/{frame_num}",
                        callback_token,
                        {
                            "status": "RENDERED",
                            "is_sample": False,
                            "r2_clean_key": clean_key_reported,
                            "pure_render_sec": pure_sec,
                        },
                    )
                    dest_in_pkg = package_dir / f"frame_{frame_num:06d}{result.output_file.suffix}"
                    dest_in_pkg.write_bytes(result.output_file.read_bytes())
                    packaged_files.append(dest_in_pkg)
                    rendered_frames_count += 1

            # Finalize job
            output_zip_key: str | None = None
            if mode == "full":
                _post_callback(
                    client,
                    callback_base_url,
                    "stage",
                    callback_token,
                    {"stage": "PACKAGING"},
                )
                zip_path = tmp_root / f"render_{job_id}.zip"
                with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for file_path in sorted(packaged_files, key=lambda p: p.name):
                        zf.write(file_path, arcname=file_path.name)

                if payload.get("output_zip_upload_url"):
                    _upload_file(
                        client,
                        str(payload["output_zip_upload_url"]),
                        zip_path,
                        content_type="application/zip",
                    )
                    output_zip_key = str(payload.get("output_zip_key") or "")

            _post_callback(
                client,
                callback_base_url,
                "complete",
                callback_token,
                {
                    "mode": mode,
                    "outcome": "COMPLETED",
                    "pure_render_sec_list": pure_times,
                    "output_zip_key": output_zip_key,
                    "device_used": used_device,
                },
            )
            return {
                "outcome": "COMPLETED",
                "rendered_frames": rendered_frames_count,
                "reused_frames": reused_frames_count,
                "pure_render_sec_list": pure_times,
                "output_zip_key": output_zip_key,
                "device_used": used_device,
            }
    except Exception as exc:
        logger.exception("Unexpected worker error for job %s", job_id)
        try:
            _post_callback(
                client,
                callback_base_url,
                "complete",
                callback_token,
                {
                    "mode": mode,
                    "outcome": "FAILED",
                    "pure_render_sec_list": pure_times,
                    "device_used": used_device,
                    "error_message": f"Erro inesperado no worker de renderização: {exc}",
                },
            )
        except Exception:
            logger.exception("Failed to send failure callback for job %s", job_id)
        return {
            "outcome": "FAILED",
            "rendered_frames": rendered_frames_count,
            "reused_frames": reused_frames_count,
            "pure_render_sec_list": pure_times,
            "device_used": used_device,
        }
    finally:
        if owns_client:
            client.close()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    )
    parser = argparse.ArgumentParser(description="Isolated Blender Cycles Render Worker")
    parser.add_argument("--payload", required=True, help="Path to JSON payload file")
    parser.add_argument(
        "--delete-payload",
        action="store_true",
        help="Delete payload file after reading it",
    )
    args = parser.parse_args()

    payload_path = Path(args.payload)
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    if args.delete_payload:
        payload_path.unlink(missing_ok=True)

    result = execute_worker_payload(payload)
    logger.info("Worker finished job %s with outcome=%s", payload.get("job_id"), result["outcome"])


if __name__ == "__main__":
    main()
