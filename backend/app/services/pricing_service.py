import math
from dataclasses import dataclass

from app.core.config import Settings

STILL_PREVIEW_SCALE_FACTOR = 0.25  # 25% width x 25% height = 1/16 pixels (16x extrapolation)


@dataclass(frozen=True, slots=True)
class PriceQuote:
    total_frames: int
    reusable_sample_frames: int
    remaining_frames: int
    is_still_image: bool
    pure_render_sec_per_frame: float
    fixed_overhead_sec: float
    estimated_total_gpu_sec: float
    estimated_gpu_hours: float
    gpu_cost_brl: float
    safety_margin: float
    commercial_margin: float
    quoted_price_cents: int
    max_budget_sec: float


def list_all_frame_numbers(frame_start: int, frame_end: int, frame_step: int = 1) -> list[int]:
    step = max(1, frame_step)
    if frame_end < frame_start:
        return []
    return list(range(frame_start, frame_end + 1, step))


def select_sample_frames(frame_start: int, frame_end: int, frame_step: int = 1) -> list[int]:
    """Select 1 frame for still image, or 2-3 spaced frames (start, middle, end) for animation."""
    all_frames = list_all_frame_numbers(frame_start, frame_end, frame_step)
    count = len(all_frames)
    if count == 0:
        return []
    if count <= 2:
        return all_frames
    return [all_frames[0], all_frames[count // 2], all_frames[-1]]


def calculate_price_quote(
    *,
    total_frames: int,
    sample_pure_render_secs: list[float],
    rendered_reusable_frames: int,
    is_still_image: bool,
    settings: Settings,
    still_preview_scale: float = STILL_PREVIEW_SCALE_FACTOR,
) -> PriceQuote:
    """Compute transparent BRL price quote and overdraft-0 max_budget_sec from pure Cycles time."""
    if total_frames <= 0:
        raise ValueError("total_frames must be positive.")
    valid_samples = [float(s) for s in sample_pure_render_secs if float(s) > 0]
    if not valid_samples:
        raise ValueError("At least one positive pure Cycles render duration is required.")

    avg_sample_sec = sum(valid_samples) / len(valid_samples)

    if is_still_image:
        if not (0.0 < still_preview_scale <= 1.0):
            raise ValueError("still_preview_scale must be between 0 and 1.")
        # Area scales quadratically with linear resolution scale (25% -> 16x pixels)
        pure_render_sec_per_frame = avg_sample_sec / (still_preview_scale**2)
        reusable = 0
        remaining_frames = 1
    else:
        pure_render_sec_per_frame = avg_sample_sec
        reusable = max(0, min(rendered_reusable_frames, total_frames))
        remaining_frames = max(0, total_frames - reusable)

    fixed_overhead_sec = float(settings.fixed_overhead_sec)
    estimated_total_gpu_sec = pure_render_sec_per_frame * remaining_frames + fixed_overhead_sec
    estimated_gpu_hours = estimated_total_gpu_sec / 3600.0
    gpu_cost_brl = estimated_gpu_hours * settings.provider_hourly_usd * settings.usd_to_brl_rate

    if settings.gpu_rate_per_second_brl is not None and settings.gpu_rate_per_second_brl > 0:
        raw_price_brl = estimated_total_gpu_sec * settings.gpu_rate_per_second_brl
    else:
        raw_price_brl = (
            gpu_cost_brl
            * settings.pricing_safety_margin
            * settings.pricing_commercial_margin
        )
    computed_cents = math.ceil(raw_price_brl * 100.0)
    quoted_price_cents = max(settings.effective_min_job_cents, computed_cents)

    max_budget_sec = round(estimated_total_gpu_sec * settings.budget_cap_multiplier, 2)

    return PriceQuote(
        total_frames=total_frames,
        reusable_sample_frames=reusable,
        remaining_frames=remaining_frames,
        is_still_image=is_still_image,
        pure_render_sec_per_frame=round(pure_render_sec_per_frame, 4),
        fixed_overhead_sec=fixed_overhead_sec,
        estimated_total_gpu_sec=round(estimated_total_gpu_sec, 2),
        estimated_gpu_hours=round(estimated_gpu_hours, 6),
        gpu_cost_brl=round(gpu_cost_brl, 4),
        safety_margin=settings.pricing_safety_margin,
        commercial_margin=settings.pricing_commercial_margin,
        quoted_price_cents=quoted_price_cents,
        max_budget_sec=max_budget_sec,
    )
