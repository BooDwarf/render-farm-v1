import math

import pytest

from app.core.config import Settings
from app.services.pricing_service import (
    STILL_PREVIEW_SCALE_FACTOR,
    calculate_price_quote,
    select_sample_frames,
)


def _pricing_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "provider_hourly_usd": 0.80,
        "usd_to_brl_rate": 5.80,
        "pricing_safety_margin": 1.20,
        "pricing_commercial_margin": 2.5862,
        "min_price_brl": 4.90,
        "pricing_min_job_cents": None,
        "gpu_rate_per_second_brl": None,
        "fixed_overhead_sec": 25.0,
        "budget_cap_multiplier": 1.35,
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


def test_select_sample_frames_rules() -> None:
    assert select_sample_frames(1, 1) == [1]
    assert select_sample_frames(10, 11) == [10, 11]
    assert select_sample_frames(1, 3) == [1, 2, 3]
    assert select_sample_frames(1, 100) == [1, 51, 100]
    assert select_sample_frames(10, 20, frame_step=2) == [10, 16, 20]


def test_default_pricing_floor_is_4_90_brl_and_rate_is_approx_0_0040_per_sec() -> None:
    settings = _pricing_settings()
    assert settings.effective_min_job_cents == 490

    # Small job: 5 frames total, 3 already rendered -> 2 remaining * 10s + 25s = 45s
    # 45s * ~R$ 0.0040/s = ~R$ 0.18 -> minimum floor R$ 4.90 (490 cents) applies!
    quote = calculate_price_quote(
        total_frames=5,
        sample_pure_render_secs=[10.0, 10.0, 10.0],
        rendered_reusable_frames=3,
        is_still_image=False,
        settings=settings,
    )
    assert quote.reusable_sample_frames == 3
    assert quote.remaining_frames == 2
    assert quote.estimated_total_gpu_sec == pytest.approx(45.0)
    assert quote.quoted_price_cents == 490
    assert quote.max_budget_sec == pytest.approx(round(45.0 * 1.35, 2))


def test_animation_quote_exceeding_minimum_price_at_target_l4_rate() -> None:
    settings = _pricing_settings()
    # 103 total frames, 3 already rendered -> 100 remaining * 36s + 25s = 3625s
    # At ~R$ 0.0040/s (~R$ 14.40/h), 3625s ≈ R$ 14.50 (1450 cents)
    quote = calculate_price_quote(
        total_frames=103,
        sample_pure_render_secs=[34.0, 36.0, 38.0],
        rendered_reusable_frames=3,
        is_still_image=False,
        settings=settings,
    )
    expected_hours = 3625.0 / 3600.0
    expected_gpu_cost = expected_hours * 0.80 * 5.80
    expected_raw_brl = expected_gpu_cost * 1.20 * 2.5862
    expected_cents = max(490, math.ceil(expected_raw_brl * 100.0))

    assert quote.pure_render_sec_per_frame == pytest.approx(36.0)
    assert quote.quoted_price_cents == expected_cents
    assert 1445 <= quote.quoted_price_cents <= 1455
    assert quote.max_budget_sec == pytest.approx(round(3625.0 * 1.35, 2))


def test_explicit_gpu_rate_per_second_brl_override() -> None:
    settings = _pricing_settings(gpu_rate_per_second_brl=0.0040, fixed_overhead_sec=0.0)
    # 2000 remaining GPU seconds * R$ 0.0040/s = R$ 8.00 exact (800 cents)
    quote = calculate_price_quote(
        total_frames=103,
        sample_pure_render_secs=[20.0, 20.0, 20.0],
        rendered_reusable_frames=3,
        is_still_image=False,
        settings=settings,
    )
    assert quote.quoted_price_cents == 800


def test_still_image_extrapolates_25pct_preview_and_keeps_1_remaining_frame() -> None:
    settings = _pricing_settings(fixed_overhead_sec=25.0)
    # Still image preview at 25% scale took 5.0s pure Cycles -> 5.0 / (0.25^2) = 80.0s at 100%
    quote = calculate_price_quote(
        total_frames=1,
        sample_pure_render_secs=[5.0],
        rendered_reusable_frames=1,
        is_still_image=True,
        settings=settings,
        still_preview_scale=STILL_PREVIEW_SCALE_FACTOR,
    )
    assert quote.is_still_image is True
    assert quote.reusable_sample_frames == 0
    assert quote.remaining_frames == 1
    assert quote.pure_render_sec_per_frame == pytest.approx(80.0)
    assert quote.estimated_total_gpu_sec == pytest.approx(105.0)
    assert quote.max_budget_sec == pytest.approx(round(105.0 * 1.35, 2))
    assert quote.quoted_price_cents == 490
