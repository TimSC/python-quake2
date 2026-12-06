"""What the gl1 renderer's modules share (from Yamagi's gl1 header/local.h):
the stereo modes, the GL context's configuration and the renderer's GL
state. Here, not in main.py, as the modules that add the renderer's methods
use them, and main.py's renderer class is made of those modules.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any

import numpy as np

REF_VERSION = "Yamagi Quake II OpenGL Refresher"
BEAM_SEGMENTS = 6
NPOT_EXTENSION = "GL_ARB_texture_non_power_of_two"


class StereoMode(IntEnum):
    """gl1_stereo's values."""

    NONE = 0
    OPENGL = 1
    ANAGLYPH = 2
    ROW_INTERLEAVED = 3
    COLUMN_INTERLEAVED = 4
    PIXEL_INTERLEAVED = 5
    SPLIT_HORIZONTAL = 6
    SPLIT_VERTICAL = 7


INTERLEAVED = (StereoMode.ROW_INTERLEAVED, StereoMode.COLUMN_INTERLEAVED,
               StereoMode.PIXEL_INTERLEAVED)


class SpecialBuffer(IntEnum):
    """What a stereo mode needs of the context: changing between modes that
    need different ones restarts the video."""

    NONE = 0
    STEREO = 1
    STENCIL = 2


def special_buffer(stereo_mode: float) -> SpecialBuffer:
    if stereo_mode == StereoMode.OPENGL:
        return SpecialBuffer.STEREO
    if stereo_mode in INTERLEAVED:
        return SpecialBuffer.STENCIL
    return SpecialBuffer.NONE


@dataclass(slots=True)
class VideoSize:
    """The window's drawable size (the C's vid)."""

    width: int = 0
    height: int = 0


@dataclass(slots=True)
class Config:
    """What the GL context offers (and what is used of it)."""

    renderer_string: str = ""
    vendor_string: str = ""
    version_string: str = ""
    extensions_string: str = ""
    num_extensions: int = 0
    major_version: int = 0
    minor_version: int = 0
    anisotropic: bool = False
    npot_textures: bool = False
    paletted_texture: bool = False
    point_parameters: bool = False
    multitexture: bool = False
    # gl1_tilerendering, for tile-based GPUs (embedded, mobile): copies of
    # the lightmaps, and a whole clear each frame
    tile_rendering: bool = False
    max_anisotropy: float = 0.0


@dataclass(slots=True)
class State:
    """The renderer's GL state."""

    inverse_intensity: float = 0.0
    sw_gamma: float = 1.0  # always 1 with the window's hardware gamma
    minlight_set: bool = False  # gl1_minlight > 0
    prev_mode: int = 0  # the last mode that worked
    table_16_to_8: Any = None  # pics/16to8.dat, for paletted textures
    lightmap_textures: int = 0  # the first lightmap's texture
    current_textures: list[int] = field(default_factory=lambda: [0, 0])  # on each unit
    current_tmu: int = 0
    current_target: int = 0
    camera_separation: float = 0.0
    stereo_mode: int = StereoMode.NONE
    stencil: bool = False  # whether there's a stencil buffer


def vector() -> np.ndarray:
    return np.zeros(3, dtype=np.float32)
