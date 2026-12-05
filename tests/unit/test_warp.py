"""The warps and sky both renderers share: cutting warped polygons on the
64 unit grid, and the sky box's visible parts."""

import numpy as np

from quake2.client.renderer import warp

VECS = np.array([[1, 0, 0, 0], [0, 1, 0, 0]], dtype=np.float32)  # s = x, t = y


def square(size):
    return np.array([[0, 0, 0], [size, 0, 0], [size, size, 0], [0, size, 0]], dtype=np.float32)


def test_small_polygons_are_not_cut():
    (positions, st), = warp.subdivide_polygon(square(32), VECS, "")
    assert positions[0].tolist() == [16, 16, 0]  # the centre first
    assert positions[1:5].tolist() == square(32).tolist()
    assert positions[5].tolist() == positions[1].tolist()  # the first again, closing the fan
    assert st[:, 0].tolist() == positions[:, 0].tolist()


def test_cut_on_the_grid():
    pieces = warp.subdivide_polygon(square(128), VECS, "")
    centres = sorted(tuple(positions[0][:2]) for positions, _ in pieces)
    assert centres == [(32, 32), (32, 96), (96, 32), (96, 96)]
    for positions, _ in pieces:
        assert positions[:, :2].min() in (0, 64) and positions[:, :2].max() in (64, 128)


def test_sky_box_faces():
    sky = warp.SkyBox()
    sky.clear()
    assert sky.nothing_visible()
    # a square straight ahead (+x), seen from the origin
    ahead = np.array([[100, -10, -10], [100, 10, -10], [100, 10, 10], [100, -10, 10]],
                     dtype=np.float32)
    sky.add_polygon(ahead)
    assert [i for i in range(6) if sky.face_visible(i)] == [0]
    assert np.allclose(sky.mins[:, 0], -0.1) and np.allclose(sky.maxs[:, 0], 0.1)
    sky.show_all()
    assert all(sky.face_visible(i) for i in range(6))
