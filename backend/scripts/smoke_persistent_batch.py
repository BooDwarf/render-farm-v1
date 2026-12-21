"""Real-Blender smoke test for the persistent-batch render path.

Runs ``worker.render_worker.execute_worker_payload`` in batch mode against the
locally installed Blender, using a generated 3-frame Cycles scene. Only the
network is faked (``httpx.MockTransport``); the Blender subprocess, the batch
runner, the FRAME_DONE sentinels and the Cycles log parsing are all real.

Verifies:
1. Exactly ONE Blender process is launched for all 3 frames, with
   --background --factory-startup --disable-autoexec and no --render-frame.
2. All 3 frames render, emit <<<FRAME_DONE n>>> and produce frame_00000n.png.
3. Pure Cycles render time parses cleanly per frame (not the wall-time
   fallback); wall vs pure per frame is reported so use_persistent_data can
   be confirmed.

Usage (from C:/render-farm-v1/backend):
    .venv/Scripts/python.exe -m scripts.smoke_persistent_batch
    .venv/Scripts/python.exe -m scripts.smoke_persistent_batch --device CPU --keep
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from app.core.config import Settings
from worker.cycles_parser import parse_cycles_log_by_frame, parse_pure_cycles_render_time
from worker.render_worker import (
    BatchFrameEvent,
    BatchRunResult,
    execute_worker_payload,
    run_batch_render,
)

SMOKE_FRAMES = [1, 2, 3]

# bpy script that builds a deterministic, tiny Cycles animation and saves it.
# Runs under --background --factory-startup --disable-autoexec like every other
# Blender invocation in this project.
_BUILD_SCENE_SCRIPT = r'''
import sys
import bpy

argv = sys.argv
argv = argv[argv.index("--") + 1:] if "--" in argv else []
out_blend = argv[0]

bpy.ops.wm.read_factory_settings(use_empty=True)

scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.render.resolution_x = 320
scene.render.resolution_y = 180
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.cycles.samples = 24
scene.cycles.use_denoising = False
scene.frame_start = 1
scene.frame_end = 3

# Geometry that moves every frame, so persistent data must survive updates.
bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, radius=1.0, location=(0, 0, 0))
sphere = bpy.context.active_object
for frame_num, z in ((1, 0.0), (2, 0.6), (3, 1.2)):
    sphere.location.z = z
    sphere.keyframe_insert(data_path="location", frame=frame_num)

bpy.ops.mesh.primitive_plane_add(size=12, location=(0, 0, -1.5))

light_data = bpy.data.lights.new(name="SmokeLight", type="AREA")
light_data.energy = 800.0
light_obj = bpy.data.objects.new(name="SmokeLight", object_data=light_data)
scene.collection.objects.link(light_obj)
light_obj.location = (3.0, -3.0, 5.0)

cam_data = bpy.data.cameras.new(name="SmokeCam")
cam_obj = bpy.data.objects.new(name="SmokeCam", object_data=cam_data)
scene.collection.objects.link(cam_obj)
cam_obj.location = (6.0, -6.0, 4.0)
cam_obj.rotation_euler = (1.1, 0.0, 0.785)
scene.camera = cam_obj

bpy.ops.wm.save_as_mainfile(filepath=out_blend)
print("<<<SMOKE_BLEND_SAVED>>>", flush=True)
'''


@dataclass
class SmokeRecord:
    """Everything observed during one smoke run."""

    popen_commands: list[list[str]] = field(default_factory=list)
    events: list[BatchFrameEvent] = field(default_factory=list)
    batch_results: list[BatchRunResult] = field(default_factory=list)
    frame_callbacks: list[tuple[int, dict[str, Any]]] = field(default_factory=list)
    put_urls: list[str] = field(default_factory=list)
    post_urls: list[str] = field(default_factory=list)
    output_names: list[str] = field(default_factory=list)


def resolve_blender_executable(override: str | None = None) -> str:
    """Resolve the Blender executable exactly like the API does (.env setting)."""
    if override:
        return override
    configured = str(Settings().blender_executable)
    if Path(configured).is_file():
        return configured
    found = shutil.which(configured)
    if found:
        return found
    raise SystemExit(
        f"Blender executable not found: '{configured}'. Set BLENDER_EXECUTABLE in "
        "C:/render-farm-v1/.env to the full blender.exe path."
    )


def build_smoke_blend(blender_executable: str, workdir: Path) -> Path:
    """Generate a minimal 3-frame Cycles .blend via Blender Python."""
    workdir.mkdir(parents=True, exist_ok=True)
    script_path = workdir / "build_scene.py"
    script_path.write_text(_BUILD_SCENE_SCRIPT, encoding="utf-8")
    blend_path = workdir / "smoke.blend"

    cmd = [
        blender_executable,
        "--background",
        "--factory-startup",
        "--disable-autoexec",
        "--python",
        str(script_path),
        "--",
        str(blend_path),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        check=False,
    )
    if proc.returncode != 0 or not blend_path.is_file():
        tail = (proc.stderr or proc.stdout or "")[-2000:]
        raise SystemExit(f"Failed to generate smoke .blend (rc={proc.returncode}):\n{tail}")
    print(f"[setup] generated {blend_path} ({blend_path.stat().st_size} bytes)")
    return blend_path


def _build_payload(
    *,
    blender_executable: str,
    device: str,
    max_budget_sec: float,
) -> dict[str, Any]:
    """Build a full-mode payload matching WorkerRenderPayload.to_dict() keys."""
    return {
        "job_id": "smoke-persistent-batch",
        "mode": "full",
        "blend_download_url": "https://storage.smoke.test/smoke.blend",
        "blender_executable": blender_executable,
        "cycles_device": device,
        "effective_output_format": "PNG",
        "is_still_image": False,
        "resolution_scale_factor": 1.0,
        "timeout_seconds": max_budget_sec,
        "max_budget_sec": max_budget_sec,
        "callback_base_url": "https://api.smoke.test/api/v1/internal/jobs/smoke",
        "callback_token": "smoke-token",
        "strict_gpu": False,
        "max_output_zip_bytes": 4_800_000_000,
        "output_zip_key": "jobs/smoke/output/render_smoke.zip",
        "output_zip_upload_url": "https://storage.smoke.test/upload/render_smoke.zip",
        "frames": [
            {
                "frame_number": n,
                "already_rendered": False,
                "clean_key": f"jobs/smoke/frames/frame_{n:06d}.png",
                "clean_upload_url": f"https://storage.smoke.test/upload/frame_{n:06d}.png",
            }
            for n in SMOKE_FRAMES
        ],
    }


def _make_transport(blend_path: Path, record: SmokeRecord) -> httpx.MockTransport:
    """Serve the real .blend on GET, accept uploads, record callbacks."""
    blend_bytes = blend_path.read_bytes()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "GET":
            return httpx.Response(200, content=blend_bytes)
        if request.method == "PUT":
            record.put_urls.append(url)
            return httpx.Response(200)
        if request.method == "POST":
            record.post_urls.append(url)
            try:
                body = json.loads(request.content.decode("utf-8"))
            except Exception:
                body = {}
            marker = "/frames/"
            if marker in url:
                try:
                    frame_num = int(url.rsplit(marker, 1)[1].split("/")[0])
                except ValueError:
                    frame_num = -1
                record.frame_callbacks.append((frame_num, body))
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(200)

    return httpx.MockTransport(handler)


def run_smoke(
    *,
    blender_executable: str,
    blend_path: Path,
    device: str,
    max_budget_sec: float,
) -> tuple[dict[str, Any], SmokeRecord]:
    """Run the batch worker path against real Blender, recording evidence.

    Wraps run_batch_render so every launched command, streamed frame event and
    batch result is captured while the Blender subprocess itself stays real.
    Output paths are recorded as events stream in, because the worker deletes
    its temp directory before this function returns.
    """
    record = SmokeRecord()
    payload = _build_payload(
        blender_executable=blender_executable,
        device=device,
        max_budget_sec=max_budget_sec,
    )
    transport = _make_transport(blend_path, record)

    def recording_batch_runner(
        command: list[str],
        *,
        output_dir: Path,
        timeout_sec: float,
        on_frame: Callable[[BatchFrameEvent], None] | None = None,
        deadline_monotonic: float | None = None,
    ) -> BatchRunResult:
        record.popen_commands.append(list(command))

        def tracking_on_frame(event: BatchFrameEvent) -> None:
            record.events.append(event)
            if event.output_file is not None and event.output_file.is_file():
                record.output_names.append(event.output_file.name)
            if on_frame is not None:
                on_frame(event)

        result = run_batch_render(
            command,
            output_dir=output_dir,
            timeout_sec=timeout_sec,
            on_frame=tracking_on_frame,
            deadline_monotonic=deadline_monotonic,
        )
        record.batch_results.append(result)
        return result

    with httpx.Client(transport=transport, follow_redirects=True) as client:
        result = execute_worker_payload(
            payload,
            http_client=client,
            batch_runner=recording_batch_runner,
            http_retries=1,
            http_backoff_sec=0.0,
        )
    return result, record


def report(result: dict[str, Any], record: SmokeRecord) -> list[str]:
    """Print observed persistent-batch evidence and return failures."""
    failures: list[str] = []

    print("\n=== persistent batch smoke ===")
    print(f"outcome          : {result.get('outcome')}")
    print(f"rendered_frames  : {result.get('rendered_frames')}")
    print(f"reused_frames    : {result.get('reused_frames')}")
    print(f"blender launches : {len(record.popen_commands)}")

    if len(record.popen_commands) != 1:
        failures.append(f"expected exactly 1 Blender launch, got {len(record.popen_commands)}")
    for command in record.popen_commands:
        for required in ("--background", "--factory-startup", "--disable-autoexec"):
            if required not in command:
                failures.append(f"missing {required} in Blender command")
        if "--render-frame" in command:
            failures.append("batch command must not use --render-frame")

    streamed = [event.frame_number for event in record.events]
    print(f"streamed frames  : {streamed}")
    print(f"output files     : {record.output_names}")
    if streamed != SMOKE_FRAMES:
        failures.append(f"expected streamed frames {SMOKE_FRAMES}, got {streamed}")
    expected_names = [f"frame_{num:06d}.png" for num in SMOKE_FRAMES]
    if record.output_names != expected_names:
        failures.append(f"expected output files {expected_names}, got {record.output_names}")

    if result.get("outcome") != "COMPLETED":
        failures.append(f"expected outcome COMPLETED, got {result.get('outcome')}")
    rendered_count = int(result.get("rendered_frames") or 0)
    if rendered_count != len(SMOKE_FRAMES):
        failures.append(
            f"expected {len(SMOKE_FRAMES)} rendered frames, got {rendered_count}"
        )

    batch_result = record.batch_results[0] if record.batch_results else None
    if batch_result is None:
        failures.append("no batch result captured")
    else:
        by_frame = parse_cycles_log_by_frame(batch_result.stdout)
        print("\nframe |   wall s |   pure s | parsed")
        for event in record.events:
            timing = by_frame.get(event.frame_number)
            pure_sec = timing.pure_render_sec if timing is not None else None
            parsed_ok = pure_sec is not None and pure_sec > 0
            pure_text = f"{pure_sec:8.2f}" if parsed_ok else "       -"
            print(
                f"{event.frame_number:5d} | {event.wall_sec:8.2f} | {pure_text} | "
                f"{'yes' if parsed_ok else 'NO (wall fallback)'}"
            )
            if not parsed_ok:
                failures.append(f"frame {event.frame_number}: pure Cycles time did not parse")
        if not by_frame:
            fallback = parse_pure_cycles_render_time(batch_result.stdout)
            print(f"whole-log parse  : {fallback}")
        if batch_result.returncode != 0:
            failures.append(f"batch returncode {batch_result.returncode}")
        if batch_result.timed_out or batch_result.budget_exhausted:
            failures.append("batch hit the timeout or budget cap")

    print(f"\nframe callbacks  : {[num for num, _ in record.frame_callbacks]}")
    print(f"uploads (PUT)    : {len(record.put_urls)}")
    print("result           : " + ("PASS" if not failures else "FAIL"))
    for failure in failures:
        print(f"  - {failure}")
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", default=str(Settings().blender_cycles_device).upper())
    parser.add_argument("--blender", default=None, help="Override Blender executable path.")
    parser.add_argument("--max-budget-sec", type=float, default=600.0)
    parser.add_argument("--keep", action="store_true", help="Keep generated workdir.")
    args = parser.parse_args(argv)

    blender_executable = resolve_blender_executable(args.blender)
    print(f"[setup] blender: {blender_executable}")
    print(f"[setup] device : {args.device}")

    workdir = Path(tempfile.mkdtemp(prefix="rf_smoke_batch_"))
    started = time.monotonic()
    try:
        blend_path = build_smoke_blend(blender_executable, workdir)
        result, record = run_smoke(
            blender_executable=blender_executable,
            blend_path=blend_path,
            device=str(args.device).upper(),
            max_budget_sec=float(args.max_budget_sec),
        )
        failures = report(result, record)
        print(f"total wall time  : {time.monotonic() - started:.2f} s")
        return 1 if failures else 0
    finally:
        if args.keep:
            print(f"[cleanup] kept workdir: {workdir}")
        else:
            shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
