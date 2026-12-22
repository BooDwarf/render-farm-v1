"""Isolated Blender Cycles render worker.

SECURITY INVARIANT:
This module NEVER imports `app.*`, SQLAlchemy, or boto3, and NEVER reads
DATABASE_URL, Pix keys, or R2 master credentials. It operates strictly on
job-scoped presigned URLs and an ephemeral HMAC callback token.

Can be executed as a standalone process (LocalProvider), inside Modal.com
(ModalProvider), or inside any Docker GPU host (HttpRenderProvider).
"""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import tempfile
import threading
import time
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

import httpx

from worker.cycles_parser import parse_pure_cycles_render_time
from worker.watermark import create_watermarked_preview

logger = logging.getLogger("render_worker")

DEVICE_UNAVAILABLE_EXIT_CODE = 42
DEVICE_UNAVAILABLE_MARKER = "<<<DEVICE_UNAVAILABLE>>>"
DEFAULT_MAX_OUTPUT_ZIP_BYTES = 4_800_000_000  # 4.8 GB (under S3/R2 5 GB single-PUT limit)
UPLOAD_CHUNK_SIZE = 256 * 1024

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
import time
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
    parser.add_argument("--frames-file", default="")
    parser.add_argument("--output-dir", default="")
    return parser.parse_args(argv)

def report_render_seconds():
    """Time each render ourselves: what Cycles prints changes between Blender versions."""
    started = []

    def before(*_):
        started[:] = [time.perf_counter()]

    def after(*_):
        if started:
            print("<<<RENDER_SEC %.4f>>>" % (time.perf_counter() - started.pop()), flush=True)

    bpy.app.handlers.render_pre.append(before)
    bpy.app.handlers.render_post.append(after)

def configure():
    args = parse_args()
    report_render_seconds()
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

FRAME_DONE_MARKER = "<<<FRAME_DONE"
FRAME_ERROR_MARKER = "<<<FRAME_ERROR"
FRAME_ERROR_EXIT_CODE = 70

# Batch driver: same device/format config as above, then renders every frame from a
# JSON list inside ONE Blender process (persistent data keeps BVH/textures loaded).
# Prints a sentinel per finished frame so the parent can upload + report it right away.
_BATCH_DRIVER_TAIL = r'''
import json
import os

def render_batch():
    args = parse_args()
    with open(args.frames_file, "r", encoding="utf-8") as fh:
        frames = [int(n) for n in json.load(fh)]
    scene = bpy.context.scene
    if len(frames) > 1:
        scene.render.use_persistent_data = True
    for n in frames:
        try:
            scene.frame_set(n)
            scene.render.filepath = os.path.join(args.output_dir, "frame_%06d" % n)
            bpy.ops.render.render(write_still=True)
        except Exception as exc:
            msg = str(exc).replace("\n", " ")
            print("<<<FRAME_ERROR %d|%s>>>" % (n, msg), flush=True)
            sys.exit(70)
        print("<<<FRAME_DONE %d>>>" % n, flush=True)

configure()
render_batch()
'''

_RENDER_DRIVER_SCRIPT = (
    _CONFIGURE_CYCLES_SCRIPT.rstrip().removesuffix("configure()")
    + _BATCH_DRIVER_TAIL
)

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


def device_fallback_chain(preferred_device: str, *, strict_gpu: bool = False) -> list[str]:
    """Return ordered Cycles device fallback sequence.

    When strict_gpu=True (cloud GPU nodes), never silently fall back to CPU so a
    VRAM error fails fast instead of burning GPU billing on CPU rendering.
    """
    normalized = (preferred_device or "OPTIX").upper()
    if normalized == "OPTIX":
        return ["OPTIX", "CUDA"] if strict_gpu else ["OPTIX", "CUDA", "CPU"]
    if normalized == "CUDA":
        return ["CUDA"] if strict_gpu else ["CUDA", "CPU"]
    return ["CPU"]


def is_gpu_or_vram_error(returncode: int, stdout: str, stderr: str) -> bool:
    """Detect whether a Blender failure is a GPU/VRAM error."""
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
    """Return the file rendered for `frame_number`, matching the exact stem only.

    Exact `frame_{n:06d}` matching prevents frame 1 from picking up
    `frame_000011.png` (the old substring fallback was ambiguous).
    """
    if not output_dir.is_dir():
        return None
    exact_stem = f"frame_{frame_number:06d}"
    for candidate in sorted(output_dir.iterdir()):
        if candidate.is_file() and candidate.stem == exact_stem:
            return candidate
    return None


