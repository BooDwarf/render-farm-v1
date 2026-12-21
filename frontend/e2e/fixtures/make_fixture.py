"""Build the tiny real-Blender fixture used by Playwright."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

SCENE_SCRIPT = r'''
import sys
import bpy
from mathutils import Vector

out_blend = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 4
scene.cycles.use_denoising = False
scene.render.resolution_x = 64
scene.render.resolution_y = 64
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.frame_start = 1
scene.frame_end = 3

bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 0))
cube = bpy.context.active_object
for frame, z in ((1, 0.0), (2, 0.25), (3, 0.5)):
    cube.location.z = z
    cube.keyframe_insert(data_path="location", frame=frame)

bpy.ops.mesh.primitive_plane_add(size=10, location=(0, 0, -1.1))
light_data = bpy.data.lights.new(name="E2ELight", type="AREA")
light_data.energy = 700
light_data.shape = "DISK"
light_data.size = 5
light = bpy.data.objects.new(name="E2ELight", object_data=light_data)
scene.collection.objects.link(light)
light.location = (4, -4, 6)

camera_data = bpy.data.cameras.new(name="E2ECamera")
camera = bpy.data.objects.new(name="E2ECamera", object_data=camera_data)
scene.collection.objects.link(camera)
camera.location = (4.5, -4.5, 3.2)
direction = Vector((0, 0, 0)) - camera.location
camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
scene.camera = camera
bpy.ops.wm.save_as_mainfile(filepath=out_blend)
'''


def read_root_env(root: Path, key: str) -> str | None:
    env_path = root / ".env"
    if not env_path.is_file():
        return None
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        if name.strip().lower() == key.lower():
            return value.strip().strip('"\'')
    return None


def main() -> None:
    output = Path(sys.argv[1]).resolve()
    if output.is_file() and output.stat().st_size > 0:
        print(f"[e2e] fixture cached: {output}")
        return
    root = Path(__file__).resolve().parents[3]
    configured = os.getenv("BLENDER_EXECUTABLE") or read_root_env(root, "BLENDER_EXECUTABLE") or "blender"
    blender = configured if Path(configured).is_file() else shutil.which(configured)
    if not blender:
        raise SystemExit(f"Blender executable not found: {configured}")
    output.parent.mkdir(parents=True, exist_ok=True)
    script = output.parent / "build_e2e_scene.py"
    script.write_text(SCENE_SCRIPT, encoding="utf-8")
    command = [blender, "--background", "--factory-startup", "--disable-autoexec", "--python", str(script), "--", str(output)]
    completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    script.unlink(missing_ok=True)
    if completed.returncode != 0 or not output.is_file():
        tail = (completed.stderr or completed.stdout or "")[-3000:]
        raise SystemExit(f"Failed to build E2E fixture (rc={completed.returncode}):\n{tail}")
    print(f"[e2e] generated fixture: {output} ({output.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
