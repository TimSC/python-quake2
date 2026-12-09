"""Q2RTX's security cameras (cameras.c): the views CAMERA monitors show.

A map's ``maps/cameras/<map>.txt`` lists up to eight cameras, one a line as
``(x, y, z) (dx, dy, dz)``: where the camera is and which way it looks. Each
monitor face shows one of them, picked at random when the map loads
(bsp_mesh.c), through a frustum of 90 degrees across at 1.75:1
(``prepare_camera`` in main.c).
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

MAX_CAMERAS = 8

# Q2RTX's camera frustum: tan(fov_x / 2) of 1 and its aspect.
TAN_HALF_FOV_X = 1.0
ASPECT = 1.75

_NUMBER = r"\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*"
# sscanf's "(%f, %f, %f) (%f, %f, %f)": the literals must match from the
# line's start, and a space in the format matches any run of white space.
_LINE = re.compile(rf"\({_NUMBER},{_NUMBER},{_NUMBER}\)\s*\({_NUMBER},{_NUMBER},{_NUMBER}\)")


@dataclass(frozen=True, slots=True)
class SecurityCamera:
    position: tuple[float, float, float]
    direction: tuple[float, float, float]

    def frustum(self) -> np.ndarray:
        """Four rows, as Q2RTX's security_camera_data: the position, the
        direction through the view's top-left corner, and the steps across
        and down the whole view (a monitor's u and v scale them)."""
        forward = np.asarray(self.direction, dtype=np.float64)
        forward /= max(float(np.linalg.norm(forward)), 1e-12)
        up = np.array([0.0, 0.0, 1.0]) if abs(forward[2]) < 0.99 else np.array([0.0, 1.0, 0.0])
        right = np.cross(forward, up)
        up = np.cross(right, forward)
        up /= np.linalg.norm(up)
        right /= np.linalg.norm(right)
        tan_half_fov_y = TAN_HALF_FOV_X / ASPECT
        rows = np.zeros((4, 4), dtype=np.float32)
        rows[0, :3] = self.position
        rows[1, :3] = forward - TAN_HALF_FOV_X * right + tan_half_fov_y * up
        rows[2, :3] = 2.0 * TAN_HALF_FOV_X * right
        rows[3, :3] = -2.0 * tan_half_fov_y * up
        return rows


def parse_cameras(text: str) -> tuple[SecurityCamera, ...]:
    """The cameras a file lists, as Q2RTX reads them: a ``#`` comments out
    the rest of its line, lines that aren't a camera are skipped, and only
    the first MAX_CAMERAS count."""
    cameras = []
    for line in text.splitlines():
        match = _LINE.match(line.split("#", 1)[0])
        if match is None:
            continue
        if len(cameras) == MAX_CAMERAS:
            break
        values = tuple(float(value) for value in match.groups())
        cameras.append(SecurityCamera(values[:3], values[3:]))
    return tuple(cameras)


def load_cameras(read: Callable[[str], bytes], map_name: str) -> tuple[SecurityCamera, ...]:
    """A map's cameras; none when it has no ``maps/cameras/<map>.txt``."""
    try:
        data = read(f"maps/cameras/{map_name}.txt")
    except FileNotFoundError:
        return ()
    return parse_cameras(data.decode("latin-1"))


def face_cameras(faces: np.ndarray, count: int, seed: int = 0) -> np.ndarray:
    """Each triangle's camera, by its face: every face shows one camera,
    picked at random as Q2RTX does (with a fixed seed here, so the same
    monitor shows the same view each time the map loads)."""
    unique, inverse = np.unique(faces, return_inverse=True)
    picks = np.random.default_rng(seed).integers(0, max(count, 1), size=len(unique))
    return picks[inverse]