def build_batch_render_command(
    *,
    blender_executable: str,
    blend_path: Path,
    driver_script_path: Path,
    frames_file: Path,
    output_dir: Path,
    device: str,
    output_format: str,
    scale_factor: float = 1.0,
) -> list[str]:
    """Build the persistent-batch Blender command.

    Same mandatory hardening flags as build_render_command. No --render-frame:
    the embedded batch driver loops over frames_file inside ONE process with
    render.use_persistent_data enabled and writes into output_dir itself.
    """
    return [
        blender_executable,
        "--background",
        "--factory-startup",
        "--disable-autoexec",
        str(blend_path),
        "--python",
        str(driver_script_path),
        "--",
        "--device",
        device,
        "--format",
        output_format,
        "--scale-factor",
        f"{scale_factor:.4f}",
        "--frames-file",
        str(frames_file),
        "--output-dir",
        str(output_dir),
    ]


@dataclass(frozen=True, slots=True)
class BatchFrameEvent:
    """One finished frame inside a persistent batch process."""

    frame_number: int
    output_file: Path | None
    wall_sec: float
    stdout_chunk: str


@dataclass(frozen=True, slots=True)
class BatchRunResult:
    returncode: int
    stdout: str
    stderr: str
    wall_sec: float
    timed_out: bool
    budget_exhausted: bool
    completed_frames: list[int]
    failed_frame: int | None
    error_message: str


# Injectable batch runner (same keyword contract as run_batch_render) so tests can
# exercise the batch branch without spawning a real Blender subprocess.
BatchRunner = Callable[..., BatchRunResult]


def _terminate_process(proc: subprocess.Popen) -> None:
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            logger.exception("Failed to kill batch render process")


class RenderCancelled(Exception):
    """The job was cancelled from outside; Blender was stopped and nothing else is reported."""


def _stop_when_cancelled(proc: subprocess.Popen, cancel_event: threading.Event | None) -> None:
    """Watch `cancel_event` in the background and stop Blender as soon as it is set."""
    if cancel_event is None:
        return

    def _watch() -> None:
        while proc.poll() is None:
            if cancel_event.wait(0.5):
                _terminate_process(proc)
                return

    threading.Thread(target=_watch, daemon=True).start()


