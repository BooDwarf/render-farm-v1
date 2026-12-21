"""Headless Blender inspection script.

Always invoke with:
    blender --background --factory-startup --disable-autoexec <file.blend> --python inspect.py

Outputs a structured JSON block delimited by:
    <<<INSPECT_JSON>>>
    {...}
    <<<END_INSPECT_JSON>>>
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import bpy  # type: ignore[import-not-found]

START_MARKER = "<<<INSPECT_JSON>>>"
END_MARKER = "<<<END_INSPECT_JSON>>>"


def _collect_missing_files() -> list[dict[str, str]]:
    """Detect external assets that are not packed inside the .blend file."""
    missing: list[dict[str, str]] = []

    for img in bpy.data.images:
        if img.name in {"Render Result", "Viewer Node"}:
            continue
        if img.source in {"GENERATED", "VIEWER"}:
            continue
        if img.packed_file is None and img.filepath:
            missing.append(
                {
                    "type": "image",
                    "name": img.name,
                    "filepath": img.filepath,
                }
            )

    for lib in bpy.data.libraries:
        if getattr(lib, "packed_file", None) is None and lib.filepath:
            missing.append(
                {
                    "type": "library",
                    "name": lib.name,
                    "filepath": lib.filepath,
                }
            )

    for font in bpy.data.fonts:
        if font.filepath in {"", "<builtin>"}:
            continue
        if font.packed_file is None:
            missing.append(
                {
                    "type": "font",
                    "name": font.name,
                    "filepath": font.filepath,
                }
            )

    for sound in bpy.data.sounds:
        if sound.packed_file is None and sound.filepath:
            missing.append(
                {
                    "type": "sound",
                    "name": sound.name,
                    "filepath": sound.filepath,
                }
            )

    for vol in getattr(bpy.data, "volumes", []):
        if getattr(vol, "packed_file", None) is None and getattr(vol, "filepath", ""):
            missing.append(
                {
                    "type": "volume",
                    "name": vol.name,
                    "filepath": vol.filepath,
                }
            )

    for clip in getattr(bpy.data, "movieclips", []):
        if getattr(clip, "filepath", ""):
            missing.append(
                {
                    "type": "movieclip",
                    "name": clip.name,
                    "filepath": clip.filepath,
                }
            )

    return missing


def _check_point_cache(
    obj_name: str,
    mod_name: str,
    physics_type: str,
    point_cache: Any,
) -> dict[str, str] | None:
    if point_cache is None:
        return None

    use_external = bool(getattr(point_cache, "use_external", False))
    is_baked = bool(getattr(point_cache, "is_baked", False))
    filepath = str(getattr(point_cache, "filepath", "") or "")

    if use_external:
        abs_path = bpy.path.abspath(filepath) if filepath else ""
        exists = bool(abs_path and os.path.exists(abs_path))
        return {
            "object": obj_name,
            "modifier": mod_name,
            "physics_type": physics_type,
            "severity": "error",
            "reason": "missing_external_cache" if not exists else "external_cache_unportable",
            "filepath": filepath,
        }

    if not is_baked:
        return {
            "object": obj_name,
            "modifier": mod_name,
            "physics_type": physics_type,
            "severity": "warning",
            "reason": "unbaked_simulation",
            "filepath": filepath,
        }

    return None


def _collect_physics_warnings() -> list[dict[str, str]]:
    """Inspect Fluid/Smoke, Cloth, SoftBody, Dynamic Paint, and Particle caches."""
    findings: list[dict[str, str]] = []

    for obj in bpy.data.objects:
        for mod in obj.modifiers:
            mod_type = mod.type

            if mod_type == "FLUID" and getattr(mod, "fluid_type", "") == "DOMAIN":
                domain = getattr(mod, "domain_settings", None)
                if domain is None:
                    continue
                cache_type = str(getattr(domain, "cache_type", "REPLAY"))
                cache_dir = str(getattr(domain, "cache_directory", "") or "")
                abs_cache_dir = bpy.path.abspath(cache_dir) if cache_dir else ""
                cache_exists = bool(
                    abs_cache_dir
                    and Path(abs_cache_dir).is_dir()
                    and any(Path(abs_cache_dir).iterdir())
                )
                is_baked = bool(
                    getattr(domain, "is_cache_baked_any", False)
                    or getattr(domain, "is_cache_baked_data", False)
                )

                if cache_type in {"ALL", "MODULAR"} and not cache_exists:
                    findings.append(
                        {
                            "object": obj.name,
                            "modifier": mod.name,
                            "physics_type": "FLUID",
                            "severity": "error",
                            "reason": "missing_external_cache",
                            "filepath": cache_dir,
                        }
                    )
                elif not is_baked:
                    findings.append(
                        {
                            "object": obj.name,
                            "modifier": mod.name,
                            "physics_type": "FLUID",
                            "severity": "warning",
                            "reason": "unbaked_simulation",
                            "filepath": cache_dir,
                        }
                    )

            elif mod_type == "CLOTH":
                finding = _check_point_cache(
                    obj.name,
                    mod.name,
                    "CLOTH",
                    getattr(mod, "point_cache", None),
                )
                if finding:
                    findings.append(finding)

            elif mod_type == "SOFT_BODY":
                finding = _check_point_cache(
                    obj.name,
                    mod.name,
                    "SOFT_BODY",
                    getattr(mod, "point_cache", None),
                )
                if finding:
                    findings.append(finding)

            elif mod_type == "DYNAMIC_PAINT" and getattr(mod, "ui_type", "") == "CANVAS":
                canvas = getattr(mod, "canvas_settings", None)
                if canvas is not None:
                    for surface in getattr(canvas, "canvas_surfaces", []):
                        finding = _check_point_cache(
                            obj.name,
                            f"{mod.name}:{surface.name}",
                            "DYNAMIC_PAINT",
                            getattr(surface, "point_cache", None),
                        )
                        if finding:
                            findings.append(finding)

        for psys in getattr(obj, "particle_systems", []):
            psys_settings = getattr(psys, "settings", None)
            if psys_settings and getattr(psys_settings, "physics_type", "NO") == "NO":
                continue
            finding = _check_point_cache(
                obj.name,
                psys.name,
                "PARTICLE_SYSTEM",
                getattr(psys, "point_cache", None),
            )
            if finding:
                findings.append(finding)

    return findings


def build_report() -> dict[str, Any]:
    scene = bpy.context.scene
    render = scene.render
    cycles = getattr(scene, "cycles", None)

    frame_start = int(scene.frame_start)
    frame_end = int(scene.frame_end)
    frame_step = max(1, int(getattr(scene, "frame_step", 1)))
    total_frames = (
        ((frame_end - frame_start) // frame_step) + 1 if frame_end >= frame_start else 0
    )

    blender_version = ".".join(str(v) for v in bpy.app.version)
    file_version_tuple = getattr(bpy.data, "version", (0, 0, 0))
    file_blender_version = ".".join(str(v) for v in file_version_tuple)

    samples = int(getattr(cycles, "samples", 0)) if cycles is not None else 0

    return {
        "blender_version": blender_version,
        "file_blender_version": file_blender_version,
        "scene_name": scene.name,
        "render_engine": str(render.engine),
        "has_camera": scene.camera is not None,
        "frame_start": frame_start,
        "frame_end": frame_end,
        "frame_step": frame_step,
        "total_frames": total_frames,
        "resolution_x": int(render.resolution_x),
        "resolution_y": int(render.resolution_y),
        "resolution_percentage": int(render.resolution_percentage),
        "samples": samples,
        "file_format": str(render.image_settings.file_format),
        "missing_files": _collect_missing_files(),
        "unbaked_physics_warnings": _collect_physics_warnings(),
    }


def main() -> None:
    report = build_report()
    print(START_MARKER, flush=True)
    print(json.dumps(report, ensure_ascii=False), flush=True)
    print(END_MARKER, flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # pragma: no cover - runs inside Blender runtime
        print(f"INSPECT_ERROR: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
