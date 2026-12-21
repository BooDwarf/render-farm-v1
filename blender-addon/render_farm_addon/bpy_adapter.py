"""The only module that reads bpy data. Builds plain snapshots for preflight.py.

The missing-file traversal mirrors backend/worker/inspect.py:_collect_missing_files
exactly, so the add-on and the server agree on what counts as unpacked.
"""

from __future__ import annotations

import os
import tempfile

import bpy  # type: ignore[import-not-found]

from .preflight import MissingFile, SceneSnapshot


def collect_missing_files() -> tuple[MissingFile, ...]:
    missing: list[MissingFile] = []

    for img in bpy.data.images:
        if img.name in {"Render Result", "Viewer Node"}:
            continue
        if img.source in {"GENERATED", "VIEWER"}:
            continue
        if img.packed_file is None and img.filepath:
            missing.append(MissingFile("image", img.name, img.filepath))

    for lib in bpy.data.libraries:
        if getattr(lib, "packed_file", None) is None and lib.filepath:
            missing.append(MissingFile("library", lib.name, lib.filepath))

    for font in bpy.data.fonts:
        if font.filepath in {"", "<builtin>"}:
            continue
        if font.packed_file is None:
            missing.append(MissingFile("font", font.name, font.filepath))

    for sound in bpy.data.sounds:
        if sound.packed_file is None and sound.filepath:
            missing.append(MissingFile("sound", sound.name, sound.filepath))

    for vol in getattr(bpy.data, "volumes", []):
        if getattr(vol, "packed_file", None) is None and getattr(vol, "filepath", ""):
            missing.append(MissingFile("volume", vol.name, vol.filepath))

    for clip in getattr(bpy.data, "movieclips", []):
        if getattr(clip, "filepath", ""):
            missing.append(MissingFile("movieclip", clip.name, clip.filepath))

    return tuple(missing)


def build_snapshot(scene: bpy.types.Scene) -> SceneSnapshot:
    render = scene.render
    cycles = getattr(scene, "cycles", None)
    return SceneSnapshot(
        scene_name=scene.name,
        render_engine=str(render.engine),
        has_camera=scene.camera is not None,
        frame_start=int(scene.frame_start),
        frame_end=int(scene.frame_end),
        frame_step=max(1, int(getattr(scene, "frame_step", 1))),
        resolution_x=int(render.resolution_x),
        resolution_y=int(render.resolution_y),
        resolution_percentage=int(render.resolution_percentage),
        samples=int(getattr(cycles, "samples", 0)) if cycles is not None else 0,
        file_format=str(render.image_settings.file_format),
        missing_files=collect_missing_files(),
        blender_version=".".join(str(v) for v in bpy.app.version),
    )


def current_blend_name() -> str:
    """Filename to report to the server; unsaved files get a stable default."""
    path = bpy.data.filepath
    return os.path.basename(path) if path else "untitled.blend"


def save_temp_copy(filename: str) -> tuple[str, str]:
    """Write a compressed copy of the in-memory state to a fresh temp dir.

    copy=True leaves bpy.data.filepath and the dirty flag untouched, so the
    artist's own file is never overwritten. Returns (temp_dir, file_path).
    """
    temp_dir = tempfile.mkdtemp(prefix="renderfarm_")
    file_path = os.path.join(temp_dir, filename)
    bpy.ops.wm.save_as_mainfile(
        filepath=file_path,
        copy=True,
        compress=True,
        relative_remap=False,
        check_existing=False,
    )
    return temp_dir, file_path
