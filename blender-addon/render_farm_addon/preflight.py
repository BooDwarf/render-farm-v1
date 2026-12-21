"""Local pre-flight checks, mirroring the server's acceptance rules.

This module must stay free of ``bpy`` imports so it can be unit tested under
plain CPython. Scene data arrives as a :class:`SceneSnapshot` built by
``bpy_adapter.py``.

Source of truth for the limits and traversal rules:
    backend/app/services/inspection_service.py  (evaluate_inspection_report)
    backend/worker/inspect.py                   (_collect_missing_files)
    backend/app/services/blend_validator.py     (sanitize_and_validate_filename)

The server always re-checks everything. These checks only exist to fail fast,
before the artist spends time uploading a file that would be rejected.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Mirrors Settings.max_frames / max_resolution_* / max_samples (backend defaults)
MAX_FRAMES = 1000
MAX_RESOLUTION_WIDTH = 8192
MAX_RESOLUTION_HEIGHT = 8192
MAX_SAMPLES = 4096
MAX_UPLOAD_SIZE_BYTES = 1_073_741_824  # 1 GB

# Mirrors inspection_service.SUPPORTED_IMAGE_FORMATS handling: anything else
# is converted to PNG by the server, which is a warning rather than a rejection.
SUPPORTED_IMAGE_FORMATS = frozenset(
    {
        "PNG",
        "JPEG",
        "OPEN_EXR",
        "OPEN_EXR_MULTILAYER",
        "TIFF",
        "BMP",
        "TARGA",
        "TARGA_RAW",
        "WEBP",
    }
)

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._ -]")


class FilenameError(ValueError):
    """Raised when a filename cannot be turned into an acceptable .blend name."""


@dataclass(frozen=True)
class MissingFile:
    """An external asset that is not packed into the .blend file."""

    type: str
    name: str
    filepath: str


@dataclass(frozen=True)
class SceneSnapshot:
    """Plain mirror of the fields worker/inspect.py reports to the backend."""

    scene_name: str = "Scene"
    render_engine: str = "CYCLES"
    has_camera: bool = True
    frame_start: int = 1
    frame_end: int = 1
    frame_step: int = 1
    resolution_x: int = 1920
    resolution_y: int = 1080
    resolution_percentage: int = 100
    samples: int = 128
    file_format: str = "PNG"
    missing_files: tuple[MissingFile, ...] = ()
    blender_version: str = ""

    @property
    def total_frames(self) -> int:
        """Frame count using the same formula as worker/inspect.py:build_report."""
        step = max(1, int(self.frame_step))
        if self.frame_end < self.frame_start:
            return 0
        return ((self.frame_end - self.frame_start) // step) + 1

    @property
    def effective_resolution(self) -> tuple[int, int]:
        pct = int(self.resolution_percentage)
        return (
            round(int(self.resolution_x) * pct / 100),
            round(int(self.resolution_y) * pct / 100),
        )


@dataclass
class PreflightResult:
    """Outcome of the local checks."""

    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def sanitize_blend_filename(filename: str) -> str:
    """Mirror of backend sanitize_and_validate_filename so the shown name matches."""
    raw = (filename or "").strip()
    basename = raw.replace("\\", "/").split("/")[-1].strip()
    if not basename or basename in {".", ".."}:
        raise FilenameError("Invalid file name.")

    lower = basename.lower()
    if lower.endswith(".zip"):
        raise FilenameError("ZIP archives are not supported. Send the .blend file itself.")
    if not lower.endswith(".blend"):
        raise FilenameError("Only .blend files are accepted.")

    cleaned = _SAFE_FILENAME_RE.sub("_", basename)
    if len(cleaned) > 255:
        cleaned = cleaned[:249] + ".blend"
    return cleaned


def _describe_missing(items: tuple[MissingFile, ...]) -> str:
    preview = [item.filepath or item.name or "file" for item in items[:5]]
    extra = len(items) - len(preview)
    suffix = f" (and {extra} more)" if extra > 0 else ""
    return ", ".join(preview) + suffix


def check_scene(snapshot: SceneSnapshot) -> PreflightResult:
    """Apply the same accept/reject rules the backend applies after inspection."""
    result = PreflightResult()

    engine = str(snapshot.render_engine).upper()
    if engine != "CYCLES":
        label = " (EEVEE)" if "EEVEE" in engine else ""
        result.errors.append(
            f"Render engine '{engine or 'UNKNOWN'}'{label} is not supported. "
            "Set the scene's Render Engine to Cycles."
        )

    if not snapshot.has_camera:
        result.errors.append("The scene has no active camera. Set one before submitting.")

    total_frames = snapshot.total_frames
    if total_frames <= 0 or snapshot.frame_end < snapshot.frame_start:
        result.errors.append(
            f"Invalid frame range ({snapshot.frame_start} to {snapshot.frame_end}). "
            "Check Frame Start and Frame End."
        )
    elif total_frames > MAX_FRAMES:
        result.errors.append(
            f"The scene has {total_frames} frames, above the limit of {MAX_FRAMES} per job. "
            "Split the range into smaller submissions."
        )

    effective_x, effective_y = snapshot.effective_resolution
    if (snapshot.resolution_x > 0 or snapshot.resolution_y > 0) and (
        effective_x <= 0
        or effective_y <= 0
        or effective_x > MAX_RESOLUTION_WIDTH
        or effective_y > MAX_RESOLUTION_HEIGHT
    ):
        result.errors.append(
            f"Effective resolution ({effective_x} x {effective_y}) is outside the allowed "
            f"range (maximum {MAX_RESOLUTION_WIDTH} x {MAX_RESOLUTION_HEIGHT})."
        )

    if snapshot.samples > MAX_SAMPLES:
        result.errors.append(
            f"Cycles is set to {snapshot.samples} samples, above the limit of "
            f"{MAX_SAMPLES} per job."
        )

    if snapshot.missing_files:
        result.errors.append(
            f"{len(snapshot.missing_files)} external file(s) are not packed: "
            f"{_describe_missing(snapshot.missing_files)}. "
            "Use Pack Resources (button above) or File > External Data > Pack Resources."
        )

    raw_format = str(snapshot.file_format).upper()
    if raw_format not in SUPPORTED_IMAGE_FORMATS:
        result.warnings.append(
            f"Output format '{raw_format}' will be converted to a PNG image sequence."
        )

    return result


def check_upload_size(size_bytes: int) -> PreflightResult:
    """Validate the saved file size against the backend's 1 GB upload limit."""
    result = PreflightResult()
    if size_bytes <= 0:
        result.errors.append("The saved .blend file is empty.")
    elif size_bytes > MAX_UPLOAD_SIZE_BYTES:
        limit_gb = MAX_UPLOAD_SIZE_BYTES / (1024**3)
        actual_gb = size_bytes / (1024**3)
        result.errors.append(
            f"The file is {actual_gb:.2f} GB, above the {limit_gb:.0f} GB limit."
        )
    return result


def validate_email(email: str) -> str:
    """Mirror of CreateJobRequest.validate_email_format."""
    cleaned = (email or "").strip().lower()
    if "@" not in cleaned or "." not in cleaned.split("@")[-1]:
        raise ValueError("Enter a valid e-mail address in the add-on preferences.")
    return cleaned
