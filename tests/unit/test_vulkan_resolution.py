"""vkpt's render scale: viewsize and Q2RTX's dynamic resolution (main.c's
get_render_extent and drs_process)."""

import pytest

from quake2.client.renderer.vulkan.resolution import (
    SCALING_FRAMES,
    DynamicResolution,
    ResolutionSettings,
    render_size,
)

DYNAMIC = ResolutionSettings(enable=True, target=60.0, min_scale=50, max_scale=100)
TARGET_MS = 1000.0 / 60.0


def settle(drs: DynamicResolution, settings: ResolutionSettings, milliseconds: float) -> None:
    """One round of frames at a time, after a world frame."""
    drs.last_frame_world = True
    for _ in range(SCALING_FRAMES):
        drs.process(settings, False, milliseconds)


def test_without_dynamic_resolution_viewsize_is_the_scale() -> None:
    drs = DynamicResolution()
    settings = ResolutionSettings(viewsize=75)
    drs.process(settings, False, 5.0)
    assert drs.scale(settings) == 75
    # the photo mode renders at the window's size at least
    drs.process(settings, True, 5.0)
    assert drs.scale(settings) == 100
    drs.process(ResolutionSettings(viewsize=150), True, 5.0)
    assert drs.effective == 150


def test_dynamic_resolution_starts_from_the_last_runs_scale() -> None:
    drs = DynamicResolution()
    # no world drawn yet: the last run's scale, within the limits
    drs.process(ResolutionSettings(enable=True, last_scale=120), False, None)
    assert drs.effective == 100
    drs.process(ResolutionSettings(enable=True, last_scale=70), False, None)
    assert drs.effective == 70
    # the photo mode: DRS's largest
    drs.process(DYNAMIC, True, None)
    assert drs.effective == 100


@pytest.mark.parametrize(("milliseconds", "scale"), [
    # well under the target: up by gain * (1 - t / target) - 0.5, truncated,
    # 1 to 10
    (TARGET_MS * 0.5, 59),
    (TARGET_MS * 0.9, 51),
    (TARGET_MS * 0.1, 60),
    # between the thresholds: it stays
    (TARGET_MS * 0.95, 50),
])
def test_a_fast_frame_raises_the_scale(milliseconds: float, scale: int) -> None:
    drs = DynamicResolution(current=50)
    settle(drs, DYNAMIC, milliseconds)
    assert drs.effective == scale


def test_a_slow_frame_lowers_the_scale_ten_percent() -> None:
    # Q2RTX's swapped Q_clipf bounds: -10 each round, in its SSE build
    drs = DynamicResolution(current=90)
    settle(drs, DYNAMIC, TARGET_MS * 1.2)
    assert drs.effective == 80
    settle(drs, DYNAMIC, TARGET_MS * 1.2)
    settle(drs, DYNAMIC, TARGET_MS * 1.2)
    settle(drs, DYNAMIC, TARGET_MS * 1.2)
    assert drs.effective == 50  # the minimum


def test_the_fastest_and_slowest_frames_dont_count() -> None:
    drs = DynamicResolution(current=50, last_frame_world=True)
    for milliseconds in (0.1, TARGET_MS * 0.95, TARGET_MS * 0.95, TARGET_MS * 0.95, 500.0):
        drs.process(DYNAMIC, False, milliseconds)
    assert drs.effective == 50
    # nor do unknown or impossible times
    for milliseconds in (None, 0.0, 2000.0):
        drs.process(DYNAMIC, False, milliseconds)
    assert drs.times == []


def test_render_size_keeps_the_width_even() -> None:
    assert render_size(1366, 768, 50) == (684, 384)
    assert render_size(640, 480, 200) == (1280, 960)
    assert render_size(641, 481, 100) == (642, 481)
