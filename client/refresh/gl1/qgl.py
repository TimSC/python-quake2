"""gl1's GL extensions (Yamagi's qgl.c and qgl.h): the extension functions
the driver has, which gl1 calls when they are set, and the constants of
the extensions and GL versions over 1.1 that it uses. PyOpenGL loads the
functions; ``RI_Init`` sets them.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable
from dataclasses import dataclass, fields
from typing import Any

# GL 1.4
GL_POINT_SIZE_MIN = 0x8126
GL_POINT_SIZE_MAX = 0x8127
GL_POINT_DISTANCE_ATTENUATION = 0x8129
GL_GENERATE_MIPMAP = 0x8191

# GL 1.3
GL_TEXTURE0 = 0x84C0
GL_TEXTURE1 = 0x84C1
GL_MULTISAMPLE = 0x809D
GL_COMBINE = 0x8570
GL_RGB_SCALE = 0x8573

GL_SHARED_TEXTURE_PALETTE_EXT = 0x81FB  # EXT_shared_texture_palette
GL_COLOR_INDEX8_EXT = 0x80E5  # EXT_paletted_texture
GL_TEXTURE_MAX_ANISOTROPY_EXT = 0x84FE  # EXT_texture_filter_anisotropic
GL_MAX_TEXTURE_MAX_ANISOTROPY_EXT = 0x84FF
GL_MULTISAMPLE_FILTER_HINT_NV = 0x8534  # NV_multisample_filter_hint

GLFunction = Callable[..., Any] | None


@dataclass(slots=True)
class Extensions:
    """The extension functions, None where the driver hasn't them."""

    point_parameterf: GLFunction = None
    point_parameterfv: GLFunction = None
    color_table: GLFunction = None  # glColorTableEXT
    active_texture: GLFunction = None
    client_active_texture: GLFunction = None
    discard_framebuffer: GLFunction = None  # GLES only

    def reset(self) -> None:
        for f in fields(self):
            setattr(self, f.name, None)


extensions = Extensions()
