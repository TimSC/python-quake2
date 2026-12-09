"""Sky cubes: the sky box's faces, and the layout of the cube the traced
sky is drawn from.

The tracer's cube has a face for each ray direction, +X, -X, +Y, -Y, +Z and
-Z, each laid out as Quake II's sky polygons are (``warp.ST_TO_VEC``).
Q2RTX doesn't draw the sky box as Quake II does: it loads the faces "ft",
"bk", "up", "dn", "rt" and "lf" as a Vulkan cube map's +X to -Z and looks it
up with the world's y and z swapped, which turns the box a quarter turn
from Quake II's. ``load_sky`` lays the faces out as Q2RTX shows them.
"""

from collections.abc import Callable

import numpy as np
from PIL import Image

from q2data.pcx import load_pcx
from q2data.pictures import load_picture
from quake2.client.renderer.warp import SKY_SUFFIXES, SKY_TEXTURE_ORDER, ST_TO_VEC

SKY_EDGE = 256
SKY_TEXTURE_BYTES = 6 * SKY_EDGE * SKY_EDGE * 4
SKY_FORMATS = (("png", load_picture), ("jpg", load_picture), ("tga", load_picture),
               ("pcx", load_pcx))
# The faces of Q2RTX's sky cube, +X to -Z (R_SetSky_RTX)
Q2RTX_SKY_SUFFIXES = ("ft", "bk", "up", "dn", "rt", "lf")


def _load_face(read: Callable[[str], bytes], path: str) -> np.ndarray | None:
    for extension, decode in SKY_FORMATS:
        try:
            pixels = decode(read(f"{path}.{extension}")).to_rgba()
        except (FileNotFoundError, ValueError):
            continue
        if max(pixels.shape[:2]) > SKY_EDGE:
            picture = Image.fromarray(pixels)
            picture.thumbnail((SKY_EDGE, SKY_EDGE), Image.Resampling.LANCZOS)
            pixels = np.asarray(picture)
        return np.ascontiguousarray(pixels, dtype=np.uint8)
    return None


def load_sky(read: Callable[[str], bytes], name: str) -> tuple[np.ndarray, ...] | None:
    """The sky box's faces in the tracer's layout, turned as Q2RTX shows
    them, or None when a face is missing. Each face comes from the first
    format found: as Q2RTX's ``r_texture_formats`` ("pjt"), a PNG or JPG
    replaces the TGA, and the indexed PCX comes last."""
    cube = [_load_face(read, f"env/{name}{suffix}") for suffix in Q2RTX_SKY_SUFFIXES]
    faces = [face for face in cube if face is not None]
    if len(faces) < 6:
        return None
    edge = faces[0].shape[0]
    if any(face.shape[:2] != (edge, edge) for face in faces):
        # not a cube: drawn as Quake II lays the box out
        order = [Q2RTX_SKY_SUFFIXES.index(SKY_SUFFIXES[index]) for index in SKY_TEXTURE_ORDER]
        return tuple(faces[index] for index in order)
    texels = np.stack(faces)
    rays = sky_rays(edge)
    face, row, column = cube_lookup(edge, rays[..., [0, 2, 1]])
    return tuple(np.ascontiguousarray(texels[face[index], row[index], column[index]])
                 for index in range(6))


def sky_rays(edge: int) -> np.ndarray:
    """The unit direction through each texel of a sky cube edge texels a
    side, in the sky's face order: (6, edge, edge, 3)."""
    coords = (np.arange(edge, dtype=np.float64) + 0.5) * (2 / edge) - 1
    s, t = np.meshgrid(coords, -coords)
    components = (s, t, np.ones_like(s))
    faces = np.array([
        np.stack([np.sign(axis) * components[abs(axis) - 1] for axis in axes], axis=-1)
        for axes in ST_TO_VEC
    ])
    return np.asarray(faces / np.linalg.norm(faces, axis=-1, keepdims=True))


def cube_lookup(
    edge: int, directions: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The nearest texel of a Vulkan cube map edge texels a side (faces +X,
    -X, +Y, -Y, +Z, -Z) to each direction: its face, row and column."""
    x, y, z = directions[..., 0], directions[..., 1], directions[..., 2]
    ax, ay, az = np.abs(x), np.abs(y), np.abs(z)
    face = np.where((ax >= ay) & (ax >= az), np.where(x > 0, 0, 1),
                    np.where(ay >= az, np.where(y > 0, 2, 3), np.where(z > 0, 4, 5)))
    major = np.choose(face, [ax, ax, ay, ay, az, az])
    sc = np.choose(face, [-z, z, x, x, x, -x])
    tc = np.choose(face, [-y, -y, z, -z, -y, -y])
    u = np.clip(((sc / major + 1) * 0.5 * edge).astype(np.intp), 0, edge - 1)
    v = np.clip(((tc / major + 1) * 0.5 * edge).astype(np.intp), 0, edge - 1)
    return face, v, u


