"""Make the pictures the website shows for each sample scene, from the rendered frames.

Run from backend/ after build_samples.py:  python demo/build_site_images.py
Writes a poster (.jpg) and, for animations, a loop (.webp) to frontend/public/samples.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

SCENES_DIR = Path(__file__).resolve().parent / "scenes"
OUTPUT_DIR = Path(__file__).resolve().parents[2] / "frontend" / "public" / "samples"
FRAME_DURATION_MS = 83  # 12 frames per second, the same speed as the site's player


def build_images(scene_dir: Path) -> None:
    frames = [
        Image.open(path).convert("RGB") for path in sorted((scene_dir / "frames").glob("*.png"))
    ]
    if not frames:
        print(f"{scene_dir.name}: no frames yet, skipped")
        return
    frames[len(frames) // 3].save(OUTPUT_DIR / f"{scene_dir.name}.jpg", quality=86)
    if len(frames) > 1:
        frames[0].save(
            OUTPUT_DIR / f"{scene_dir.name}.webp",
            save_all=True,
            append_images=frames[1:],
            duration=FRAME_DURATION_MS,
            loop=0,
            quality=72,
            method=6,
        )


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for scene_dir in sorted(path for path in SCENES_DIR.iterdir() if path.is_dir()):
        build_images(scene_dir)


if __name__ == "__main__":
    main()
