"""Pure Cycles render time parser (stdlib only, no app dependencies).

Parses Blender Cycles stdout to extract pure rendering time per frame,
discounting startup, scene synchronization, BVH construction, and file saving.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Matches: "Fra:12 Mem:45.2M ... | Time:00:08.90 | ... | Sample 64/64"
_FRA_PROGRESS_RE = re.compile(
    r"Fra:(?P<frame>-?\d+)\b.*?\|\s*Time:(?P<time>\d+:\d+(?::\d+)?(?:\.\d+)?)\s*\|(?P<rest>.*)"
)

# Matches end-of-frame summary: "Time: 00:12.45 (Saving: 00:00.31)" or "Time: 00:12.45"
_SUMMARY_TIME_RE = re.compile(
    r"^\s*Time:\s*(?P<total>\d+:\d+(?::\d+)?(?:\.\d+)?)"
    r"(?:\s*\(Saving:\s*(?P<saving>\d+:\d+(?::\d+)?(?:\.\d+)?)\))?"
)

# Printed by the worker's own Blender script around each render
_MEASURED_RE = re.compile(r"^<<<RENDER_SEC (\d+(?:\.\d+)?)>>>", re.MULTILINE)

# Pre-render phases whose elapsed time should be excluded from pure render time
_PRERENDER_KEYWORDS = (
    "initializing",
    "synchronizing",
    "updating",
    "building bvh",
    "loading render kernels",
    "copying",
    "waiting for",
    "loading denoising",
    "compiling",
)

# Active Cycles rendering / sampling phases
_RENDERING_KEYWORDS = (
    "sample ",
    "path tracing",
    "rendering ",
    "denoising",
    "finished",
)


@dataclass(frozen=True, slots=True)
class CyclesTimingResult:
    pure_render_sec: float
    total_frame_sec: float
    startup_bvh_sec: float
    saving_sec: float
    matched_lines: int


def parse_blender_timestamp(raw: str) -> float:
    """Convert Blender timestamp ('MM:SS.cc' or 'HH:MM:SS.cc') into seconds."""
    parts = raw.strip().split(":")
    if len(parts) == 2:
        minutes = int(parts[0])
        seconds = float(parts[1])
        return round(minutes * 60.0 + seconds, 4)
    if len(parts) == 3:
        hours = int(parts[0])
        minutes = int(parts[1])
        seconds = float(parts[2])
        return round(hours * 3600.0 + minutes * 60.0 + seconds, 4)
    return round(float(raw.strip()), 4)


def _is_prerender_phase(detail: str) -> bool:
    lower = detail.lower()
    if any(kw in lower for kw in _RENDERING_KEYWORDS):
        return False
    return any(kw in lower for kw in _PRERENDER_KEYWORDS)


def _is_rendering_phase(detail: str) -> bool:
    lower = detail.lower()
    return any(kw in lower for kw in _RENDERING_KEYWORDS)


def parse_pure_cycles_render_time(
    stdout: str,
    *,
    frame_number: int | None = None,
) -> CyclesTimingResult | None:
    """Extract pure Cycles render time for a single rendered frame from Blender stdout.

    When BVH/synchronization timestamps appear before sampling begins, that setup time
    is subtracted from the render completion time so pricing reflects pure GPU render time.
    """
    matched_lines = 0
    seen_rendering = False
    last_prerender_sec = 0.0
    last_render_sec: float | None = None
    finished_sec: float | None = None
    max_fra_time_sec: float | None = None

    summary_total_sec: float | None = None
    summary_saving_sec = 0.0

    for line in stdout.splitlines():
        fra_match = _FRA_PROGRESS_RE.search(line)
        if fra_match:
            parsed_frame = int(fra_match.group("frame"))
            if frame_number is not None and parsed_frame != frame_number:
                continue

            matched_lines += 1
            t_sec = parse_blender_timestamp(fra_match.group("time"))
            rest = fra_match.group("rest")
            if max_fra_time_sec is None or t_sec > max_fra_time_sec:
                max_fra_time_sec = t_sec

            if not seen_rendering and _is_prerender_phase(rest):
                last_prerender_sec = max(last_prerender_sec, t_sec)
            elif _is_rendering_phase(rest):
                seen_rendering = True
                last_render_sec = t_sec
                if "finished" in rest.lower():
                    finished_sec = t_sec
            continue

        sum_match = _SUMMARY_TIME_RE.match(line)
        if sum_match:
            matched_lines += 1
            summary_total_sec = parse_blender_timestamp(sum_match.group("total"))
            if sum_match.group("saving"):
                summary_saving_sec = parse_blender_timestamp(sum_match.group("saving"))

    if matched_lines == 0:
        # Newer Blender versions print no progress lines, so use the worker's own measurement.
        measured = _MEASURED_RE.findall(stdout)
        if not measured:
            return None
        seconds = max(0.01, round(float(measured[-1]), 4))
        return CyclesTimingResult(
            pure_render_sec=seconds,
            total_frame_sec=seconds,
            startup_bvh_sec=0.0,
            saving_sec=0.0,
            matched_lines=1,
        )

    # Determine end of pure rendering (excluding file saving)
    if finished_sec is not None:
        render_end_sec = finished_sec
    elif last_render_sec is not None:
        render_end_sec = last_render_sec
    elif summary_total_sec is not None:
        render_end_sec = max(0.0, summary_total_sec - summary_saving_sec)
    elif max_fra_time_sec is not None:
        render_end_sec = max_fra_time_sec
    else:
        return None

    total_frame_sec = (
        summary_total_sec
        if summary_total_sec is not None
        else max(render_end_sec, max_fra_time_sec or 0.0)
    )

    startup_bvh_sec = last_prerender_sec if render_end_sec > last_prerender_sec else 0.0
    pure_render_sec = max(0.01, round(render_end_sec - startup_bvh_sec, 4))

    return CyclesTimingResult(
        pure_render_sec=pure_render_sec,
        total_frame_sec=round(total_frame_sec, 4),
        startup_bvh_sec=round(startup_bvh_sec, 4),
        saving_sec=round(summary_saving_sec, 4),
        matched_lines=matched_lines,
    )


def parse_cycles_log_by_frame(stdout: str) -> dict[int, CyclesTimingResult]:
    """Parse multi-frame Blender stdout and return CyclesTimingResult per frame number."""
    frame_buffers: dict[int, list[str]] = {}
    current_frame: int | None = None

    for line in stdout.splitlines():
        fra_match = _FRA_PROGRESS_RE.search(line)
        if fra_match:
            current_frame = int(fra_match.group("frame"))
            frame_buffers.setdefault(current_frame, []).append(line)
        elif current_frame is not None and _SUMMARY_TIME_RE.match(line):
            frame_buffers.setdefault(current_frame, []).append(line)

    results: dict[int, CyclesTimingResult] = {}
    for frame_num, lines in frame_buffers.items():
        parsed = parse_pure_cycles_render_time("\n".join(lines), frame_number=frame_num)
        if parsed is not None:
            results[frame_num] = parsed
    return results
