"""What the gl3 renderer's modules share (Yamagi's gl3 header/local.h): its
configuration, its GL state, the uniform buffers' layouts, the 3D draw
commands, its images and its lightmaps' state.

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2016-2017 Daniel Gibson;
GPL version 2 or later.
"""

from dataclasses import dataclass, field, fields
from enum import IntEnum
from typing import Any

import numpy as np
from OpenGL import GL

from q2data import bsp as q2bsp
from quake2.client.renderer.block_alloc import BlockAllocator
from quake2.client.renderer.gl3 import hmm
from quake2.client.renderer.shared import ImageType

# always RGBA: GLES3 on the Raspberry Pi 4 needs it, and modern GPUs prefer
# four bytes a pixel to three
TEX_SOLID_FORMAT = GL.GL_RGBA
TEX_ALPHA_FORMAT = GL.GL_RGBA

MAX_TEXTURES = 1024

REF_VERSION = "Yamagi Quake II OpenGL3 Refresher"
BEAM_SEGMENTS = 6

# the lightmaps' blocks
BLOCK_WIDTH = 1024
BLOCK_HEIGHT = 512
LIGHTMAP_BYTES = 4
MAX_LIGHTMAPS = 4
MAX_LIGHTMAPS_PER_SURFACE = q2bsp.MAX_LIGHTMAPS  # the light styles a surface has

IDENTITY = hmm.matrix(1.0)


class Attribute(IntEnum):
    """The vertex shaders' attribute locations (the same in every program)."""

    POSITION = 0
    TEX_COORD = 1  # the texture's
    LIGHTMAP_COORD = 2
    COLOR = 3  # per vertex
    NORMAL = 4
    LIGHT_FLAGS = 5  # a uint: bit i set when dynamic light i lights the surface


# The uniform buffers, std140, as flat float32 arrays: each value's index.
# uniCommon: gamma, intensity, intensity2D, padding, colour (8 floats)
UNI_COMMON_GAMMA = 0
UNI_COMMON_INTENSITY = 1
UNI_COMMON_INTENSITY_2D = 2
UNI_COMMON_COLOR = 4  # a vec4
UNI_COMMON_SIZE = 8
# uni2D: the transformation (16 floats)
UNI_2D_TRANSFORM = 0
UNI_2D_SIZE = 16
# uni3D: the projection and view, the model's matrix, then the scalars
# (40 floats with the padding)
UNI_3D_PROJECTION_VIEW = 0  # a mat4
UNI_3D_MODEL = 16  # a mat4
UNI_3D_SCROLL = 32
UNI_3D_TIME = 33
UNI_3D_ALPHA = 34
UNI_3D_OVERBRIGHT_BITS = 35
UNI_3D_PARTICLE_FADE_FACTOR = 36
UNI_3D_LIGHT_SCALE_FOR_TURB = 37
UNI_3D_SIZE = 40
# uniLights: 32 dynamic lights of 8 floats (origin, padding, colour), then
# their count (and padding): 260 floats
UNI_LIGHTS_COUNT = 256
UNI_LIGHTS_SIZE = 260


@dataclass(slots=True)
class Config:
    """What the GL context offers."""

    renderer_string: str = ""
    vendor_string: str = ""
    version_string: str = ""
    glsl_version_string: str = ""
    major_version: int = 0
    minor_version: int = 0
    anisotropic: bool = False  # GL_EXT_texture_filter_anisotropic
    debug_output: bool = False  # GL_ARB_debug_output
    stencil: bool = False  # whether there's a stencil buffer
    max_anisotropy: float = 0.0


@dataclass(slots=True)
class ShaderInfo:
    """A shader program and its uniforms' locations."""

    program: int = 0
    uni_vblend: int = -1
    uni_lm_scales_or_time: int = -1  # 3D: the lightmaps' scales; the water's: the time
    lm_scales: np.ndarray = field(default_factory=lambda: np.zeros((4, 4), dtype=np.float32))


