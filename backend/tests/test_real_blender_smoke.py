"""Opt-in real-Blender persistent-batch smoke test.

Skipped by default. Enable with:
    $env:RUN_REAL_BLENDER="1"
    .venv/Scripts/python.exe -m pytest tests/test_real_blender_smoke.py -q

Requires a working BLENDER_EXECUTABLE in the root .env (or on PATH).
"""

import os
from pathlib import Path

import pytest

from app.core.config import Settings
from scripts.smoke_persistent_batch import (
    build_smoke_blend,
    report,
    resolve_blender_executable,
    run_smoke,
)

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_REAL_BLENDER") != "1",
    reason="Real Blender smoke test: set RUN_REAL_BLENDER=1 to enable.",
)


def test_real_blender_persistent_batch_renders_three_frames(tmp_path: Path) -> None:
    """One Blender process renders all 3 frames with parseable pure Cycles times."""
    blender_executable = resolve_blender_executable()
    blend_path = build_smoke_blend(blender_executable, tmp_path)

    result, record = run_smoke(
        blender_executable=blender_executable,
        blend_path=blend_path,
        device=str(Settings().blender_cycles_device).upper(),
        max_budget_sec=600.0,
    )

    failures = report(result, record)
    assert not failures, "; ".join(failures)
