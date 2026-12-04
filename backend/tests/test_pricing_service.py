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
        "provider_hourly_usd": 1.00,
        "usd_to_brl_rate": 6.00,
        "pricing_safety_margin": 1.20,
        "pricing_commercial_margin": 1.50,
        "pricing_min_job_cents": 1500,
        "fixed_overhead_sec": 30.0,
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


def test_animation_quote_reuses_sample_frames_and_applies_formula() -> None:
    settings = _pricing_settings()
    # 103 total frames, 3 already rendered in preview -> 100 remaining frames
    # Avg pure time = 36.0s -> remaining GPU sec = 100 * 36 + 30 = 3630s
    quote = calculate_price_quote(
        total_frames=103,
        sample_pure_render_secs=[34.0, 36.0, 38.0],
        rendered_reusable_frames=3,
        is_still_image=False,
        settings=settings,
    )

    assert quote.reusable_sample_frames == 3
    assert quote.remaining_frames == 100
    assert quote.pure_render_sec_per_frame == pytest.approx(36.0)
    assert quote.estimated_total_gpu_sec == pytest.approx(3630.0)

    expected_hours = 3630.0 / 3600.0
    expected_gpu_cost_brl = expected_hours * 1.00 * 6.00
    expected_raw_brl = expected_gpu_cost_brl * 1.20 * 1.50
    expected_cents = max(1500, math.ceil(expected_raw_brl * 100.0))

    assert quote.quoted_price_cents == expected_cents
    # Notice expected_cents is ~1089 (R$10.89), so min_job_cents (R$15.00 = 1500) applies!
    assert quote.quoted_price_cents == 1500
    assert quote.max_budget_sec == pytest.approx(round(3630.0 * 1.35, 2))


def test_animation_quote_exceeding_minimum_price() -> None:
    settings = _pricing_settings(provider_hourly_usd=2.50, usd_to_brl_rate=6.00)
    # 200 remaining frames * 45s + 30s = 9030s = 2.508333h
    # gpu_cost_brl = 2.508333 * 15 = 37.625 -> * 1.20 * 1.50 = 67.725 -> 6773 cents
    quote = calculate_price_quote(
        total_frames=203,
        sample_pure_render_secs=[45.0, 45.0, 45.0],
        rendered_reusable_frames=3,
        is_still_image=False,
        settings=settings,
    )
    assert quote.quoted_price_cents == 6773
    assert quote.max_budget_sec == pytest.approx(round(9030.0 * 1.35, 2))


def test_still_image_extrapolates_25pct_preview_and_keeps_1_remaining_frame() -> None:
    settings = _pricing_settings(fixed_overhead_sec=25.0)
    # Still image preview at 25% scale took 5.0s pure Cycles -> 5.0 / (0.25^2) = 80.0s at 100%
    quote = calculate_price_quote(
        total_frames=1,
        sample_pure_render_secs=[5.0],
        rendered_reusable_frames=1,  # ignored for still image since 25% preview is not final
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
    assert quote.quoted_price_cents == 1500
