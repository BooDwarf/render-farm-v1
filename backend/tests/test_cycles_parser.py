import pytest

from worker.cycles_parser import (
    parse_blender_timestamp,
    parse_cycles_log_by_frame,
    parse_pure_cycles_render_time,
)


def test_parse_blender_timestamp_formats() -> None:
    assert parse_blender_timestamp("00:12.45") == pytest.approx(12.45)
    assert parse_blender_timestamp("02:05.50") == pytest.approx(125.50)
    assert parse_blender_timestamp("01:02:03.25") == pytest.approx(3723.25)


def test_parse_pure_cycles_discounts_bvh_sync_and_saving() -> None:
    stdout = "\n".join(
        [
            "Blender 5.3.0 (hash abcdef)",
            "Read blend: 'C:/tmp/input.blend'",
            "Fra:1 Mem:42M | Time:00:00.40 | Mem:10M | Scene, ViewLayer | Initializing",
            "Fra:1 Mem:60M | Time:00:02.10 | Mem:14M | Scene | Synchronizing object Mesh",
            "Fra:1 Mem:72M | Time:00:03.50 | Mem:18M | Scene, ViewLayer | Building BVH",
            "Fra:1 Mem:72M | Time:00:04.20 | Remaining:00:11.00 | Scene | Sample 1/64",
            "Fra:1 Mem:72M | Time:00:13.00 | Remaining:00:02.00 | Scene | Sample 56/64",
            "Fra:1 Mem:72M | Time:00:15.20 | Mem:18M | Scene, ViewLayer | Denoising",
            "Fra:1 Mem:72M | Time:00:15.50 | Mem:18M | Scene, ViewLayer | Finished",
            "Saved: 'C:/tmp/frame_000001.png'",
            "Time: 00:15.85 (Saving: 00:00.35)",
            "Blender quit",
        ]
    )
    result = parse_pure_cycles_render_time(stdout, frame_number=1)
    assert result is not None
    # Pure render = 15.50 (Finished) - 3.50 (Building BVH) = 12.00s
    assert result.startup_bvh_sec == pytest.approx(3.50)
    assert result.saving_sec == pytest.approx(0.35)
    assert result.total_frame_sec == pytest.approx(15.85)
    assert result.pure_render_sec == pytest.approx(12.00)


def test_parse_pure_cycles_summary_only_line() -> None:
    stdout = "Saved: 'frame_000001.png'\nTime: 00:12.45 (Saving: 00:00.25)\n"
    result = parse_pure_cycles_render_time(stdout)
    assert result is not None
    assert result.pure_render_sec == pytest.approx(12.20)
    assert result.saving_sec == pytest.approx(0.25)

    simple = parse_pure_cycles_render_time("Time: 00:08.50\n")
    assert simple is not None
    assert simple.pure_render_sec == pytest.approx(8.50)


def test_parse_cycles_log_by_frame_multi_frame() -> None:
    stdout = """
Fra:1 Mem:40M | Time:00:01.00 | Scene | Updating BVH
Fra:1 Mem:40M | Time:00:06.00 | Scene | Finished
Time: 00:06.20 (Saving: 00:00.20)
Fra:50 Mem:40M | Time:00:00.50 | Scene | Synchronizing object Hero
Fra:50 Mem:40M | Time:00:08.50 | Scene | Finished
Time: 00:08.70 (Saving: 00:00.20)
"""
    by_frame = parse_cycles_log_by_frame(stdout)
    assert set(by_frame.keys()) == {1, 50}
    assert by_frame[1].pure_render_sec == pytest.approx(5.0)
    assert by_frame[50].pure_render_sec == pytest.approx(8.0)


def test_parse_pure_cycles_returns_none_when_no_timing_lines() -> None:
    assert parse_pure_cycles_render_time("Blender quit\nNo timing here\n") is None


def test_uses_the_worker_measurement_when_blender_prints_no_progress_lines() -> None:
    stdout = "Blender 5.3.0\n<<<RENDER_SEC 3.2500>>>\n<<<FRAME_DONE 1>>>\n"

    parsed = parse_pure_cycles_render_time(stdout, frame_number=1)

    assert parsed is not None
    assert parsed.pure_render_sec == 3.25
