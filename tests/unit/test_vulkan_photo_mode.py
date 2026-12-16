"""Q2RTX's photo mode (main.c's evaluate_reference_mode), without a GPU."""

import math

import pytest

from quake2.client.renderer.vulkan.photo_mode import (
    PhotoMode,
    depth_of_field_enabled,
    frames_to_accumulate,
)


def test_outside_the_photo_mode_nothing_changes_and_the_count_restarts() -> None:
    photo = PhotoMode()
    for _ in range(3):
        photo.evaluate(True, 500, 2)
    assert photo.evaluate(False, 500, 2) is None
    assert photo.accumulated == 0


def test_the_average_weighs_each_frame_after_five_to_settle() -> None:
    photo = PhotoMode()
    blends = [photo.evaluate(True, 500, 2).blend for _ in range(8)]  # type: ignore[union-attr]
    # temporal_blend_factor = 1 / min(max(1, n - 5), frames)
    assert blends == pytest.approx([1, 1, 1, 1, 1, 1, 1 / 2, 1 / 3])
    for _ in range(600):
        mode = photo.evaluate(True, 500, 2)
    assert mode is not None and mode.blend == pytest.approx(1 / 500)


def test_the_reference_mode_traces_more_and_sharper() -> None:
    mode = PhotoMode().evaluate(True, 500, 2)
    assert mode is not None
    assert mode.num_bounce_rays == 2
    assert mode.reflect_refract == 4  # at least 4
    assert PhotoMode().evaluate(True, 500, 12).reflect_refract == 10  # type: ignore[union-attr]
    assert mode.texture_lod_bias == pytest.approx(-math.log2(math.sqrt(500)))
    # the stabilization hacks are off
    assert (mode.specular_anti_flicker, mode.sun_bounce_range, mode.ndf_trim) == (0, 10000, 1)


def test_at_least_128_frames_are_averaged() -> None:
    assert frames_to_accumulate(10) == 128
    assert frames_to_accumulate(500) == 500


def test_a_changed_view_starts_the_average_again() -> None:
    photo = PhotoMode()
    for _ in range(20):
        photo.evaluate(True, 500, 2, key="a")
    assert photo.evaluate(True, 500, 2, key="b").blend == 1  # type: ignore[union-attr]
    assert photo.accumulated == 1


def test_the_progress_line_rises_by_the_square_root_then_fades() -> None:
    photo = PhotoMode()
    photo.accumulated = 5 + 125  # a quarter of 500
    assert photo.progress(500) == ("Photo mode: accumulating samples... 50%", 1.0)
    photo.accumulated = 5 + 500 + 25
    text, alpha = photo.progress(500)
    assert text.endswith("100%") and alpha == pytest.approx(0.5)
    photo.accumulated = 5 + 500 + 50
    assert photo.progress(500)[1] == 0.0


@pytest.mark.parametrize(("dof", "accumulating", "denoised", "projection", "enabled"), [
    (0, True, False, 0, False),
    (1, True, False, 0, True),
    (1, False, False, 0, False),
    (2, False, False, 0, True),
    (2, False, True, 0, False),
    (3, False, True, 0, True),
    (3, False, True, 1, False),  # not with another projection
])
def test_pt_dof_chooses_when_the_depth_of_field_shows(dof: int, accumulating: bool,
                                                      denoised: bool, projection: int,
                                                      enabled: bool) -> None:
    assert depth_of_field_enabled(dof, accumulating, denoised, projection) == enabled


def test_the_depth_of_field_row_rounds_the_apertures_sides() -> None:
    import numpy as np

    from quake2.client.renderer.vulkan.world import DOF_ROW, FRAME_ROWS, DepthOfField

    frame = np.zeros((FRAME_ROWS, 4), dtype="<f4")
    DepthOfField(2.0, 150.0, 4.6, 0.25).write(frame)
    np.testing.assert_array_equal(frame[DOF_ROW], [2.0, 150.0, 5.0, 0.25])
