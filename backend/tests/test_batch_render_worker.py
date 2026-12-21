"""Batch render worker unit and integration tests.

All imports are from ``worker.*``, stdlib, or test-framework only - no ``app.*``.
"""

import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from worker.render_worker import (
    BatchFrameEvent,
    BatchRunResult,
    _find_rendered_frame,
    build_batch_render_command,
    execute_worker_payload,
    run_batch_render,
)

# ---------------------------------------------------------------------------
# Original streaming / watchdog / marker tests (unchanged)
# ---------------------------------------------------------------------------


def test_batch_render_streams_completed_frame_events(tmp_path: Path) -> None:
    script = tmp_path / "fake_blender.py"
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    script.write_text(
        "import pathlib, sys\n"
        "out = pathlib.Path(sys.argv[1])\n"
        "(out / 'frame_000001.png').write_bytes(b'one')\n"
        "print('Rendered frame 1 in 00:00.25')\n"
        "print('<<<FRAME_DONE 1>>>', flush=True)\n"
        "(out / 'frame_000002.png').write_bytes(b'two')\n"
        "print('Rendered frame 2 in 00:00.50')\n"
        "print('<<<FRAME_DONE 2>>>', flush=True)\n",
        encoding="utf-8",
    )

    events: list[BatchFrameEvent] = []
    result = run_batch_render(
        [sys.executable, str(script), str(out_dir)],
        output_dir=out_dir,
        timeout_sec=5.0,
        on_frame=events.append,
    )

    assert result.returncode == 0
    assert result.completed_frames == [1, 2]
    assert result.timed_out is False
    assert result.budget_exhausted is False
    assert [e.frame_number for e in events] == [1, 2]
    assert [e.output_file.name for e in events if e.output_file] == [
        "frame_000001.png",
        "frame_000002.png",
    ]
    assert "<<<FRAME_DONE 1>>>" in events[0].stdout_chunk
    assert "<<<FRAME_DONE 2>>>" in events[1].stdout_chunk


def test_batch_render_watchdog_stops_silent_process_at_budget(
    tmp_path: Path,
) -> None:
    started = time.monotonic()
    result = run_batch_render(
        [sys.executable, "-c", "import time; time.sleep(10)"],
        output_dir=tmp_path,
        timeout_sec=5.0,
        deadline_monotonic=started + 0.2,
    )

    assert result.returncode != 0
    assert result.completed_frames == []
    assert result.budget_exhausted is True
    assert result.timed_out is False
    assert result.wall_sec < 2.0


def test_batch_render_records_frame_error_marker(tmp_path: Path) -> None:
    result = run_batch_render(
        [
            sys.executable,
            "-c",
            "print('<<<FRAME_ERROR 7|device lost>>>', flush=True)",
        ],
        output_dir=tmp_path,
        timeout_sec=5.0,
    )

    assert result.failed_frame == 7
    assert result.error_message == "device lost"
    assert result.completed_frames == []


def test_build_batch_render_command_uses_hardened_persistent_driver(
    tmp_path: Path,
) -> None:
    command = build_batch_render_command(
        blender_executable="blender",
        blend_path=tmp_path / "scene.blend",
        driver_script_path=tmp_path / "render_driver.py",
        frames_file=tmp_path / "frames.json",
        output_dir=tmp_path / "out",
        device="OPTIX",
        output_format="PNG",
        scale_factor=0.5,
    )

    assert command[:4] == [
        "blender",
        "--background",
        "--factory-startup",
        "--disable-autoexec",
    ]
    assert "--render-frame" not in command
    assert command[command.index("--python") + 1].endswith("render_driver.py")
    assert command[command.index("--frames-file") + 1].endswith("frames.json")
    assert command[command.index("--output-dir") + 1].endswith("out")
    assert command[command.index("--scale-factor") + 1] == "0.5000"


# ---------------------------------------------------------------------------
# Exact-match helper
# ---------------------------------------------------------------------------


def test_find_rendered_frame_exact_match(tmp_path: Path) -> None:
    """Exact stem match prevents frame 1 from picking up frame_000011.png."""
    (tmp_path / "frame_000001.png").write_bytes(b"one")
    (tmp_path / "frame_000011.png").write_bytes(b"eleven")
    (tmp_path / "render_1.png").write_bytes(b"bad")  # wrong prefix

    result1 = _find_rendered_frame(tmp_path, 1)
    assert result1 is not None
    assert result1.name == "frame_000001.png"

    result11 = _find_rendered_frame(tmp_path, 11)
    assert result11 is not None
    assert result11.name == "frame_000011.png"

    assert _find_rendered_frame(tmp_path, 99) is None


