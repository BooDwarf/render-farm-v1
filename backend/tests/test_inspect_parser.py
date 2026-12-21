import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from app.services.inspection_service import (
    INSPECT_END_MARKER,
    INSPECT_START_MARKER,
    InspectionExecutionError,
    build_inspect_command,
    evaluate_inspection_report,
    extract_inspection_json,
    run_blender_inspection,
)


def _valid_cycles_report(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "blender_version": "5.3.0",
        "file_blender_version": "5.3.0",
        "scene_name": "Scene",
        "render_engine": "CYCLES",
        "has_camera": True,
        "frame_start": 1,
        "frame_end": 120,
        "frame_step": 1,
        "total_frames": 120,
        "resolution_x": 1920,
        "resolution_y": 1080,
        "resolution_percentage": 100,
        "samples": 128,
        "file_format": "PNG",
        "missing_files": [],
        "unbaked_physics_warnings": [],
    }
    base.update(overrides)
    return base


def test_build_inspect_command_enforces_security_flags() -> None:
    cmd = build_inspect_command(
        blender_executable=r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe",
        blend_path=Path("C:/tmp/test.blend"),
    )
    assert "--background" in cmd
    assert "--factory-startup" in cmd
    assert "--disable-autoexec" in cmd
    assert cmd[0].endswith("blender.exe")
    assert cmd[-2] == "--python"


def test_extract_inspection_json_ignores_noisy_blender_logs() -> None:
    payload = _valid_cycles_report()
    stdout = (
        "Blender 5.3.0 (hash abc123)\n"
        "Read blend: 'C:/tmp/input.blend'\n"
        f"{INSPECT_START_MARKER}\n"
        f"{json.dumps(payload)}\n"
        f"{INSPECT_END_MARKER}\n"
        "Blender quit\n"
    )
    parsed = extract_inspection_json(stdout)
    assert parsed["render_engine"] == "CYCLES"
    assert parsed["total_frames"] == 120


def test_extract_inspection_json_raises_on_missing_or_corrupt_markers() -> None:
    with pytest.raises(InspectionExecutionError, match="marcador ausente"):
        extract_inspection_json("Blender quit without marker")

    with pytest.raises(InspectionExecutionError, match="marcador final"):
        extract_inspection_json(f"{INSPECT_START_MARKER}\n{{}}")

    with pytest.raises(InspectionExecutionError, match="JSON"):
        extract_inspection_json(f"{INSPECT_START_MARKER}\nnot-json\n{INSPECT_END_MARKER}")


def test_evaluate_accepts_valid_cycles_scene() -> None:
    result = evaluate_inspection_report(_valid_cycles_report(), worker_blender_version="5.3.0")
    assert result.accepted is True
    assert result.rejection_reasons == []
    assert result.warnings == []
    assert result.effective_output_format == "PNG"
    assert result.output_format_overridden is False


@pytest.mark.parametrize("engine", ["BLENDER_EEVEE_NEXT", "BLENDER_EEVEE", "BLENDER_WORKBENCH"])
def test_evaluate_rejects_non_cycles_engines_in_pt_br(engine: str) -> None:
    result = evaluate_inspection_report(
        _valid_cycles_report(render_engine=engine),
        worker_blender_version="5.3.0",
    )
    assert result.accepted is False
    assert len(result.rejection_reasons) == 1
    assert "Cycles" in result.rejection_reasons[0]
    if "EEVEE" in engine:
        assert "EEVEE" in result.rejection_reasons[0]


def test_evaluate_rejects_missing_textures_with_pack_resources_guide() -> None:
    result = evaluate_inspection_report(
        _valid_cycles_report(
            missing_files=[
                {"type": "image", "name": "wood.png", "filepath": "//textures/wood.png"},
                {"type": "image", "name": "hdri.exr", "filepath": "C:/assets/hdri.exr"},
            ]
        ),
        worker_blender_version="5.3.0",
    )
    assert result.accepted is False
    joined = " ".join(result.rejection_reasons)
    assert "Pack Resources" in joined
    assert "wood.png" in joined or "textures/wood.png" in joined


def test_evaluate_physics_blocks_missing_external_cache_and_warns_unbaked() -> None:
    # Unbaked simulator only -> ACCEPTED with warning
    warn_eval = evaluate_inspection_report(
        _valid_cycles_report(
            unbaked_physics_warnings=[
                {
                    "object": "Curtain",
                    "modifier": "Cloth",
                    "physics_type": "CLOTH",
                    "severity": "warning",
                    "reason": "unbaked_simulation",
                    "filepath": "",
                }
            ]
        ),
        worker_blender_version="5.3.0",
    )
    assert warn_eval.accepted is True
    assert len(warn_eval.warnings) == 1
    assert "Curtain" in warn_eval.warnings[0]

    # Missing external cache -> REJECTED
    err_eval = evaluate_inspection_report(
        _valid_cycles_report(
            unbaked_physics_warnings=[
                {
                    "object": "LiquidDomain",
                    "modifier": "Fluid",
                    "physics_type": "FLUID",
                    "severity": "error",
                    "reason": "missing_external_cache",
                    "filepath": "//cache_fluid",
                }
            ]
        ),
        worker_blender_version="5.3.0",
    )
    assert err_eval.accepted is False
    assert any("LiquidDomain" in r for r in err_eval.rejection_reasons)


def test_evaluate_overrides_video_output_to_png_and_preserves_image_formats() -> None:
    for fmt in ("PNG", "JPEG", "OPEN_EXR"):
        res = evaluate_inspection_report(
            _valid_cycles_report(file_format=fmt),
            worker_blender_version="5.3.0",
        )
        assert res.accepted is True
        assert res.effective_output_format == fmt
        assert res.output_format_overridden is False

    video_res = evaluate_inspection_report(
        _valid_cycles_report(file_format="FFMPEG"),
        worker_blender_version="5.3.0",
    )
    assert video_res.accepted is True
    assert video_res.effective_output_format == "PNG"
    assert video_res.output_format_overridden is True
    assert any("PNG" in w and "FFMPEG" in w for w in video_res.warnings)


def test_evaluate_warns_on_blender_major_version_divergence() -> None:
    res = evaluate_inspection_report(
        _valid_cycles_report(file_blender_version="4.2.3", blender_version="5.3.0"),
        worker_blender_version="5.3.0",
    )
    assert res.accepted is True
    assert any("4.2.3" in w and "5.3.0" in w for w in res.warnings)


async def test_run_blender_inspection_missing_binary_raises(tmp_path: Path) -> None:
    fake_blend = tmp_path / "scene.blend"
    fake_blend.write_bytes(b"BLENDER-v503")
    with pytest.raises(InspectionExecutionError, match="BLENDER_EXECUTABLE"):
        await run_blender_inspection(
            blender_executable="C:/nonexistent/path/blender_missing.exe",
            blend_path=fake_blend,
            timeout_seconds=5,
        )


async def test_run_blender_inspection_timeout_kills_process(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    killed = {"value": False}

    class FakeProc:
        returncode = -9

        def communicate(self, timeout: int | None = None) -> tuple[str, str]:
            if timeout is not None:
                raise subprocess.TimeoutExpired(cmd=["blender"], timeout=timeout)
            return ("", "")

        def kill(self) -> None:
            killed["value"] = True

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: FakeProc())
    fake_blend = tmp_path / "scene.blend"
    fake_blend.write_bytes(b"BLENDER-v503")

    with pytest.raises(InspectionExecutionError, match="tempo limite"):
        await run_blender_inspection(
            blender_executable="blender",
            blend_path=fake_blend,
            timeout_seconds=1,
        )
    assert killed["value"] is True
