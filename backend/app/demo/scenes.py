"""Sample scenes a visitor can order without owning a .blend file.

Each folder in backend/demo/scenes holds:
- scene.json       title, description and file name shown on the site
- scene.blend      the real Blender project
- inspection.json  what worker/inspect.py reported for that file
- timings.json     seconds Cycles took for each frame
- frames/          the frames Cycles rendered
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.core.exceptions import JobNotFoundError


@dataclass(frozen=True)
class SampleScene:
    id: str
    title: str
    description: str
    filename: str
    folder: Path
    inspection: dict[str, Any]
    seconds: dict[int, float]

    @property
    def blend_path(self) -> Path:
        return self.folder / "scene.blend"

    @property
    def total_frames(self) -> int:
        return len(self.seconds)

    def frame_path(self, number: int) -> Path:
        return self.folder / "frames" / f"frame_{number:06d}.png"

    def frame_seconds(self, number: int) -> float:
        return self.seconds[number]


@lru_cache
def _load(root: str) -> tuple[SampleScene, ...]:
    scenes = []
    for meta_file in sorted(Path(root).glob("*/scene.json")):
        folder = meta_file.parent
        meta = json.loads(meta_file.read_text("utf-8"))
        timings = json.loads((folder / "timings.json").read_text("utf-8"))
        scenes.append(
            (
                meta["order"],
                SampleScene(
                    id=folder.name,
                    title=meta["title"],
                    description=meta["description"],
                    filename=meta["filename"],
                    folder=folder,
                    inspection=json.loads((folder / "inspection.json").read_text("utf-8")),
                    seconds={int(number): float(sec) for number, sec in timings.items()},
                ),
            )
        )
    return tuple(scene for _, scene in sorted(scenes, key=lambda item: item[0]))


def list_scenes(settings: Settings) -> tuple[SampleScene, ...]:
    return _load(settings.demo_scenes_dir)


def get_scene(settings: Settings, scene_id: str) -> SampleScene:
    for scene in list_scenes(settings):
        if scene.id == scene_id:
            return scene
    raise JobNotFoundError("Cena de exemplo não encontrada.")
