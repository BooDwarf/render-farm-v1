"""Cancelling a job on the HTTP worker must stop Blender, not only flip a status."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

from worker.http_server import WorkerJobRegistry
from worker.render_worker import (
    BatchFrameEvent,
    RenderCancelled,
    _raise_if_cancelled,
    run_batch_render,
)


def test_cancel_event_stops_the_running_process(tmp_path: Path) -> None:
    cancel_event = threading.Event()
    seen: list[BatchFrameEvent] = []

    def on_frame(event: BatchFrameEvent) -> None:
        seen.append(event)
        cancel_event.set()

    script = "import time; print('<<<FRAME_DONE 1>>>', flush=True); time.sleep(60)"
    started = time.monotonic()
    run_batch_render(
        [sys.executable, "-c", script],
        output_dir=tmp_path,
        timeout_sec=60,
        on_frame=on_frame,
        cancel_event=cancel_event,
    )

    assert [event.frame_number for event in seen] == [1]
    assert time.monotonic() - started < 15
    with pytest.raises(RenderCancelled):
        _raise_if_cancelled(cancel_event)


def test_cancelled_state_is_not_overwritten_when_the_render_thread_finishes() -> None:
    registry = WorkerJobRegistry()
    cancel_event = registry.register("job-1")
    registry.set_state("job-1", "RUNNING")

    assert registry.cancel("job-1") is True
    registry.set_state("job-1", "FAILED", "blender exited")

    assert cancel_event.is_set()
    entry = registry.get("job-1")
    assert entry is not None and entry["state"] == "CANCELLED"


def test_cancel_after_completion_keeps_the_final_state() -> None:
    registry = WorkerJobRegistry()
    cancel_event = registry.register("job-2")
    registry.set_state("job-2", "COMPLETED")

    registry.cancel("job-2")

    assert not cancel_event.is_set()
    assert registry.get("job-2")["state"] == "COMPLETED"
