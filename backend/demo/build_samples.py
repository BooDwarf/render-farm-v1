"""Builds the sample scenes that visitors can order in demo mode.

Each scene is modelled by this script, saved as a normal .blend and rendered once with
Cycles. The frames and their measured render times are stored next to the .blend, so the
replay provider (app/providers/render/replay.py) can serve them on a host without Blender.

Run it with Blender's Python, or with the `bpy` package from PyPI:

    python demo/build_samples.py            # every scene
    python demo/build_samples.py onda       # one scene
    python demo/build_samples.py onda --stills 1,12   # quick look, writes to /tmp
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import math
import runpy
import time
from pathlib import Path

import bpy
from mathutils import Vector

SCENES_DIR = Path(__file__).resolve().parent / "scenes"

ORANGE = (0.55, 0.115, 0.012)
GRAPHITE = (0.022, 0.021, 0.020)
CREAM = (0.80, 0.76, 0.69)


def material(name, color, *, rough=0.45, metal=0.0, glass=0.0, coat=0.0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metal
    bsdf.inputs["Transmission Weight"].default_value = glass
    bsdf.inputs["Coat Weight"].default_value = coat
    return mat


def aim(obj, target):
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()


def area_light(name, location, target, *, power, size, color=(1, 1, 1)):
    data = bpy.data.lights.new(name, "AREA")
    data.energy, data.size, data.color = power, size, color
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    obj.location = location
    aim(obj, target)


def camera(location, target, *, lens=50, fstop=None):
    data = bpy.data.cameras.new("Camera")
    data.lens = lens
    if fstop:
        data.dof.use_dof = True
        data.dof.focus_distance = (Vector(target) - Vector(location)).length
        data.dof.aperture_fstop = fstop
    obj = bpy.data.objects.new("Camera", data)
    bpy.context.collection.objects.link(obj)
    obj.location = location
    aim(obj, target)
    bpy.context.scene.camera = obj


def base_scene(*, width, height, frames, samples, world):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    scene.render.resolution_x, scene.render.resolution_y = width, height
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.frame_start, scene.frame_end = 1, frames
    scene.render.fps = 24
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.world = bpy.data.worlds.new("World")
    scene.world.use_nodes = True
    background = next(n for n in scene.world.node_tree.nodes if n.type == "BACKGROUND")
    background.inputs[0].default_value = (*world, 1)
    return scene


def assign(obj, mat, *, smooth=False):
    obj.data.materials.append(mat)
    if smooth:
        bpy.ops.object.shade_smooth()


def bevel(obj, width, segments=4):
    mod = obj.modifiers.new("Bevel", "BEVEL")
    mod.width, mod.segments = width, segments


def backdrop(mat, *, y=7.0, z=0.0):
    """Studio sweep: a floor that curves up into a wall."""
    radius, half = 3.0, 30.0
    profile = [(-20.0, z)]
    for i in range(17):
        a = math.pi / 2 * i / 16
        profile.append((y - radius + radius * math.sin(a), z + radius - radius * math.cos(a)))
    profile.append((y, z + 25))
    verts = [(x, py, pz) for x in (-half, half) for py, pz in profile]
    n = len(profile)
    faces = [(i, n + i, n + i + 1, i + 1) for i in range(n - 1)]
    mesh = bpy.data.meshes.new("Backdrop")
    mesh.from_pydata(verts, [], faces)
    mesh.shade_smooth()
    obj = bpy.data.objects.new("Backdrop", mesh)
    obj.data.materials.append(mat)
    bpy.context.collection.objects.link(obj)


def build_onda():
    """A field of blocks with a ripple crossing it. Loops."""
    frames, size = 36, 13
    base_scene(width=640, height=360, frames=frames, samples=48, world=(0.10, 0.10, 0.11))
    graphite = material("Graphite", GRAPHITE, rough=0.32, coat=0.4)
    orange = material("Orange", ORANGE, rough=0.35, coat=0.4)
    floor = material("Floor", GRAPHITE, rough=0.7)
    bpy.ops.mesh.primitive_plane_add(size=80, location=(0, 0, -1.2))
    assign(bpy.context.object, floor)
    half = (size - 1) / 2
    for i in range(size):
        for j in range(size):
            x, y = i - half, j - half
            dist = math.hypot(x, y)
            bpy.ops.mesh.primitive_cube_add(size=0.9, location=(x, y, 0))
            block = bpy.context.object
            block.scale.z = 1.8
            bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
            bevel(block, 0.07)
            assign(block, orange if 2.6 < dist < 3.7 else graphite)
            for frame in range(1, frames + 2):
                phase = 2 * math.pi * (frame - 1) / frames
                block.location.z = 0.85 * math.exp(-dist * 0.13) * math.sin(phase - dist * 0.85)
                block.keyframe_insert("location", index=2, frame=frame)
    area_light("Key", (-7, 5, 8), (0, 0, 0), power=1500, size=4, color=(1, 0.90, 0.78))
    area_light("Rim", (8, 7, 4), (0, 0, 0), power=900, size=3, color=(0.70, 0.82, 1))
    camera((9.2, -9.2, 8.0), (0, 0, -0.3), lens=50)


def build_giroscopio():
    """Three nested metal rings turning around a glass sphere. Loops."""
    frames = 36
    base_scene(width=640, height=360, frames=frames, samples=64, world=(0.22, 0.21, 0.20))
    backdrop(material("Backdrop", CREAM, rough=0.8), y=6, z=-2.05)
    brass = material("Brass", (0.78, 0.47, 0.18), rough=0.18, metal=1)
    steel = material("Steel", (0.55, 0.55, 0.56), rough=0.16, metal=1)
    dark = material("Dark", GRAPHITE, rough=0.25, coat=0.6)
    glass = material("Orange glass", (1.0, 0.42, 0.10), rough=0.0, glass=1)
    rings = [(1.75, 0.085, dark, (0, 0, 1)), (1.42, 0.075, steel, (1, 0, 0)),
             (1.10, 0.065, brass, (0, 1, 0))]
    for index, (radius, thickness, mat, axis) in enumerate(rings):
        bpy.ops.mesh.primitive_torus_add(
            major_radius=radius, minor_radius=thickness, major_segments=128, minor_segments=24,
            rotation=(math.pi / 2, 0, 0),
        )
        ring = bpy.context.object
        bpy.ops.object.transform_apply(rotation=True)
        assign(ring, mat, smooth=True)
        ring.rotation_mode = "XYZ"
        for frame in range(1, frames + 2):
            turn = math.pi * (frame - 1) / frames  # a ring looks the same after half a turn
            ring.rotation_euler = [a * (turn + 0.5 + index * 0.5) for a in axis]
            if axis[2] == 0:
                ring.rotation_euler.z = 0.35 * index
            ring.keyframe_insert("rotation_euler", frame=frame)
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.62, segments=96, ring_count=48)
    assign(bpy.context.object, glass, smooth=True)
    bpy.ops.mesh.primitive_cylinder_add(radius=0.95, depth=0.22, location=(0, 0, -1.94),
                                        vertices=128)
    bevel(bpy.context.object, 0.04)
    assign(bpy.context.object, dark)
    area_light("Key", (-4, -3, 5), (0, 0, 0), power=420, size=2.5, color=(1, 0.93, 0.84))
    area_light("Fill", (5, -3, 2), (0, 0, 0), power=140, size=4, color=(0.80, 0.88, 1))
    area_light("Top", (0, 2.5, 5.5), (0, 1, 0), power=220, size=3)
    camera((0, -8.6, 1.1), (0, 0, -0.14), lens=40)


def lathe(name, profile, mat, location, *, thickness=0.05):
    """Revolves a (radius, height) profile around Z."""
    steps = 96
    verts = [
        (r * math.cos(2 * math.pi * s / steps), r * math.sin(2 * math.pi * s / steps), h)
        for r, h in profile for s in range(steps)
    ]
    faces = [
        (i * steps + s, i * steps + (s + 1) % steps, (i + 1) * steps + (s + 1) % steps,
         (i + 1) * steps + s)
        for i in range(len(profile) - 1) for s in range(steps)
    ]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.shade_smooth()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.location = location
    solid = obj.modifiers.new("Solidify", "SOLIDIFY")
    solid.thickness, solid.offset = thickness, -1
    subsurf = obj.modifiers.new("Subdivision", "SUBSURF")
    subsurf.levels = subsurf.render_levels = 2
    obj.data.materials.append(mat)


def build_vitrine():
    """Product still: ceramics on plinths. One frame."""
    base_scene(width=1280, height=720, frames=1, samples=160, world=(0.16, 0.15, 0.145))
    backdrop(material("Backdrop", (0.62, 0.52, 0.42), rough=0.85), y=5)
    clay = material("Clay", ORANGE, rough=0.55)
    cream = material("Cream glaze", CREAM, rough=0.22, coat=0.8)
    dark = material("Dark glaze", GRAPHITE, rough=0.20, coat=0.8)
    plinth = material("Plinth", (0.70, 0.62, 0.53), rough=0.8)
    brass = material("Brass", (0.80, 0.50, 0.20), rough=0.2, metal=1)
    for x, y, w, h in [(-1.75, 0.5, 1.5, 1.05), (0.1, 0.0, 1.75, 0.42), (2.0, 0.6, 1.4, 0.75)]:
        bpy.ops.mesh.primitive_cube_add(size=1, location=(x, y, h / 2))
        block = bpy.context.object
        block.scale = (w, w, h)
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        bevel(block, 0.025)
        assign(block, plinth)
    vase = [(0.02, 0), (0.30, 0), (0.44, 0.16), (0.56, 0.48), (0.54, 0.82), (0.36, 1.10),
            (0.19, 1.30), (0.16, 1.52), (0.24, 1.66)]
    lathe("Vase", vase, clay, (0.1, 0.0, 0.42))
    bowl = [(0.02, 0), (0.20, 0.0), (0.22, 0.05), (0.42, 0.18), (0.56, 0.40), (0.60, 0.52)]
    lathe("Bowl", bowl, cream, (2.0, 0.6, 0.75))
    bottle = [(0.02, 0), (0.26, 0), (0.33, 0.10), (0.34, 0.46), (0.28, 0.66), (0.11, 0.84),
              (0.085, 1.14), (0.13, 1.20)]
    lathe("Bottle", bottle, dark, (-1.95, 0.45, 1.05))
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.25, segments=64, ring_count=32,
                                         location=(-1.35, 0.05, 1.30))
    assign(bpy.context.object, brass, smooth=True)
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.30, segments=64, ring_count=32,
                                         location=(1.05, -1.15, 0.30))
    assign(bpy.context.object, cream, smooth=True)
    bpy.ops.mesh.primitive_torus_add(major_radius=0.34, minor_radius=0.09, major_segments=96,
                                     minor_segments=24, location=(-0.95, -1.35, 0.09))
    assign(bpy.context.object, dark, smooth=True)
    area_light("Window", (-5, -2.5, 5), (0, 0, 0.6), power=620, size=2.2, color=(1, 0.88, 0.74))
    area_light("Fill", (5, -4, 3), (0, 0, 0.6), power=110, size=5, color=(0.78, 0.87, 1))
    camera((0.1, -8.4, 2.3), (0.1, 0, 0.92), lens=56, fstop=4)


BUILDERS = {"onda": build_onda, "giroscopio": build_giroscopio, "vitrine": build_vitrine}


def render(scene_id, *, stills=None):
    BUILDERS[scene_id]()
    scene = bpy.context.scene
    if stills:
        out, numbers = Path("/tmp"), stills
    else:
        out = SCENES_DIR / scene_id
        (out / "frames").mkdir(parents=True, exist_ok=True)
        numbers = range(scene.frame_start, scene.frame_end + 1)
        bpy.ops.wm.save_as_mainfile(filepath=str(out / "scene.blend"), compress=True)
    seconds = {}
    for number in numbers:
        scene.frame_set(number)
        name = f"{scene_id}_{number}.png" if stills else f"frames/frame_{number:06d}.png"
        scene.render.filepath = str(out / name)
        started = time.monotonic()
        bpy.ops.render.render(write_still=True)
        seconds[str(number)] = round(time.monotonic() - started, 2)
    if not stills:
        (out / "timings.json").write_text(json.dumps(seconds, indent=1) + "\n", encoding="utf-8")
    print(scene_id, seconds)


def inspect(scene_id):
    """Save what the worker's own inspection script reports, so the demo shows a real report."""
    folder = SCENES_DIR / scene_id
    bpy.ops.wm.open_mainfile(filepath=str(folder / "scene.blend"))
    output = io.StringIO()
    script = Path(__file__).resolve().parents[1] / "worker" / "inspect.py"
    with contextlib.redirect_stdout(output):
        runpy.run_path(str(script), run_name="__main__")
    text = output.getvalue()
    report = text.split("<<<INSPECT_JSON>>>")[1].split("<<<END_INSPECT_JSON>>>")[0]
    (folder / "inspection.json").write_text(
        json.dumps(json.loads(report), indent=1) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("scene", nargs="?", choices=sorted(BUILDERS))
    parser.add_argument("--stills", default="", help="comma-separated frames, written to /tmp")
    parser.add_argument("--inspect-only", action="store_true", help="only redo inspection.json")
    options = parser.parse_args()
    chosen = [int(n) for n in options.stills.split(",") if n]
    for scene_name in [options.scene] if options.scene else BUILDERS:
        if not options.inspect_only:
            render(scene_name, stills=chosen)
        if not chosen:
            inspect(scene_name)
