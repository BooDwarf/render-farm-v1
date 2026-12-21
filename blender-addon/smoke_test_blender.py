"""Install + enable smoke test, run inside Blender:

    blender --background --factory-startup --python blender-addon/smoke_test_blender.py -- <zip>

Installs into a throwaway user repository, enables the extension, checks that
all classes registered, runs the local pre-flight on the default scene, then
disables and removes it again. Exits non-zero on any failure.
"""

from __future__ import annotations

import sys
import traceback

import addon_utils  # type: ignore[import-not-found]
import bpy  # type: ignore[import-not-found]

MODULE = "bl_ext.user_default.render_farm_addon"


def main() -> None:
    zip_path = sys.argv[sys.argv.index("--") + 1]
    print(f"Blender {bpy.app.version_string}; installing {zip_path}")

    bpy.ops.extensions.package_install_files(
        filepath=zip_path, repo="user_default", enable_on_install=True
    )
    loaded_default, loaded_state = addon_utils.check(MODULE)
    assert loaded_state, f"{MODULE} did not enable (default={loaded_default})"

    for op in ("pack_resources", "preflight", "open_job", "submit"):
        assert hasattr(bpy.ops.renderfarm, op), f"operator renderfarm.{op} missing"
    assert hasattr(bpy.types, "VIEW3D_PT_renderfarm"), "panel not registered"
    assert hasattr(bpy.types.Scene, "render_farm_state"), "scene state not registered"
    prefs = bpy.context.preferences.addons[MODULE].preferences
    assert prefs.api_url == "http://localhost:8000", prefs.api_url

    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    result = bpy.ops.renderfarm.preflight()
    print(f"preflight on default scene -> {result}")
    assert result == {"FINISHED"}, result

    # bpy.ops raises RuntimeError when an operator reports {'ERROR'}, so the
    # rejection path surfaces as an exception rather than a {'CANCELLED'} result.
    scene.render.engine = "BLENDER_WORKBENCH"
    try:
        result = bpy.ops.renderfarm.preflight()
    except RuntimeError as exc:
        assert "not supported" in str(exc), exc
        print("non-Cycles scene correctly rejected")
    else:
        assert result == {"CANCELLED"}, f"non-Cycles scene should fail preflight: {result}"
    finally:
        scene.render.engine = "CYCLES"

    addon_utils.disable(MODULE)
    assert not hasattr(bpy.types.Scene, "render_farm_state"), "unregister left state behind"
    bpy.ops.extensions.package_uninstall(repo_index=_user_repo_index(), pkg_id="render_farm_addon")
    print("SMOKE TEST PASSED")


def _user_repo_index() -> int:
    for index, repo in enumerate(bpy.context.preferences.extensions.repos):
        if repo.module == "user_default":
            return index
    raise RuntimeError("user_default repository not found")


try:
    main()
except Exception:  # noqa: BLE001 - report every failure to the shell
    traceback.print_exc()
    sys.exit(1)