@dataclass(slots=True)
class Shaders:
    """The programs, in the order they are made."""

    two_d: ShaderInfo = field(default_factory=ShaderInfo)  # textured
    two_d_tinted: ShaderInfo = field(default_factory=ShaderInfo)
    two_d_color: ShaderInfo = field(default_factory=ShaderInfo)  # flat colours
    post_process: ShaderInfo = field(default_factory=ShaderInfo)  # the FBO, not under water
    post_process_water: ShaderInfo = field(default_factory=ShaderInfo)  # the FBO under water
    lightmapped: ShaderInfo = field(default_factory=ShaderInfo)  # opaque faces
    translucent: ShaderInfo = field(default_factory=ShaderInfo)  # never lightmapped
    color_only: ShaderInfo = field(default_factory=ShaderInfo)  # beams
    turbulent: ShaderInfo = field(default_factory=ShaderInfo)  # water and the like
    lightmapped_flow: ShaderInfo = field(default_factory=ShaderInfo)  # scrolling
    translucent_flow: ShaderInfo = field(default_factory=ShaderInfo)
    sky: ShaderInfo = field(default_factory=ShaderInfo)
    sprite: ShaderInfo = field(default_factory=ShaderInfo)
    sprite_alpha: ShaderInfo = field(default_factory=ShaderInfo)  # alpha-tested
    alias: ShaderInfo = field(default_factory=ShaderInfo)  # models
    alias_color: ShaderInfo = field(default_factory=ShaderInfo)  # models in flat colours
    particle: ShaderInfo = field(default_factory=ShaderInfo)

    def all(self) -> list[tuple[str, ShaderInfo]]:
        return [(f.name, getattr(self, f.name)) for f in fields(self)]


class State:
    """The GL state the renderer keeps: what is bound (so it's bound only
    when it changes), the post-processing framebuffer, the programs, the
    vertex arrays and the uniform buffers."""

    def __init__(self) -> None:
        self.prev_mode = 0  # the last mode that worked
        # each lightmap has a texture for each of a surface's light styles
        self.lightmap_texture_ids = [[0] * MAX_LIGHTMAPS_PER_SURFACE
                                     for _ in range(MAX_LIGHTMAPS)]
        self.forget_bindings()

        # the framebuffer for post-processing (the water's warp)
        self.fbo = 0
        self.fbo_texture = 0  # its colour buffer
        self.fbo_width = 0
        self.fbo_height = 0
        self.fbo_renderbuffer = 0  # its depth and stencil buffer
        self.fbo_bound = False  # whether it's being drawn to

        self.shaders = Shaders()

        self.vao_3d = 0  # brushes and the like: 10 floats and a uint a vertex
        self.vbo_3d = 0
        self.ebo_3d = 0
        self.vao_alias = 0  # models: 9 floats (x, y, z, s, t, r, g, b, a)
        self.vbo_alias = 0
        self.ebo_alias = 0
        self.vao_particle = 0  # 9 floats (x, y, z, size, distance, r, g, b, a)
        self.vbo_particle = 0

        self.uni_common = np.zeros(UNI_COMMON_SIZE, dtype=np.float32)
        self.uni_2d = np.zeros(UNI_2D_SIZE, dtype=np.float32)
        self.uni_3d = np.zeros(UNI_3D_SIZE, dtype=np.float32)
        self.uni_lights = np.zeros(UNI_LIGHTS_SIZE, dtype=np.float32)
        self.ubo_common = 0
        self.ubo_2d = 0
        self.ubo_3d = 0
        self.ubo_lights = 0

        self.projection_matrix = hmm.matrix(1.0)
        self.view_matrix = hmm.matrix(1.0)

    def forget_bindings(self) -> None:
        """Nothing is bound (a new context's state)."""
        self.current_texture = 0  # on unit 0
        self.current_lightmap = 0  # its textures on units 1 to 4
        self.current_tmu = 0
        self.current_vao = 0
        self.current_vbo = 0
        self.current_ebo = 0
        self.current_program = 0
        self.current_ubo = 0

    def use_program(self, program: int) -> None:
        if program != self.current_program:
            self.current_program = program
            GL.glUseProgram(program)

    def bind_vao(self, vao: int) -> None:
        if vao != self.current_vao:
            self.current_vao = vao
            GL.glBindVertexArray(vao)

    def bind_vbo(self, vbo: int) -> None:
        if vbo != self.current_vbo:
            self.current_vbo = vbo
            GL.glBindBuffer(GL.GL_ARRAY_BUFFER, vbo)

    def bind_ebo(self, ebo: int) -> None:
        if ebo != self.current_ebo:
            self.current_ebo = ebo
            GL.glBindBuffer(GL.GL_ELEMENT_ARRAY_BUFFER, ebo)

    def select_tmu(self, tmu: int) -> None:
        if self.current_tmu != tmu:
            GL.glActiveTexture(tmu)
            self.current_tmu = tmu


