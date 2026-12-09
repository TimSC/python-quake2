"""Q2RTX's security cameras: the camera files, frustums and monitors."""

import numpy as np
import pytest

from quake2.client.renderer.vulkan.alias import SPECULAR_ROW as RECORD_SPECULAR_ROW
from quake2.client.renderer.vulkan.cameras import (
    MAX_CAMERAS,
    SecurityCamera,
    face_cameras,
    load_cameras,
    parse_cameras,
)
from quake2.client.renderer.vulkan.materials import Mirror
from quake2.client.renderer.vulkan.world import (
    CAMERA_ROW,
    FRAME_ROWS,
    assign_cameras,
    write_cameras,
)


def test_camera_files_read_as_q2rtx_reads_them() -> None:
    text = (
        "# a comment line\n"
        "(-347.3, -278.2, -90.1) (-0.489, -0.685, -0.540)\n"
        "(1,2,3)(4,5,6)  # tight, with a comment after\n"
        " (7, 8, 9) (1, 0, 0)\n"  # sscanf's literal '(' doesn't skip the space
        "#(1, 1, 1) (0, 0, 1)\n"
        "nonsense\n"
    )
    assert parse_cameras(text) == (
        SecurityCamera((-347.3, -278.2, -90.1), (-0.489, -0.685, -0.540)),
        SecurityCamera((1.0, 2.0, 3.0), (4.0, 5.0, 6.0)),
    )


def test_only_the_first_eight_cameras_count() -> None:
    text = "".join(f"({i}, 0, 0) (1, 0, 0)\n" for i in range(MAX_CAMERAS + 2))
    cameras = parse_cameras(text)
    assert len(cameras) == MAX_CAMERAS and cameras[-1].position == (MAX_CAMERAS - 1, 0, 0)


def test_a_map_without_a_camera_file_has_no_cameras() -> None:
    def read(name: str) -> bytes:
        if name == "maps/cameras/base3.txt":
            return b"(1, 2, 3) (0, 1, 0)\n"
        raise FileNotFoundError(name)

    assert load_cameras(read, "base3") == (SecurityCamera((1, 2, 3), (0, 1, 0)),)
    assert load_cameras(read, "base1") == ()


def test_the_frustum_is_prepare_camera_s() -> None:
    rows = SecurityCamera((10.0, 20.0, 30.0), (2.0, 0.0, 0.0)).frustum()
    np.testing.assert_allclose(rows[0, :3], [10, 20, 30])
    # looking along x, with right -y and up z: 90 degrees across, 1.75:1
    np.testing.assert_allclose(rows[1, :3], [1, 1, 1 / 1.75], atol=1e-6)
    np.testing.assert_allclose(rows[2, :3], [0, -2, 0], atol=1e-6)
    np.testing.assert_allclose(rows[3, :3], [0, 0, -2 / 1.75], atol=1e-6)
    # the view's centre is straight ahead
    centre = rows[1, :3] + 0.5 * rows[2, :3] + 0.5 * rows[3, :3]
    np.testing.assert_allclose(centre, [1, 0, 0], atol=1e-6)
    # looking straight down, up is y instead of z
    rows = SecurityCamera((0, 0, 0), (0, 0, -1)).frustum()
    assert np.all(np.isfinite(rows))
    np.testing.assert_allclose(rows[1, :3] + 0.5 * (rows[2, :3] + rows[3, :3]), [0, 0, -1],
                               atol=1e-6)


def test_each_face_shows_one_camera() -> None:
    faces = np.array([5, 5, 9, 9, 9, 2, 5])
    picks = face_cameras(faces, 3)
    assert picks[0] == picks[1] == picks[6] and picks[2] == picks[3] == picks[4]
    assert np.all((0 <= picks) & (picks < 3))
    # the same each time the map loads
    np.testing.assert_array_equal(picks, face_cameras(faces, 3))


@pytest.mark.parametrize("count", [0, 2])
def test_monitors_take_their_cameras_in_the_mirror_slot(count: int) -> None:
    surfaces = np.zeros((4, 8, 4), dtype="<f4")
    surfaces[:, RECORD_SPECULAR_ROW, 3] = [Mirror.CAMERA, Mirror.SCREEN, Mirror.CAMERA,
                                           Mirror.NONE]
    assign_cameras(surfaces, np.array([3, 3, 7, 7]), count)
    slots = surfaces[:, RECORD_SPECULAR_ROW, 3]
    assert slots[1] == Mirror.SCREEN and slots[3] == Mirror.NONE
    if count == 0:
        # without cameras a monitor is a screen, as the shader reads CAMERA
        assert slots[0] == slots[2] == Mirror.CAMERA
    else:
        assert Mirror.CAMERA + 1 <= slots[0] < Mirror.CAMERA + 1 + count
        assert Mirror.CAMERA + 1 <= slots[2] < Mirror.CAMERA + 1 + count


def test_the_frame_holds_the_shown_cameras() -> None:
    frame = np.zeros((FRAME_ROWS, 4), dtype="<f4")
    cameras = (SecurityCamera((1, 2, 3), (1, 0, 0)), SecurityCamera((4, 5, 6), (0, 1, 0)))
    write_cameras(frame, cameras)
    assert frame[CAMERA_ROW, 0] == 2
    np.testing.assert_allclose(frame[CAMERA_ROW + 5:CAMERA_ROW + 9], cameras[1].frustum())
    write_cameras(frame, ())
    assert frame[CAMERA_ROW, 0] == 0
