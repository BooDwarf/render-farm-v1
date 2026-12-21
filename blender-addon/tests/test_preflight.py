"""Pre-flight rules must match backend/app/services/inspection_service.py."""

from __future__ import annotations

import pytest

from render_farm_addon.preflight import (
    MAX_FRAMES,
    MAX_SAMPLES,
    FilenameError,
    MissingFile,
    SceneSnapshot,
    check_scene,
    check_upload_size,
    sanitize_blend_filename,
    validate_email,
)


def test_valid_scene_passes_without_errors_or_warnings() -> None:
    result = check_scene(SceneSnapshot(frame_start=1, frame_end=48))
    assert result.ok
    assert result.errors == []
    assert result.warnings == []


def test_total_frames_uses_step_like_worker_inspect() -> None:
    assert SceneSnapshot(frame_start=1, frame_end=10, frame_step=3).total_frames == 4
    assert SceneSnapshot(frame_start=5, frame_end=5).total_frames == 1
    assert SceneSnapshot(frame_start=10, frame_end=1).total_frames == 0


@pytest.mark.parametrize(
    ("snapshot", "fragment"),
    [
        (SceneSnapshot(render_engine="BLENDER_EEVEE_NEXT"), "EEVEE"),
        (SceneSnapshot(render_engine=""), "not supported"),
        (SceneSnapshot(has_camera=False), "no active camera"),
        (SceneSnapshot(frame_start=10, frame_end=1), "Invalid frame range"),
        (SceneSnapshot(frame_start=1, frame_end=MAX_FRAMES + 1), "above the limit"),
        (SceneSnapshot(resolution_x=9000, resolution_y=9000), "Effective resolution"),
        (SceneSnapshot(samples=MAX_SAMPLES + 1), "samples"),
        (
            SceneSnapshot(missing_files=(MissingFile("image", "wood", "//tex/wood.png"),)),
            "not packed",
        ),
    ],
)
def test_rejected_scenes(snapshot: SceneSnapshot, fragment: str) -> None:
    result = check_scene(snapshot)
    assert not result.ok
    assert any(fragment in error for error in result.errors), result.errors


def test_resolution_percentage_is_applied_before_the_limit() -> None:
    # 16000 * 50% = 8000, inside the 8192 limit
    assert check_scene(
        SceneSnapshot(resolution_x=16000, resolution_y=16000, resolution_percentage=50)
    ).ok
    assert not check_scene(
        SceneSnapshot(resolution_x=16000, resolution_y=16000, resolution_percentage=100)
    ).ok


def test_video_output_format_warns_but_does_not_block() -> None:
    result = check_scene(SceneSnapshot(file_format="FFMPEG"))
    assert result.ok
    assert any("PNG" in warning for warning in result.warnings)


def test_targa_raw_is_a_supported_format() -> None:
    assert check_scene(SceneSnapshot(file_format="TARGA_RAW")).warnings == []


def test_upload_size_limits() -> None:
    assert check_upload_size(1024).ok
    assert not check_upload_size(0).ok
    assert not check_upload_size(2 * 1024**3).ok


def test_filename_sanitisation_matches_backend_rules() -> None:
    assert sanitize_blend_filename("cena_principal.blend") == "cena_principal.blend"
    assert sanitize_blend_filename(r"C:\projetos\meu arquivo.BLEND") == "meu arquivo.BLEND"
    assert sanitize_blend_filename("/tmp/nested/scene_01.blend") == "scene_01.blend"
    assert sanitize_blend_filename("cena#com*acentos().blend") == "cena_com_acentos__.blend"


@pytest.mark.parametrize("name", ["projeto.zip", "modelo.fbx", "   ", ".."])
def test_filename_rejections(name: str) -> None:
    with pytest.raises(FilenameError):
        sanitize_blend_filename(name)


def test_long_filename_is_truncated_and_keeps_extension() -> None:
    result = sanitize_blend_filename("a" * 300 + ".blend")
    assert len(result) == 255
    assert result.endswith(".blend")


def test_email_validation() -> None:
    assert validate_email("  Artist@Studio.COM.BR ") == "artist@studio.com.br"
    for invalid in ("", "no-at-sign", "missing@domain"):
        with pytest.raises(ValueError):
            validate_email(invalid)