class DrawFlag:
    """A draw command's state switches. Plain ints, not an IntFlag: they are
    tested for each draw command, where IntFlag's operators are some thirty
    times slower."""

    DISABLE_DEPTH_MASK = 1  # glDepthMask(GL_FALSE)
    BLEND = 2
    POLYGON_OFFSET_FILL = 4  # for gl_zfix
    USE_COLOR = 8
    USE_SCROLL = 16
    USE_LIGHTMAP_STYLES = 32
    USE_LIGHT_SCALE_FOR_TURB = 64


@dataclass(slots=True)
class DrawCommand:
    """A batched 3D draw: its state, and its indices in the batch."""

    texnum: int = 0
    lightmap: int = -1  # none
    shader: ShaderInfo | None = None
    model_matrix: int = 0  # into the batch's matrices; 0 is the identity
    scroll: float = 0.0
    light_scale_for_turb: float = 0.0
    alpha: float = 1.0  # the colour's alpha, or uni3D's
    color: list[int] = field(default_factory=lambda: [0, 0, 0])
    flags: int = 0  # DrawFlag
    # into the refdef's light styles; 255 ends them
    styles: list[int] = field(default_factory=lambda: [255, 0, 0, 0])
    # set when it's batched
    index_offset: int = 0
    element_count: int = 0

    def copy(self) -> "DrawCommand":
        return DrawCommand(self.texnum, self.lightmap, self.shader, self.model_matrix,
                           self.scroll, self.light_scale_for_turb, self.alpha, list(self.color),
                           self.flags, list(self.styles), self.index_offset, self.element_count)


@dataclass(slots=True)
class Image:
    """A texture (what RegisterSkin and the like return)."""

    name: str = ""  # its game path, with the extension
    type: ImageType | int = 0
    width: int = 0  # the source image's
    height: int = 0
    registration_sequence: int = 0  # 0: the slot is free
    texture_chain: list[Any] | None = None  # the world's surfaces this frame
    texnum: int = 0  # the GL texture
    sl: float = 0.0  # its part of the texture: 0, 0 to 1, 1 unless in the scrap
    tl: float = 0.0
    sh: float = 0.0
    th: float = 0.0
    scrap: bool = False
    has_alpha: bool = False
    is_lava: bool = False  # drawn brighter


class LightmapState:
    """The lightmaps being built: the block being filled, and its pixels
    (kept, so that the dynamic lights can update parts of them)."""

    def __init__(self) -> None:
        self.current_lightmap_texture = 0  # into State.lightmap_texture_ids
        self.blocks = BlockAllocator(BLOCK_WIDTH, BLOCK_HEIGHT)
        self.lightmap_buffers = [bytearray(LIGHTMAP_BYTES * BLOCK_WIDTH * BLOCK_HEIGHT)
                                 for _ in range(MAX_LIGHTMAPS_PER_SURFACE)]


def vector() -> np.ndarray:
    return np.zeros(3, dtype=np.float32)


def reset_clear_color() -> None:
    GL.glClearColor(1, 0, 0.5, 0.5)