# ---------------------------------------------------------------------------
# Helpers shared by integration tests
# ---------------------------------------------------------------------------


class _RecordingTransport(httpx.BaseTransport):
    """Accept any HTTP request, record (method, url), return 200."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, str(request.url)))
        return httpx.Response(200, content=b"fake-response")

    def recorded_urls(self, method: str) -> list[str]:
        return [url for m, url in self.calls if m == method]


def _device_from_cmd(cmd: list[str]) -> str:
    return cmd[cmd.index("--device") + 1]


def _pending_from_cmd(cmd: list[str]) -> list[int]:
    frames_file = cmd[cmd.index("--frames-file") + 1]
    return json.loads(Path(frames_file).read_text(encoding="utf-8"))


def _ok_batch_result(**overrides: Any) -> BatchRunResult:
    defaults: dict[str, Any] = {
        "returncode": 0,
        "stdout": "",
        "stderr": "",
        "wall_sec": 0.1,
        "timed_out": False,
        "budget_exhausted": False,
        "completed_frames": [],
        "failed_frame": None,
        "error_message": "",
    }
    defaults.update(overrides)
    return BatchRunResult(**defaults)


def _gpu_fail_result(**overrides: Any) -> BatchRunResult:
    """Return a BatchRunResult that looks like a GPU/VRAM failure."""
    defaults: dict[str, Any] = {
        "returncode": 42,  # DEVICE_UNAVAILABLE_EXIT_CODE
        "stdout": "<<<DEVICE_UNAVAILABLE>>> cuda out of memory",
        "stderr": "",
        "wall_sec": 0.1,
        "timed_out": False,
        "budget_exhausted": False,
        "completed_frames": [],
        "failed_frame": None,
        "error_message": "cuda out of memory",
    }
    defaults.update(overrides)
    return BatchRunResult(**defaults)


FAKE_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _e2e_payload(callback_base: str = "http://cb.test") -> dict[str, Any]:
    """Full-mode job, frames 1-5. Frames 1 and 3 reused; 2,4,5 need rendering."""
    return {
        "job_id": "job-e2e-001",
        "mode": "full",
        "blender_executable": "blender-fake",
        "cycles_device": "OPTIX",
        "strict_gpu": False,
        "effective_output_format": "PNG",
        "resolution_scale_factor": 1.0,
        "is_still_image": False,
        "max_budget_sec": 300.0,
        "callback_base_url": callback_base,
        "callback_token": "tok-test",
        "blend_download_url": "http://storage.test/scene.blend",
        "output_zip_upload_url": "http://storage.test/upload/out.zip",
        "output_zip_key": "renders/job-e2e-001.zip",
        "frames": [
            {
                "frame_number": 1,
                "already_rendered": True,
                "clean_download_url": "http://storage.test/frames/f001.png",
                "clean_upload_url": "http://storage.test/upload/f001.png",
                "clean_key": "frames/f001.png",
            },
            {
                "frame_number": 2,
                "already_rendered": False,
                "clean_upload_url": "http://storage.test/upload/f002.png",
                "clean_key": "frames/f002.png",
            },
            {
                "frame_number": 3,
                "already_rendered": True,
                "clean_download_url": "http://storage.test/frames/f003.png",
                "clean_upload_url": "http://storage.test/upload/f003.png",
                "clean_key": "frames/f003.png",
            },
            {
                "frame_number": 4,
                "already_rendered": False,
                "clean_upload_url": "http://storage.test/upload/f004.png",
                "clean_key": "frames/f004.png",
            },
            {
                "frame_number": 5,
                "already_rendered": False,
                "clean_upload_url": "http://storage.test/upload/f005.png",
                "clean_key": "frames/f005.png",
            },
        ],
    }


def test_execute_worker_payload_batch_end_to_end(tmp_path: Path) -> None:
    """Full batch path: reused frames + fallback + budget-cap partial ZIP."""
    batch_calls: list[dict[str, Any]] = []
    transport = _RecordingTransport()
    client = httpx.Client(transport=transport, follow_redirects=True)

    def fake_batch(
        cmd: list[str],
        *,
        output_dir: Path,
        timeout_sec: float,
        on_frame: Any = None,
        deadline_monotonic: float | None = None,
    ) -> BatchRunResult:
        device = _device_from_cmd(cmd)
        pending = _pending_from_cmd(cmd)
        batch_calls.append({"device": device, "frames": pending})

        if device == "OPTIX":
            out = output_dir / "frame_000002.png"
            out.write_bytes(FAKE_PNG)
            if on_frame is not None:
                on_frame(
                    BatchFrameEvent(
                        frame_number=2,
                        output_file=out,
                        wall_sec=0.05,
                        stdout_chunk="<<<FRAME_DONE 2>>>\n",
                    )
                )
            return _gpu_fail_result(completed_frames=[2])

        if device == "CUDA":
            out = output_dir / "frame_000004.png"
            out.write_bytes(FAKE_PNG)
            if on_frame is not None:
                on_frame(
                    BatchFrameEvent(
                        frame_number=4,
                        output_file=out,
                        wall_sec=0.05,
                        stdout_chunk="<<<FRAME_DONE 4>>>\n",
                    )
                )
            return _ok_batch_result(budget_exhausted=True, completed_frames=[4])

        return _ok_batch_result(completed_frames=[])

    result = execute_worker_payload(
        _e2e_payload(),
        http_client=client,
        batch_runner=fake_batch,
        http_retries=1,
        http_backoff_sec=0.0,
    )

    assert result["outcome"] == "PAUSED_BUDGET_CAP"
    assert result["reused_frames"] == 2
    assert result["rendered_frames"] == 2
    assert result["output_zip_key"] == "renders/job-e2e-001.zip"

    devices_tried = [c["device"] for c in batch_calls]
    assert devices_tried == ["OPTIX", "CUDA"], f"unexpected device order: {devices_tried}"
    assert batch_calls[1]["frames"] == [4, 5]

    post_urls = transport.recorded_urls("POST")
    assert any("/frames/2" in u for u in post_urls), f"no frame-2 callback in {post_urls}"
    assert any("/frames/4" in u for u in post_urls), f"no frame-4 callback in {post_urls}"
    assert not any("/frames/5" in u for u in post_urls), "frame 5 must not be reported"

    put_urls = transport.recorded_urls("PUT")
    assert any("upload/out.zip" in u for u in put_urls), f"ZIP not uploaded: {put_urls}"
    assert any("/complete" in u for u in post_urls), "complete callback missing"


def test_batch_strict_gpu_never_falls_back_to_cpu(tmp_path: Path) -> None:
    """strict_gpu=True + all GPUs fail -> FAILED, CPU never attempted."""
    devices_tried: list[str] = []
    transport = _RecordingTransport()
    client = httpx.Client(transport=transport, follow_redirects=True)

    def fake_batch_all_gpu_fail(
        cmd: list[str],
        *,
        output_dir: Path,
        timeout_sec: float,
        on_frame: Any = None,
        deadline_monotonic: float | None = None,
    ) -> BatchRunResult:
        devices_tried.append(_device_from_cmd(cmd))
        return _gpu_fail_result()

    payload: dict[str, Any] = {
        "job_id": "job-strict-001",
        "mode": "full",
        "blender_executable": "blender-fake",
        "cycles_device": "OPTIX",
        "strict_gpu": True,
        "effective_output_format": "PNG",
        "resolution_scale_factor": 1.0,
        "is_still_image": False,
        "max_budget_sec": 300.0,
        "callback_base_url": "http://cb.test",
        "callback_token": "tok-strict",
        "blend_download_url": "http://storage.test/scene.blend",
        "output_zip_upload_url": "http://storage.test/upload/out.zip",
        "output_zip_key": "renders/job-strict-001.zip",
        "frames": [
            {
                "frame_number": 1,
                "already_rendered": False,
                "clean_upload_url": "http://storage.test/upload/f001.png",
                "clean_key": "frames/f001.png",
            },
        ],
    }

    result = execute_worker_payload(
        payload,
        http_client=client,
        batch_runner=fake_batch_all_gpu_fail,
        http_retries=1,
        http_backoff_sec=0.0,
    )

    assert result["outcome"] == "FAILED"
    assert result["rendered_frames"] == 0
    assert "CPU" not in devices_tried, f"CPU must not be tried: {devices_tried}"
    assert devices_tried == ["OPTIX", "CUDA"], f"unexpected chain: {devices_tried}"
    assert len(devices_tried) == len(set(devices_tried)), "device tried more than once"

    post_urls = transport.recorded_urls("POST")
    assert any("/complete" in u for u in post_urls), "complete/FAILED callback missing"