def _raise_if_cancelled(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise RenderCancelled


def run_batch_render(
    command: list[str],
    *,
    output_dir: Path,
    timeout_sec: float,
    on_frame: Callable[[BatchFrameEvent], None] | None = None,
    deadline_monotonic: float | None = None,
    cancel_event: threading.Event | None = None,
) -> BatchRunResult:
    """Run one persistent Blender process and stream per-frame sentinels.

    Calls on_frame as soon as each `<<<FRAME_DONE n>>>` is seen, so uploads and
    callbacks happen while the next frame is still rendering. Stops the process
    when deadline_monotonic passes, so the budget cap cannot overdraft.
    """
    started = time.monotonic()
    collected: list[str] = []
    chunk: list[str] = []
    completed: list[int] = []
    failed_frame: int | None = None
    error_message = ""
    timed_out = False
    budget_exhausted = False
    last_frame_at = started

    proc = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    _stop_when_cancelled(proc, cancel_event)

    # Watchdog: a silent Blender (long frame, no stdout) must still be killed
    # exactly at the budget/timeout, otherwise overdraft > 0.
    kill_at = started + timeout_sec
    if deadline_monotonic is not None:
        kill_at = min(kill_at, deadline_monotonic)
    watchdog_fired = threading.Event()

    def _watchdog() -> None:
        watchdog_fired.set()
        _terminate_process(proc)

    timer = threading.Timer(max(0.0, kill_at - time.monotonic()), _watchdog)
    timer.daemon = True
    timer.start()

    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            collected.append(raw_line)
            chunk.append(raw_line)
            line = raw_line.strip()

            if line.startswith(FRAME_ERROR_MARKER):
                body = line[len(FRAME_ERROR_MARKER) :].strip().removesuffix(">>>")
                num, _, msg = body.partition("|")
                try:
                    failed_frame = int(num.strip())
                except ValueError:
                    failed_frame = None
                error_message = msg.strip()
                break

            if line.startswith(FRAME_DONE_MARKER):
                body = line[len(FRAME_DONE_MARKER) :].strip().removesuffix(">>>")
                try:
                    frame_number = int(body.strip())
                except ValueError:
                    continue
                now = time.monotonic()
                event = BatchFrameEvent(
                    frame_number=frame_number,
                    output_file=_find_rendered_frame(output_dir, frame_number),
                    wall_sec=now - last_frame_at,
                    stdout_chunk="".join(chunk),
                )
                chunk = []
                last_frame_at = now
                completed.append(frame_number)
                if on_frame is not None:
                    on_frame(event)

            now = time.monotonic()
            if deadline_monotonic is not None and now >= deadline_monotonic:
                budget_exhausted = True
                break
            if now - started >= timeout_sec:
                timed_out = True
                break
    finally:
        timer.cancel()
        if proc.poll() is None:
            _terminate_process(proc)

    if watchdog_fired.is_set() and not (timed_out or budget_exhausted):
        if deadline_monotonic is not None and deadline_monotonic <= started + timeout_sec:
            budget_exhausted = True
        else:
            timed_out = True

    returncode = proc.poll()
    if returncode is None:
        returncode = -1
    stdout_text = "".join(collected)
    if failed_frame is not None and not error_message:
        error_message = f"Frame {failed_frame} falhou durante a renderizacao em lote"

    return BatchRunResult(
        returncode=int(returncode),
        stdout=stdout_text,
        stderr="",
        wall_sec=time.monotonic() - started,
        timed_out=timed_out,
        budget_exhausted=budget_exhausted,
        completed_frames=completed,
        failed_frame=failed_frame,
        error_message=error_message,
    )


def _default_blender_runner(
    cmd: list[str],
    timeout_sec: float,
    output_dir: Path,
    frame_number: int,
    cancel_event: threading.Event | None = None,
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
    _stop_when_cancelled(proc, cancel_event)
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


def _is_retryable_http_exc(exc: Exception) -> bool:
    if isinstance(exc, httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code == 429 or exc.response.status_code >= 500
    return False


def _retry_http(
    operation: Callable[[], Any],
    *,
    max_attempts: int = 3,
    backoff_base_sec: float = 1.0,
    op_name: str = "http_request",
) -> Any:
    """Retry transient network / 5xx / 429 errors (e.g. cold-start API or R2 hiccups)."""
    last_exc: Exception | None = None
    attempts = max(1, max_attempts)
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except Exception as exc:
            last_exc = exc
            if attempt >= attempts or not _is_retryable_http_exc(exc):
                raise
            delay = backoff_base_sec * (2 ** (attempt - 1))
            logger.warning(
                "Transient error in %s (attempt %s/%s): %s. Retrying in %.2fs.",
                op_name,
                attempt,
                attempts,
                exc,
                delay,
            )
            if delay > 0:
                time.sleep(delay)
    assert last_exc is not None
    raise last_exc


def _file_chunk_iterator(path: Path, chunk_size: int = UPLOAD_CHUNK_SIZE) -> Iterator[bytes]:
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            yield chunk


def _download_file(
    client: httpx.Client,
    url: str,
    dest: Path,
    *,
    max_attempts: int = 3,
    backoff_base_sec: float = 1.0,
) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)

    def _do() -> Path:
        with client.stream("GET", url, timeout=300.0) as resp:
            resp.raise_for_status()
            with dest.open("wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=UPLOAD_CHUNK_SIZE):
                    fh.write(chunk)
        return dest

    return _retry_http(
        _do,
        max_attempts=max_attempts,
        backoff_base_sec=backoff_base_sec,
        op_name="download_file",
    )


def _upload_file(
    client: httpx.Client,
    url: str,
    source: Path,
    content_type: str = "application/octet-stream",
    *,
    max_attempts: int = 3,
    backoff_base_sec: float = 1.0,
) -> None:
    """Stream file upload from disk (never loads multi-GB zips into RAM) with retry."""
    file_size = source.stat().st_size

    def _do() -> None:
        resp = client.put(
            url,
            content=_file_chunk_iterator(source),
            headers={
                "Content-Type": content_type,
                "Content-Length": str(file_size),
            },
            timeout=300.0,
        )
        resp.raise_for_status()

    _retry_http(
        _do,
        max_attempts=max_attempts,
        backoff_base_sec=backoff_base_sec,
        op_name="upload_file",
    )


def _post_callback(
    client: httpx.Client,
    callback_base_url: str,
    path: str,
    callback_token: str,
    body: dict[str, Any],
    *,
    max_attempts: int = 3,
    backoff_base_sec: float = 1.0,
) -> None:
    url = f"{callback_base_url.rstrip('/')}/{path.lstrip('/')}"

    def _do() -> None:
        resp = client.post(
            url,
            json=body,
            headers={"Authorization": f"Bearer {callback_token}"},
            timeout=30.0,
        )
        resp.raise_for_status()

    _retry_http(
        _do,
        max_attempts=max_attempts,
        backoff_base_sec=backoff_base_sec,
        op_name=f"callback:{path}",
    )


def _package_and_upload_zip(
    *,
    client: httpx.Client,
    job_id: str,
    tmp_root: Path,
    packaged_files: list[Path],
    payload: dict[str, Any],
    max_zip_bytes: int,
    http_retries: int,
    http_backoff_sec: float,
) -> str | None:
    """Assemble and stream-upload output ZIP (used for COMPLETED and partial PAUSED_BUDGET_CAP)."""
    upload_url = payload.get("output_zip_upload_url")
    if not packaged_files or not upload_url:
        return None

    zip_path = tmp_root / f"render_{job_id}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(packaged_files, key=lambda p: p.name):
            zf.write(file_path, arcname=file_path.name)

    zip_size = zip_path.stat().st_size
    if max_zip_bytes > 0 and zip_size > max_zip_bytes:
        raise ValueError(
            f"O arquivo .zip final ({zip_size} bytes) excedeu o limite máximo suportado "
            f"de {max_zip_bytes} bytes para upload."
        )

    _upload_file(
        client,
        str(upload_url),
        zip_path,
        content_type="application/zip",
        max_attempts=http_retries,
        backoff_base_sec=http_backoff_sec,
    )
    return str(payload.get("output_zip_key") or "") or None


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
    frame_transient_retries: int = 1,
) -> tuple[BlenderFrameRunResult, str]:
    """Run Blender for one frame with device fallback and 1 transient retry on non-GPU errors."""
    frame_dir.mkdir(parents=True, exist_ok=True)
    output_pattern = frame_dir / "frame_######"
    started = time.monotonic()

    last_result: BlenderFrameRunResult | None = None
    last_device = active_devices[0]

    for idx, device in enumerate(active_devices):
        attempts_left = max(0, frame_transient_retries)
        while True:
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

            if is_gpu_or_vram_error(result.returncode, result.stdout, result.stderr):
                has_next = idx + 1 < len(active_devices)
                if has_next:
                    logger.warning(
                        "Device %s failed for frame %s (rc=%s). Falling back to %s.",
                        device,
                        frame_number,
                        result.returncode,
                        active_devices[idx + 1],
                    )
                    break
                return result, device

            # Non-GPU error: retry the single frame once if budget allows
            if attempts_left > 0 and (remaining_sec - (time.monotonic() - started)) > 5.0:
                attempts_left -= 1
                logger.warning(
                    "Frame %s failed (rc=%s); retrying frame once on device=%s.",
                    frame_number,
                    result.returncode,
                    device,
                )
                continue

            return result, device

    assert last_result is not None
    return last_result, last_device


def _handle_completed_frame(
    *,
    client: httpx.Client,
    frame_spec: dict[str, Any],
    frame_num: int,
    output_file: Path,
    stdout: str,
    wall_sec: float,
    mode: str,
    is_still_preview: bool,
    frame_work_dir: Path,
    package_dir: Path,
    packaged_files: list[Path],
    pure_times: list[float],
    overhead_times: list[float],
    callback_base_url: str,
    callback_token: str,
    http_retries: int,
    http_backoff_sec: float,
) -> None:
    """Upload, report and package one finished frame.

    Shared by the single-frame loop and the persistent-batch on_frame callback so
    both paths produce identical uploads, callbacks and package contents.
    """
    parsed_timing = parse_pure_cycles_render_time(stdout, frame_number=frame_num)
    pure_sec = (
        parsed_timing.pure_render_sec
        if parsed_timing is not None
        else max(0.01, wall_sec)
    )
    overhead_sec = max(0.0, round(wall_sec - pure_sec, 4))
    pure_times.append(pure_sec)
    overhead_times.append(overhead_sec)

    clean_key_reported: str | None = None
    watermarked_key_reported: str | None = None

    if mode == "preview":
        if not is_still_preview and frame_spec.get("clean_upload_url"):
            _upload_file(
                client,
                str(frame_spec["clean_upload_url"]),
                output_file,
                max_attempts=http_retries,
                backoff_base_sec=http_backoff_sec,
            )
            clean_key_reported = str(frame_spec.get("clean_key") or "")

        if frame_spec.get("watermarked_upload_url"):
            wm_path = frame_work_dir / f"preview_{frame_num:06d}.jpg"
            create_watermarked_preview(output_file, wm_path)
            _upload_file(
                client,
                str(frame_spec["watermarked_upload_url"]),
                wm_path,
                content_type="image/jpeg",
                max_attempts=http_retries,
                backoff_base_sec=http_backoff_sec,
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
                "overhead_sec": overhead_sec,
            },
            max_attempts=http_retries,
            backoff_base_sec=http_backoff_sec,
        )
    else:
        if frame_spec.get("clean_upload_url"):
            _upload_file(
                client,
                str(frame_spec["clean_upload_url"]),
                output_file,
                max_attempts=http_retries,
                backoff_base_sec=http_backoff_sec,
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
                "overhead_sec": overhead_sec,
            },
            max_attempts=http_retries,
            backoff_base_sec=http_backoff_sec,
        )
        dest_in_pkg = package_dir / f"frame_{frame_num:06d}{output_file.suffix}"
        dest_in_pkg.write_bytes(output_file.read_bytes())
        packaged_files.append(dest_in_pkg)


