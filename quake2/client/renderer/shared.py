"""What the renderers share but the client doesn't (Yamagi's ref_shared.h):
the image and model types, and the brush model's structures in memory
(``Model``, ``Surface``, ``Node``, ``Leaf``, ``TexInfo``, ``Vertex``, ``Edge``).

The renderers' polygons differ (gl1 keeps rows of floats, gl3 its vertex
buffer's records), so each renderer's ``Poly`` is in its own header.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import dataclasses
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import numpy as np

from q2data import bsp as q2bsp
from q2data import md2 as q2md2


class ImageType(Enum):
    """What an image is for. Skins, and pics and sprites with alpha, are
    flood filled at their outline; skins and walls are mipmapped, pics not."""

    SKIN = 0
    SPRITE = 1
    WALL = 2
    PIC = 3
    SKY = 4


class ModelType(Enum):
    BAD = 0
    BRUSH = 1
    SPRITE = 2
    ALIAS = 3


MAX_LBM_HEIGHT = 480

# which side of a plane
SIDE_FRONT = 0
SIDE_BACK = 1
SIDE_ON = 2

# Surface.flags (not the texinfo's SURF_ flags)
SURF_PLANEBACK = 0x02
SURF_DRAWSKY = 0x04  # a sky brush's face
SURF_DRAWTURB = 0x10
SURF_DRAWBACKGROUND = 0x40
SURF_UNDERWATER = 0x80

CONTENTS_NODE = -1  # a node's contents, telling it from a leaf

DLIGHT_CUTOFF = 64


def _vec3() -> np.ndarray:
    return np.zeros(3, dtype=np.float32)


@dataclass(slots=True)
class Vertex:
    position: np.ndarray = field(default_factory=_vec3)


@dataclass(slots=True)
class Edge:
    v: list[int] = field(default_factory=lambda: [0, 0])  # the vertices' numbers


@dataclass(slots=True)
class TexInfo:
    vecs: np.ndarray = field(default_factory=lambda: np.zeros((2, 4), dtype=np.float32))
    flags: int = 0
    num_frames: int = 0  # of its animation
    next: "TexInfo | None" = None  # the animation's next frame
    image: Any = None


@dataclass(slots=True)
class Node:
    """A node of the BSP tree. The walks take nodes and leafs alike: both
    have contents, vis_frame, minmaxs and parent."""

    contents: int = CONTENTS_NODE
    vis_frame: int = 0  # traversed if it is the current frame's
    minmaxs: list[float] = field(default_factory=lambda: [0.0] * 6)  # for culling
    parent: "Node | None" = None
    plane: Any = None
    children: list[Any] = field(default_factory=lambda: [None, None])
    first_surface: int = 0
    num_surfaces: int = 0


@dataclass(slots=True)
class Leaf:
    contents: int = 0
    vis_frame: int = 0
    minmaxs: list[float] = field(default_factory=lambda: [0.0] * 6)
    parent: Node | None = None
    cluster: int = 0
    area: int = 0
    mark_surfaces: list[Any] = field(default_factory=list)  # a slice of the model's
    num_mark_surfaces: int = 0
    key: int = 0  # the BSP sequence number of the leaf's contents


@dataclass(slots=True)
class Surface:
    """A face of a brush model."""

    vis_frame: int = 0  # drawn when its node is crossed in this frame
    plane: Any = None
    flags: int = 0
    first_edge: int = 0  # in the model's surfedges: negative numbers are
    num_edges: int = 0  # backwards edges
    texture_mins: list[int] = field(default_factory=lambda: [0, 0])
    extents: list[int] = field(default_factory=lambda: [0, 0])
    light_s: int = 0  # in the lightmap
    light_t: int = 0
    dlight_s: int = 0  # in the dynamic lightmap
    dlight_t: int = 0
    polys: list[Any] = field(default_factory=list)  # several if warped
    lightmap_chain_frame: int = 0  # gl1: not added twice to the lightmap chain
    texinfo: TexInfo | None = None
    dlight_frame: int = 0
    dlight_bits: int = 0
    dirty_lightmap: bool = False  # gl1: dynamic lights from the last frame
    lightmap_texture: int = 0
    styles: list[int] = field(default_factory=lambda: [0] * q2bsp.MAX_LIGHTMAPS)
    cached_light: list[float] = field(  # gl1: the values in its lightmap
        default_factory=lambda: [0.0] * q2bsp.MAX_LIGHTMAPS)
    samples: Any = None  # its light data


@dataclass(slots=True)
class Model:
    """A loaded model: a brush model (the world and its inline models), an
    alias model or a sprite."""

    name: str | None = None
    registration_sequence: int = 0
    type: ModelType = ModelType.BAD
    num_frames: int = 0
    flags: int = 0
    mins: np.ndarray = field(default_factory=_vec3)  # what the model fills
    maxs: np.ndarray = field(default_factory=_vec3)
    radius: float = 0.0
    clipbox: bool = False  # solid volume for clipping
    clipmins: np.ndarray = field(default_factory=_vec3)
    clipmaxs: np.ndarray = field(default_factory=_vec3)

    # brush models
    first_model_surface: int = 0
    num_model_surfaces: int = 0
    lightmap: int = 0  # only for submodels
    num_submodels: int = 0
    submodels: list["Model"] = field(default_factory=list)
    num_planes: int = 0
    planes: list[Any] = field(default_factory=list)
    num_leafs: int = 0  # the visible leafs, not counting 0
    leafs: list[Leaf] = field(default_factory=list)
    num_vertexes: int = 0
    vertexes: list[Vertex] | None = None
    num_edges: int = 0
    edges: list[Edge] | None = None
    num_nodes: int = 0
    first_node: int = 0
    nodes: list[Node] = field(default_factory=list)
    num_texinfo: int = 0
    texinfo: list[TexInfo] = field(default_factory=list)
    num_surfaces: int = 0
    surfaces: list[Surface] = field(default_factory=list)
    num_surfedges: int = 0
    surfedges: list[int] | None = None
    num_mark_surfaces: int = 0
    mark_surfaces: list[Surface] = field(default_factory=list)
    vis: Any = None
    light_data: bytes | None = None

    # alias models and sprites
    skins: list[Any] = field(default_factory=lambda: [None] * q2md2.MAX_SKINS)
    extra_data_size: int = 0
    extra_data: Any = None  # the model's frames (an AliasModel or a Sprite)
    origin: np.ndarray = field(default_factory=_vec3)  # submodels: for sounds or lights

    def reset(self) -> None:
        """Frees the slot: back to an empty model."""
        empty = Model()
        for f in dataclasses.fields(self):
            setattr(self, f.name, getattr(empty, f.name))


# The textures the renderers make themselves. The C fills them as
# data[y][x] = table[x][y], so they are the tables transposed.

# the corner of the texture for a missing one (red and black)
_NO_TEXTURE = np.array([[0, 0, 0, 0],
                        [0, 0, 1, 1],
                        [0, 1, 1, 1],
                        [0, 1, 1, 1]], dtype=np.uint8)


def no_texture_pixels() -> bytes:
    """The 8x8 RGBA texture drawn for missing ones."""
    data = np.zeros((8, 8, 4), dtype=np.uint8)
    data[..., 0] = np.tile(_NO_TEXTURE, (2, 2)).T * 255
    data[..., 3] = 255
    return data.tobytes()


def particle_pixels(table: np.ndarray, scale: int) -> bytes:
    """A white RGBA particle texture whose alpha is table (its levels times scale)."""
    size = len(table)
    data = np.full((size, size, 4), 255, dtype=np.uint8)
    data[..., 3] = np.asarray(table, dtype=np.uint8).T * scale
    return data.tobytes()


def char_tex_coords(chars: Any, num: int) -> tuple[float, float, float, float] | None:
    """The texture coordinates (left, top, right, bottom) of character num
    (8 bits, the 16x16 grid of conchars), None for a space (which isn't drawn)."""
    num &= 255
    if num & 127 == 32:
        return None
    row, col = num >> 4, num & 15
    frow, fcol, size = row * 0.0625, col * 0.0625, 0.0625
    width, height = chars.sh - chars.sl, chars.th - chars.tl
    return (chars.sl + fcol * width, chars.tl + frow * height,
            chars.sl + (fcol + size) * width, chars.tl + (frow + size) * height)


def particle_rgb(particles: Any, table: Any) -> np.ndarray:
    """The particles' colours, (n, 3): their palette entries from table (a
    renderer's palette, as it stores it), and a light marker's own bytes
    (scene.OWN_COLOR, as Q2RTX's renderers read color -1)."""
    indices = np.array([p.color for p in particles], dtype=np.intp)
    colors = np.asarray(table)[indices & 0xFF, :3]
    own = np.flatnonzero(indices < 0)
    for i in own.tolist():
        colors[i] = particles[i].rgb
    return colors
