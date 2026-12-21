"""Build an installable extension ZIP for Blender 4.2+ / 5.x.

Usage:
    python blender-addon/build_zip.py                 # pure-Python zipfile build
    python blender-addon/build_zip.py --blender PATH  # official `extension build`

Output: blender-addon/dist/render_farm_addon-<version>.zip
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PACKAGE = ROOT / "render_farm_addon"
DIST = ROOT / "dist"
EXCLUDED_DIRS = {"__pycache__", "tests", ".pytest_cache", ".ruff_cache"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo"}
REQUIRED_KEYS = ("schema_version", "id", "version", "name", "type", "blender_version_min")


def load_manifest() -> dict[str, object]:
    manifest_path = PACKAGE / "blender_manifest.toml"
    with manifest_path.open("rb") as handle:
        manifest = tomllib.load(handle)
    missing = [key for key in REQUIRED_KEYS if key not in manifest]
    if missing:
        raise SystemExit(f"blender_manifest.toml is missing: {', '.join(missing)}")
    if manifest["type"] != "add-on":
        raise SystemExit("Manifest type must be 'add-on'.")
    # Mirrors Blender's own manifest validation so the zipfile path fails the same way
    tagline = str(manifest.get("tagline", ""))
    if not tagline or len(tagline) > 64 or tagline[-1] in ".!?":
        raise SystemExit("Manifest tagline must be 1-64 chars and not end with punctuation.")
    if not (PACKAGE / "__init__.py").is_file():
        raise SystemExit("render_farm_addon/__init__.py is missing.")
    return manifest


def iter_package_files() -> list[Path]:
    files: list[Path] = []
    for path in sorted(PACKAGE.rglob("*")):
        rel_parts = path.relative_to(PACKAGE).parts
        if any(part in EXCLUDED_DIRS for part in rel_parts):
            continue
        if path.is_file() and path.suffix not in EXCLUDED_SUFFIXES:
            files.append(path)
    return files


def build_with_zipfile(output: Path) -> None:
    # Extensions put the manifest at the ZIP root, not inside a folder
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in iter_package_files():
            archive.write(path, path.relative_to(PACKAGE).as_posix())


def build_with_blender(blender: str, output: Path) -> None:
    subprocess.run(
        [blender, "--factory-startup", "--command", "extension", "build",
         "--source-dir", str(PACKAGE), "--output-filepath", str(output)],
        check=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", help="Path to blender executable for `extension build`")
    args = parser.parse_args()

    manifest = load_manifest()
    DIST.mkdir(exist_ok=True)
    output = DIST / f"{manifest['id']}-{manifest['version']}.zip"
    if output.exists():
        output.unlink()

    if args.blender:
        build_with_blender(args.blender, output)
    else:
        build_with_zipfile(output)

    with zipfile.ZipFile(output) as archive:
        names = archive.namelist()
    if "blender_manifest.toml" not in names or "__init__.py" not in names:
        raise SystemExit(f"Built ZIP is malformed: {names}")
    if any("tests/" in name or name.endswith(".pyc") for name in names):
        raise SystemExit(f"Built ZIP contains excluded files: {names}")

    print(f"Built {output} ({output.stat().st_size} bytes, {len(names)} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