def execute_worker_payload(
    payload: dict[str, Any],
    *,
    http_client: httpx.Client | None = None,
    blender_runner: BlenderRunner = _default_blender_runner,
    batch_runner: BatchRunner | None = None,
    http_retries: int = 3,
    http_backoff_sec: float = 0.5,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Execute a preview or full render job payload using only presigned URLs.

    Setting `cancel_event` stops Blender and returns the outcome CANCELLED without a
    completion callback: whoever cancelled already knows and has settled the job.
    """
    job_id = str(payload["job_id"])
    mode = str(payload["mode"])  # "preview" | "full"
    blender_executable = str(payload.get("blender_executable", "blender"))
    preferred_device = str(payload.get("cycles_device", "OPTIX"))
    strict_gpu = bool(payload.get("strict_gpu", False))
    max_zip_bytes = int(payload.get("max_output_zip_bytes", DEFAULT_MAX_OUTPUT_ZIP_BYTES))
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

    if cancel_event is not None:
        if blender_runner is _default_blender_runner:
            batch_runner = batch_runner or partial(run_batch_render, cancel_event=cancel_event)
        blender_runner = partial(blender_runner, cancel_event=cancel_event)

    active_devices = device_fallback_chain(preferred_device, strict_gpu=strict_gpu)
    used_device = active_devices[0]
    pure_times: list[float] = []
    overhead_times: list[float] = []
    rendered_frames_count = 0
    reused_frames_count = 0

    try:
        with tempfile.TemporaryDirectory(prefix=f"rf_worker_{job_id}_") as tmp_root_str:
            tmp_root = Path(tmp_root_str)
            blend_path = tmp_root / "input.blend"
            config_script_path = tmp_root / "configure_cycles.py"
            config_script_path.write_text(_CONFIGURE_CYCLES_SCRIPT, encoding="utf-8")
            render_driver_path = tmp_root / "render_driver.py"
            render_driver_path.write_text(_RENDER_DRIVER_SCRIPT, encoding="utf-8")

            if mode == "full":
                _post_callback(
                    client,
                    callback_base_url,
                    "stage",
                    callback_token,
                    {"stage": "RENDERING"},
                    max_attempts=http_retries,
                    backoff_base_sec=http_backoff_sec,
                )

            needs_blender = any(not bool(f.get("already_rendered")) for f in frames)
            if needs_blender:
                _download_file(
                    client,
                    str(payload["blend_download_url"]),
                    blend_path,
                    max_attempts=http_retries,
                    backoff_base_sec=http_backoff_sec,
                )

            package_dir = tmp_root / "package"
            package_dir.mkdir(parents=True, exist_ok=True)
            packaged_files: list[Path] = []

            render_clock_start = time.monotonic()

            # Reused sample frames are downloaded BEFORE any rendering starts so an
            # early budget-cap return still packages them into the partial ZIP.
            reused_nums: set[int] = set()
            if mode == "full":
                for reuse_spec in frames:
                    if not (
                        reuse_spec.get("already_rendered")
                        and reuse_spec.get("clean_download_url")
                    ):
                        continue
                    reuse_num = int(reuse_spec["frame_number"])
                    reused_path = (
                        package_dir
                        / f"frame_{reuse_num:06d}{extension_for_format(output_format)}"
                    )
                    _download_file(
                        client,
                        str(reuse_spec["clean_download_url"]),
                        reused_path,
                        max_attempts=http_retries,
                        backoff_base_sec=http_backoff_sec,
                    )
                    packaged_files.append(reused_path)
                    reused_frames_count += 1
                    reused_nums.add(reuse_num)
                    logger.info(
                        "Reused already-rendered sample frame %s for job %s",
                        reuse_num,
                        job_id,
                    )

            batch_completed: set[int] = set()
            use_batch = batch_runner is not None or blender_runner is _default_blender_runner
            if use_batch:
                run_batch = batch_runner or run_batch_render
                render_specs = [
                    f for f in frames if int(f["frame_number"]) not in reused_nums
                ]
                if render_specs:
                    spec_by_num = {int(f["frame_number"]): f for f in render_specs}
                    batch_out = tmp_root / "batch_out"
                    batch_out.mkdir(parents=True, exist_ok=True)
                    frames_file = tmp_root / "batch_frames.json"

                    batch_fmt = (
                        "PNG"
                        if (is_still_preview and "EXR" in output_format)
                        else output_format
                    )

                    def _on_batch_frame(ev: BatchFrameEvent) -> None:
                        nonlocal rendered_frames_count
                        if ev.output_file is None:
                            return
                        spec = spec_by_num.get(ev.frame_number)
                        if spec is None:
                            return
                        fwd = tmp_root / f"f_{ev.frame_number:06d}"
                        fwd.mkdir(parents=True, exist_ok=True)
                        _handle_completed_frame(
                            client=client,
                            frame_spec=spec,
                            frame_num=ev.frame_number,
                            output_file=ev.output_file,
                            stdout=ev.stdout_chunk,
                            wall_sec=ev.wall_sec,
                            mode=mode,
                            is_still_preview=is_still_preview,
                            frame_work_dir=fwd,
                            package_dir=package_dir,
                            packaged_files=packaged_files,
                            pure_times=pure_times,
                            overhead_times=overhead_times,
                            callback_base_url=callback_base_url,
                            callback_token=callback_token,
                            http_retries=http_retries,
                            http_backoff_sec=http_backoff_sec,
                        )
                        batch_completed.add(ev.frame_number)
                        rendered_frames_count += 1

                    # Device fallback in batch mode: each device is tried at most once
                    # and only the frames still unrendered are retried on the next one.
                    device_chain = list(active_devices)
                    batch_result: BatchRunResult | None = None
                    device_idx = 0
                    gpu_chain_exhausted = False

                    for idx, batch_device in enumerate(device_chain):
                        device_idx = idx
                        pending = [
                            n for n in sorted(spec_by_num) if n not in batch_completed
                        ]
                        if not pending:
                            break

                        elapsed_batch = time.monotonic() - render_clock_start
                        remaining_batch = budget_limit_sec - elapsed_batch
                        if remaining_batch <= 0.5:
                            batch_result = BatchRunResult(
                                returncode=-9,
                                stdout="",
                                stderr="",
                                wall_sec=round(elapsed_batch, 4),
                                timed_out=False,
                                budget_exhausted=True,
                                completed_frames=[],
                                failed_frame=None,
                                error_message="Budget cap reached before batch render.",
                            )
                            break

                        frames_file.write_text(json.dumps(pending), encoding="utf-8")
                        batch_cmd = build_batch_render_command(
                            blender_executable=blender_executable,
                            blend_path=blend_path,
                            driver_script_path=render_driver_path,
                            frames_file=frames_file,
                            output_dir=batch_out,
                            device=batch_device,
                            output_format=batch_fmt,
                            scale_factor=scale_factor if is_still_preview else 1.0,
                        )
                        used_device = batch_device
                        batch_result = run_batch(
                            batch_cmd,
                            output_dir=batch_out,
                            timeout_sec=remaining_batch,
                            on_frame=_on_batch_frame,
                            deadline_monotonic=render_clock_start + budget_limit_sec,
                        )
                        _raise_if_cancelled(cancel_event)

                        if batch_result.budget_exhausted or batch_result.timed_out:
                            break
                        if batch_result.returncode == 0 and batch_result.failed_frame is None:
                            break
                        if not is_gpu_or_vram_error(
                            batch_result.returncode,
                            f"{batch_result.stdout}\n{batch_result.error_message}",
                            batch_result.stderr,
                        ):
                            break
                        if idx + 1 < len(device_chain):
                            logger.warning(
                                "Batch device %s failed for job %s (rc=%s). "
                                "Retrying remaining frames on %s.",
                                batch_device,
                                job_id,
                                batch_result.returncode,
                                device_chain[idx + 1],
                            )
                            continue
                        gpu_chain_exhausted = True

                    # Never retry an already-failed device in the per-frame loop.
                    active_devices = device_chain[device_idx:]

                    if gpu_chain_exhausted and batch_result is not None:
                        gpu_msg = batch_result.error_message or (
                            "Falha de GPU/VRAM: nenhum dispositivo disponível na cadeia "
                            f"{'/'.join(device_chain)}."
                        )
                        _post_callback(
                            client,
                            callback_base_url,
                            "complete",
                            callback_token,
                            {
                                "mode": mode,
                                "outcome": "FAILED",
                                "pure_render_sec_list": pure_times,
                                "per_frame_overhead_sec_list": overhead_times,
                                "output_zip_key": None,
                                "device_used": used_device,
                                "error_message": gpu_msg,
                            },
                            max_attempts=http_retries,
                            backoff_base_sec=http_backoff_sec,
                        )
                        return {
                            "outcome": "FAILED",
                            "rendered_frames": rendered_frames_count,
                            "reused_frames": reused_frames_count,
                            "pure_render_sec_list": pure_times,
                            "per_frame_overhead_sec_list": overhead_times,
                            "output_zip_key": None,
                            "device_used": used_device,
                        }

                    if batch_result is not None and (
                        batch_result.budget_exhausted or batch_result.timed_out
                    ):
                        outcome = "PAUSED_BUDGET_CAP" if mode == "full" else "FAILED"
                        partial_zip_key = None
                        if mode == "full" and packaged_files:
                            try:
                                partial_zip_key = _package_and_upload_zip(
                                    client=client,
                                    job_id=job_id,
                                    tmp_root=tmp_root,
                                    packaged_files=packaged_files,
                                    payload=payload,
                                    max_zip_bytes=max_zip_bytes,
                                    http_retries=http_retries,
                                    http_backoff_sec=http_backoff_sec,
                                )
                            except Exception:
                                logger.exception(
                                    "Failed to package partial zip for job %s", job_id
                                )
                        msg = (
                            "Teto rígido de tempo contratado atingido durante a "
                            "renderização em lote (overdraft = 0). "
                            "Os frames já concluídos foram preservados."
                            if mode == "full"
                            else (
                                "A geração de prévia excedeu o limite de "
                                f"{int(budget_limit_sec)}s."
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
                                "per_frame_overhead_sec_list": overhead_times,
                                "output_zip_key": partial_zip_key,
                                "device_used": used_device,
                                "error_message": msg,
                            },
                            max_attempts=http_retries,
                            backoff_base_sec=http_backoff_sec,
                        )
                        return {
                            "outcome": outcome,
                            "rendered_frames": rendered_frames_count,
                            "reused_frames": reused_frames_count,
                            "pure_render_sec_list": pure_times,
                            "per_frame_overhead_sec_list": overhead_times,
                            "output_zip_key": partial_zip_key,
                            "device_used": used_device,
                        }
                    # Frame error / non-zero exit: fall through so the per-frame
                    # loop re-renders only the frames the batch did not finish,
                    # keeping device fallback and detailed error reporting intact.

            for frame_spec in frames:
                frame_num = int(frame_spec["frame_number"])
                already_rendered = bool(frame_spec.get("already_rendered", False))

                if frame_num in batch_completed or frame_num in reused_nums:
                    continue

                if mode == "full" and already_rendered and frame_spec.get("clean_download_url"):
                    # Already downloaded into packaged_files before the batch render.
                    continue

                elapsed_sec = time.monotonic() - render_clock_start
                remaining_sec = budget_limit_sec - elapsed_sec
                if remaining_sec <= 0.5:
                    outcome = "PAUSED_BUDGET_CAP" if mode == "full" else "FAILED"
                    partial_zip_key: str | None = None
                    if mode == "full" and packaged_files:
                        try:
                            partial_zip_key = _package_and_upload_zip(
                                client=client,
                                job_id=job_id,
                                tmp_root=tmp_root,
                                packaged_files=packaged_files,
                                payload=payload,
                                max_zip_bytes=max_zip_bytes,
                                http_retries=http_retries,
                                http_backoff_sec=http_backoff_sec,
                            )
                        except Exception:
                            logger.exception("Failed to package partial zip for job %s", job_id)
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
                            "per_frame_overhead_sec_list": overhead_times,
                            "output_zip_key": partial_zip_key,
                            "device_used": used_device,
                            "error_message": msg,
                        },
                        max_attempts=http_retries,
                        backoff_base_sec=http_backoff_sec,
                    )
                    return {
                        "outcome": outcome,
                        "rendered_frames": rendered_frames_count,
                        "reused_frames": reused_frames_count,
                        "pure_render_sec_list": pure_times,
                        "per_frame_overhead_sec_list": overhead_times,
                        "output_zip_key": partial_zip_key,
                        "device_used": used_device,
                    }

                frame_work_dir = tmp_root / f"f_{frame_num:06d}"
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
                _raise_if_cancelled(cancel_event)
                used_device = chosen_device
                if chosen_device in active_devices:
                    active_devices = active_devices[active_devices.index(chosen_device) :]

                if result.timed_out:
                    outcome = "PAUSED_BUDGET_CAP" if mode == "full" else "FAILED"
                    partial_zip_key = None
                    if mode == "full" and packaged_files:
                        try:
                            partial_zip_key = _package_and_upload_zip(
                                client=client,
                                job_id=job_id,
                                tmp_root=tmp_root,
                                packaged_files=packaged_files,
                                payload=payload,
                                max_zip_bytes=max_zip_bytes,
                                http_retries=http_retries,
                                http_backoff_sec=http_backoff_sec,
                            )
                        except Exception:
                            logger.exception("Failed to package partial zip for job %s", job_id)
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
                            "per_frame_overhead_sec_list": overhead_times,
                            "output_zip_key": partial_zip_key,
                            "device_used": used_device,
                            "error_message": msg,
                        },
                        max_attempts=http_retries,
                        backoff_base_sec=http_backoff_sec,
                    )
                    return {
                        "outcome": outcome,
                        "rendered_frames": rendered_frames_count,
                        "reused_frames": reused_frames_count,
                        "pure_render_sec_list": pure_times,
                        "per_frame_overhead_sec_list": overhead_times,
                        "output_zip_key": partial_zip_key,
                        "device_used": used_device,
                    }

                if result.returncode != 0 or result.output_file is None:
                    err_excerpt = (result.stderr or result.stdout)[-400:].strip()
                    if strict_gpu and is_gpu_or_vram_error(
                        result.returncode, result.stdout, result.stderr
                    ):
                        msg = (
                            f"A cena excedeu a memória da GPU (VRAM) no frame {frame_num}. "
                            "Reduza texturas, subdivisões ou resolução e tente novamente."
                        )
                    else:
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
                            "per_frame_overhead_sec_list": overhead_times,
                            "device_used": used_device,
                            "error_message": msg,
                        },
                        max_attempts=http_retries,
                        backoff_base_sec=http_backoff_sec,
                    )
                    return {
                        "outcome": "FAILED",
                        "rendered_frames": rendered_frames_count,
                        "reused_frames": reused_frames_count,
                        "pure_render_sec_list": pure_times,
                        "per_frame_overhead_sec_list": overhead_times,
                        "device_used": used_device,
                    }

                _handle_completed_frame(
                    client=client,
                    frame_spec=frame_spec,
                    frame_num=frame_num,
                    output_file=result.output_file,
                    stdout=result.stdout,
                    wall_sec=result.wall_sec,
                    mode=mode,
                    is_still_preview=is_still_preview,
                    frame_work_dir=frame_work_dir,
                    package_dir=package_dir,
                    packaged_files=packaged_files,
                    pure_times=pure_times,
                    overhead_times=overhead_times,
                    callback_base_url=callback_base_url,
                    callback_token=callback_token,
                    http_retries=http_retries,
                    http_backoff_sec=http_backoff_sec,
                )
                rendered_frames_count += 1

            _raise_if_cancelled(cancel_event)

            # Finalize job
            output_zip_key: str | None = None
            if mode == "full":
                _post_callback(
                    client,
                    callback_base_url,
                    "stage",
                    callback_token,
                    {"stage": "PACKAGING"},
                    max_attempts=http_retries,
                    backoff_base_sec=http_backoff_sec,
                )
                output_zip_key = _package_and_upload_zip(
                    client=client,
                    job_id=job_id,
                    tmp_root=tmp_root,
                    packaged_files=packaged_files,
                    payload=payload,
                    max_zip_bytes=max_zip_bytes,
                    http_retries=http_retries,
                    http_backoff_sec=http_backoff_sec,
                )

            _post_callback(
                client,
                callback_base_url,
                "complete",
                callback_token,
                {
                    "mode": mode,
                    "outcome": "COMPLETED",
                    "pure_render_sec_list": pure_times,
                    "per_frame_overhead_sec_list": overhead_times,
                    "output_zip_key": output_zip_key,
                    "device_used": used_device,
                },
                max_attempts=http_retries,
                backoff_base_sec=http_backoff_sec,
            )
            return {
                "outcome": "COMPLETED",
                "rendered_frames": rendered_frames_count,
                "reused_frames": reused_frames_count,
                "pure_render_sec_list": pure_times,
                "per_frame_overhead_sec_list": overhead_times,
                "output_zip_key": output_zip_key,
                "device_used": used_device,
            }
    except RenderCancelled:
        logger.info("Job %s cancelled; Blender was stopped.", job_id)
        return {
            "outcome": "CANCELLED",
            "rendered_frames": rendered_frames_count,
            "reused_frames": reused_frames_count,
            "pure_render_sec_list": pure_times,
            "per_frame_overhead_sec_list": overhead_times,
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
                    "per_frame_overhead_sec_list": overhead_times,
                    "device_used": used_device,
                    "error_message": f"Erro inesperado no worker de renderização: {exc}",
                },
                max_attempts=http_retries,
                backoff_base_sec=http_backoff_sec,
            )
        except Exception:
            logger.exception("Failed to send failure callback for job %s", job_id)
        return {
            "outcome": "FAILED",
            "rendered_frames": rendered_frames_count,
            "reused_frames": reused_frames_count,
            "pure_render_sec_list": pure_times,
            "per_frame_overhead_sec_list": overhead_times,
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
