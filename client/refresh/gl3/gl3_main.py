"""The gl3 renderer's set-up and the frame (Yamagi's gl3_main.c): its cvars,
the video mode, the 3D draw batches, the view's matrices, the entities,
beams, sprites and particles, and the entry points the client calls.

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2016-2017 Daniel Gibson;
GPL version 2 or later.
"""

import copy
import ctypes
import math
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any

import numpy as np
import OpenGL.GL as GL
from OpenGL.GL.EXT.texture_filter_anisotropic import GL_MAX_TEXTURE_MAX_ANISOTROPY_EXT

from client import ref
from client.refresh import ref_shared, renderer
from client.refresh.files import models as files_models
from client.refresh.files import pcx as files_pcx
from client.refresh.files import surf as files_surf
from client.refresh.gl3 import (
    gl3_draw,
    gl3_image,
    gl3_light,
    gl3_mesh,
    gl3_misc,
    gl3_model,
    gl3_sdl,
    gl3_shaders,
    gl3_surf,
    gl3_warp,
)
from client.refresh.gl3.header import hmm, local, model
from client.refresh.gl3.header.local import DrawCommand, DrawFlag
from common import clientserver
from common.header import common as common_h
from common.header import shared
from common.shared import shared as shared_c

REF_VERSION = "Yamagi Quake II OpenGL3 Refresher"

MAX_BATCH_VERTICES = 65535  # the indices are 16 bits
BEAM_SEGMENTS = 6

ri: Any = None  # the client's imports (get_ref_api's)

config = local.Config()
state = local.State()

# the palette SetPalette sets (a cinematic's, or the game's): RGBA bytes
raw_palette = np.zeros(256, dtype=np.uint32)


@dataclass(slots=True)
class VideoSize:
    """The window's drawable size (the C's vid)."""

    width: int = 0
    height: int = 0


vid = VideoSize()


@dataclass(slots=True)
class Gl3Cvars:
    """The renderer's cvars (made by register_cvars), by their names."""

    hand: Any = None
    r_gunfov: Any = None
    r_farsee: Any = None
    gl_drawbuffer: Any = None
    r_vsync: Any = None
    r_msaa_samples: Any = None
    r_retexturing: Any = None
    r_scale8bittextures: Any = None
    gl3_debugcontext: Any = None
    r_mode: Any = None
    r_customwidth: Any = None
    r_customheight: Any = None
    gl3_particle_size: Any = None
    gl3_particle_fade_factor: Any = None
    gl3_particle_square: Any = None
    gl3_colorlight: Any = None
    gl_polyblend: Any = None
    r_norefresh: Any = None
    r_drawentities: Any = None
    r_drawworld: Any = None
    r_fullbright: Any = None
    r_fixsurfsky: Any = None
    r_palettedtexture: Any = None
    r_validation: Any = None
    r_nolerp_list: Any = None
    r_lerp_list: Any = None
    r_2d_unfiltered: Any = None
    r_videos_unfiltered: Any = None
    gl_nobind: Any = None
    gl_showtris: Any = None
    gl_texturemode: Any = None
    r_anisotropic: Any = None
    vid_fullscreen: Any = None
    vid_gamma: Any = None
    gl3_intensity: Any = None
    gl3_intensity_2d: Any = None
    r_lightlevel: Any = None
    gl3_overbrightbits: Any = None
    r_lightmap: Any = None
    r_shadows: Any = None
    r_modulate: Any = None
    gl_zfix: Any = None
    r_clear: Any = None
    r_cull: Any = None
    r_lockpvs: Any = None
    r_novis: Any = None
    r_speeds: Any = None
    gl_finish: Any = None
    gl_znear: Any = None
    gl3_usefbo: Any = None
    gl3_show_draw_stats: Any = None


cvars = Gl3Cvars()

_ARCHIVE = shared.CVAR_ARCHIVE
# (the field, the cvar's name, its default, its flags)
_CVARS = (
    ("hand", "hand", "0", shared.CVAR_USERINFO | _ARCHIVE),
    ("r_gunfov", "r_gunfov", "80", _ARCHIVE),
    ("r_farsee", "r_farsee", "0", shared.CVAR_LATCH | _ARCHIVE),
    ("gl_drawbuffer", "gl_drawbuffer", "GL_BACK", 0),
    ("r_vsync", "r_vsync", "1", _ARCHIVE),
    ("r_msaa_samples", "r_msaa_samples", "0", _ARCHIVE),
    ("r_retexturing", "r_retexturing", "1", _ARCHIVE),
    ("r_scale8bittextures", "r_scale8bittextures", "0", _ARCHIVE),
    ("gl3_debugcontext", "gl3_debugcontext", "0", 0),
    ("r_mode", "r_mode", "4", _ARCHIVE),
    ("r_customwidth", "r_customwidth", "1024", _ARCHIVE),
    ("r_customheight", "r_customheight", "768", _ARCHIVE),
    ("gl3_particle_size", "gl3_particle_size", "40", _ARCHIVE),
    ("gl3_particle_fade_factor", "gl3_particle_fade_factor", "1.2", _ARCHIVE),
    ("gl3_particle_square", "gl3_particle_square", "0", _ARCHIVE),
    # 0: the lights (lightmaps, dynamic lights, on models) are white
    ("gl3_colorlight", "gl3_colorlight", "1", _ARCHIVE),
    ("gl_polyblend", "gl_polyblend", "1", _ARCHIVE),
    ("r_norefresh", "r_norefresh", "0", 0),
    ("r_drawentities", "r_drawentities", "1", 0),
    ("r_drawworld", "r_drawworld", "1", 0),
    ("r_fullbright", "r_fullbright", "0", 0),
    ("r_fixsurfsky", "r_fixsurfsky", "0", _ARCHIVE),
    ("r_palettedtexture", "r_palettedtexture", "0", 0),
    ("r_validation", "r_validation", "0", _ARCHIVE),
    # the characters and crosshairs aren't filtered
    ("r_nolerp_list", "r_nolerp_list",
     "pics/conchars.pcx pics/ch1.pcx pics/ch2.pcx pics/ch3.pcx", _ARCHIVE),
    # always filtered, even with r_2D_unfiltered or an unfiltered texture mode
    ("r_lerp_list", "r_lerp_list", "", _ARCHIVE),
    ("r_2d_unfiltered", "r_2D_unfiltered", "0", _ARCHIVE),  # no 2D is filtered
    ("r_videos_unfiltered", "r_videos_unfiltered", "0", _ARCHIVE),
    ("gl_nobind", "gl_nobind", "0", 0),
    ("gl_showtris", "gl_showtris", "0", 0),
    ("gl_texturemode", "gl_texturemode", "GL_LINEAR_MIPMAP_NEAREST", _ARCHIVE),
    ("r_anisotropic", "r_anisotropic", "0", _ARCHIVE),
    ("vid_fullscreen", "vid_fullscreen", "0", _ARCHIVE),
    ("vid_gamma", "vid_gamma", "1.2", _ARCHIVE),
    ("gl3_intensity", "gl3_intensity", "1.5", _ARCHIVE),
    ("gl3_intensity_2d", "gl3_intensity_2D", "1.5", _ARCHIVE),
    ("r_lightlevel", "r_lightlevel", "0", 0),
    ("gl3_overbrightbits", "gl3_overbrightbits", "1.3", _ARCHIVE),
    ("r_lightmap", "r_lightmap", "0", 0),
    ("r_shadows", "r_shadows", "0", _ARCHIVE),
    ("r_modulate", "r_modulate", "1", _ARCHIVE),
    ("gl_zfix", "gl_zfix", "0", 0),
    ("r_clear", "r_clear", "0", 0),
    ("r_cull", "r_cull", "1", 0),
    ("r_lockpvs", "r_lockpvs", "0", 0),
    ("r_novis", "r_novis", "0", 0),
    ("r_speeds", "r_speeds", "0", 0),
    ("gl_finish", "gl_finish", "0", _ARCHIVE),
    ("gl_znear", "gl_znear", "4", _ARCHIVE),
    # a framebuffer object for the post-processing (the water's warp)
    ("gl3_usefbo", "gl3_usefbo", "1", _ARCHIVE),
    ("gl3_show_draw_stats", "gl3_show_draw_stats", "0", _ARCHIVE),
)


def _vector() -> np.ndarray:
    return np.zeros(3, dtype=np.float32)


@dataclass(slots=True)
class View:
    """The world and the frame being drawn: the refdef, where the view is,
    what is visible from it, and the frame's counts."""

    world_model: Any = None
    refdef: ref.RefDef = field(default_factory=ref.RefDef)
    origin: np.ndarray = field(default_factory=_vector)
    forward: np.ndarray = field(default_factory=_vector)
    right: np.ndarray = field(default_factory=_vector)
    up: np.ndarray = field(default_factory=_vector)
    frustum: list[Any] = field(default_factory=lambda: [shared.cplane_t() for _ in range(4)])
    # the view's PVS clusters (two, when the view is near water), and last frame's
    cluster: int = 0
    cluster2: int = 0
    old_cluster: int = 0
    old_cluster2: int = 0
    vis_frame_count: int = 0  # bumped when the PVS changes
    frame_count: int = 0  # for the dynamic lights' marks
    depth_min: float = 0.0
    depth_max: float = 1.0
    blend: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])  # the flash
    brush_polys: int = 0  # r_speeds
    alias_polys: int = 0


view = View()

# the vertices of the 3D batches
BRUSH_VERTEX = model.BRUSH_VERTEX


def _styles_equal(a: list[int], b: list[int]) -> bool:
    """Whether two surfaces' light styles agree (up to the first 255, which
    ends them)."""
    for i in range(local.MAX_LIGHTMAPS_PER_SURFACE):
        style = a[i]
        if style != b[i]:
            return False
        if style == 255:
            break
    return True


def _same_draw_state(a: DrawCommand, b: DrawCommand) -> bool:
    """Whether b can be drawn in the same call as a."""
    if (a.flags != b.flags or a.shader is not b.shader or a.texnum != b.texnum
            or a.lightmap != b.lightmap or a.model_matrix != b.model_matrix):
        return False
    flags = a.flags
    if flags & DrawFlag.USE_SCROLL and a.scroll != b.scroll:
        return False
    if (flags & DrawFlag.USE_LIGHT_SCALE_FOR_TURB
            and a.light_scale_for_turb != b.light_scale_for_turb):
        return False
    if flags & DrawFlag.USE_COLOR and a.color != b.color:
        return False
    if a.alpha != b.alpha:
        return False
    return not (flags & DrawFlag.USE_LIGHTMAP_STYLES and not _styles_equal(a.styles, b.styles))


def _update_lm_scales(scales: np.ndarray, shader: local.ShaderInfo) -> None:
    """The lightmaps' scales into the program's uniform, when they changed."""
    changed = False
    for i in range(local.MAX_LIGHTMAPS_PER_SURFACE):
        if changed:
            shader.lm_scales[i] = scales[i]
        elif (shader.lm_scales[i][0] != scales[i][0] or shader.lm_scales[i][1] != scales[i][1]
              or shader.lm_scales[i][2] != scales[i][2]
              or shader.lm_scales[i][3] != scales[i][3]):
            shader.lm_scales[i] = scales[i]
            changed = True
    if changed:
        GL.glUniform4fv(shader.uni_lm_scales_or_time, local.MAX_LIGHTMAPS_PER_SURFACE,
                        shader.lm_scales)


class Batch:
    """Consecutive 3D draws (of BRUSH_VERTEX vertices), with their fans and
    strips as triangles, joined into as few draw calls as their state
    allows."""

    def __init__(self) -> None:
        self.vertices: list[np.ndarray] = []
        self.vertex_count = 0
        self.indices: list[int] = []
        self.commands: list[DrawCommand] = []
        self.model_matrices: list[np.ndarray] = []

    def reset(self) -> None:
        """Empty; the first model matrix is the identity."""
        self.clear()
        self.model_matrices[:] = [local.IDENTITY]

    def clear(self) -> None:
        self.vertices.clear()
        self.vertex_count = 0
        self.indices.clear()
        self.commands.clear()
        self.model_matrices.clear()

    def set_model_matrix(self, command: DrawCommand, matrix: np.ndarray) -> None:
        command.model_matrix = len(self.model_matrices)
        self.model_matrices.append(matrix)

    def add(self, vertices: np.ndarray, count: int, mode: int, command: DrawCommand) -> None:
        """Adds a fan, strip or triangles of the vertices, drawn with a copy of
        the command's state."""
        if count > MAX_BATCH_VERTICES:
            clientserver.printf(f"WARNING: Discarding a draw command with {count} vertices "
                                f"(max {MAX_BATCH_VERTICES} allowed)!\n")
            return
        if self.vertex_count + count > MAX_BATCH_VERTICES:
            self.draw()
        command = command.copy()
        first = self.vertex_count
        indices = self.indices
        command.index_offset = len(indices)
        assert command.shader is not None
        if mode == GL.GL_TRIANGLE_FAN:
            for i in range(1, count - 1):
                indices.extend((first, first + i, first + i + 1))
        elif mode == GL.GL_TRIANGLE_STRIP:
            # two triangles at once, as odd and even ones turn differently
            i = 1
            while i < count - 2:
                indices.extend((first + i - 1, first + i, first + i + 1,
                                first + i, first + i + 2, first + i + 1))
                i += 2
            if i < count - 1:
                indices.extend((first + i - 1, first + i, first + i + 1))
        elif mode == GL.GL_TRIANGLES:
            indices.extend(range(first, first + count))
        else:
            clientserver.printf(
                f"GL3_BufferAndDraw3D(): WARNING: Unsupported drawmode 0x{mode:x}\n")
            return
        self.vertices.append(vertices[:count])
        self.vertex_count += count
        added = len(indices) - command.index_offset
        commands = self.commands
        if commands and _same_draw_state(commands[-1], command):
            commands[-1].element_count += added
        else:
            command.element_count = added
            commands.append(command)

    def draw(self) -> None:
        """Draws what is batched, setting only the state that changes between
        the commands, and empties the batch."""
        commands = self.commands
        if not commands:
            return
        state.bind_vao(state.vao_3d)
        state.bind_vbo(state.vbo_3d)
        state.bind_ebo(state.ebo_3d)

        # joined as bytes: joining the record arrays makes numpy merge their
        # field types for each one (slow)
        vertices = np.concatenate([v.view(np.uint8) for v in self.vertices])
        indices = np.array(self.indices, dtype=np.uint16)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, vertices.nbytes, vertices, GL.GL_STREAM_DRAW)
        GL.glBufferData(GL.GL_ELEMENT_ARRAY_BUFFER, indices.nbytes, indices, GL.GL_STREAM_DRAW)
        gl3_draw.stats.num_buffer_vertex_data += 1

        uni_3d = state.uni_3d
        uni_common = state.uni_common
        lightstyles = view.refdef.lightstyles
        # the state as it is, as far as known; the flags and the matrix differ
        # from the first command's, so that they are set for it
        current = DrawCommand()
        current.texnum = state.current_texture
        current.lightmap = state.current_lightmap
        current.alpha = float(uni_3d[local.UNI_3D_ALPHA])
        current.scroll = float(uni_3d[local.UNI_3D_SCROLL])
        current.light_scale_for_turb = float(uni_3d[local.UNI_3D_LIGHT_SCALE_FOR_TURB])
        current.flags = ~commands[0].flags & 0xFF
        current.model_matrix = commands[0].model_matrix + 1
        shader = None

        for command in commands:
            flags = command.flags
            changed = flags ^ current.flags
            update_3d = False

            if command.shader is not current.shader:
                shader = command.shader
                state.use_program(shader.program)
            if command.texnum != state.current_texture:
                gl3_image.bind(command.texnum)
            if command.lightmap >= 0:
                gl3_image.bind_lightmap(command.lightmap)

            if changed & DrawFlag.DISABLE_DEPTH_MASK:
                GL.glDepthMask((flags & DrawFlag.DISABLE_DEPTH_MASK) == 0)
            if changed & DrawFlag.BLEND:
                if flags & DrawFlag.BLEND:
                    GL.glEnable(GL.GL_BLEND)
                else:
                    GL.glDisable(GL.GL_BLEND)
            if changed & DrawFlag.POLYGON_OFFSET_FILL:
                if flags & DrawFlag.POLYGON_OFFSET_FILL:
                    GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
                else:
                    GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)

            if flags & DrawFlag.USE_SCROLL and command.scroll != uni_3d[local.UNI_3D_SCROLL]:
                uni_3d[local.UNI_3D_SCROLL] = command.scroll
                update_3d = True
            if (flags & DrawFlag.USE_LIGHT_SCALE_FOR_TURB and command.light_scale_for_turb
                    != uni_3d[local.UNI_3D_LIGHT_SCALE_FOR_TURB]):
                uni_3d[local.UNI_3D_LIGHT_SCALE_FOR_TURB] = command.light_scale_for_turb
                update_3d = True

            if (flags & DrawFlag.USE_LIGHTMAP_STYLES
                    and not _styles_equal(command.styles, current.styles)):
                scales = np.zeros((local.MAX_LIGHTMAPS_PER_SURFACE, 4), dtype=np.float32)
                scales[0] = (1.0, 1.0, 1.0, 1.0)
                for i, style in enumerate(command.styles):
                    if style == 255:
                        break
                    rgb = lightstyles[style].rgb
                    scales[i] = (rgb[0], rgb[1], rgb[2], 1.0)
                _update_lm_scales(scales, shader)

            if flags & DrawFlag.USE_COLOR:
                if command.alpha != current.alpha or command.color != current.color:
                    color = command.color
                    start = local.UNI_COMMON_COLOR
                    uni_common[start] = color[0] * (1.0 / 255.0)
                    uni_common[start + 1] = color[1] * (1.0 / 255.0)
                    uni_common[start + 2] = color[2] * (1.0 / 255.0)
                    uni_common[start + 3] = command.alpha
                    gl3_shaders.update_ubo_common()
            elif flags & DrawFlag.BLEND and command.alpha != uni_3d[local.UNI_3D_ALPHA]:
                uni_3d[local.UNI_3D_ALPHA] = command.alpha
                update_3d = True

            if command.model_matrix != current.model_matrix:
                uni_3d[local.UNI_3D_MODEL:local.UNI_3D_MODEL + 16] = \
                    self.model_matrices[command.model_matrix].flatten()
                update_3d = True

            if update_3d:
                gl3_shaders.update_ubo_3d()

            GL.glDrawElements(GL.GL_TRIANGLES, command.element_count, GL.GL_UNSIGNED_SHORT,
                              ctypes.c_void_p(command.index_offset * 2))  # 16-bit indices
            current = command
            gl3_draw.stats.num_3d_draws += 1

        self.vertices.clear()
        self.vertex_count = 0
        self.indices.clear()
        self.commands.clear()
        del self.model_matrices[1:]  # the identity stays

        # back to the defaults for the other drawing (models, particles, 2D)
        if current.model_matrix != 0:
            uni_3d[local.UNI_3D_MODEL:local.UNI_3D_MODEL + 16] = local.IDENTITY.flatten()
            gl3_shaders.update_ubo_3d()
        if current.flags & DrawFlag.BLEND:
            GL.glDisable(GL.GL_BLEND)
        if current.flags & DrawFlag.DISABLE_DEPTH_MASK:
            GL.glDepthMask(GL.GL_TRUE)
        if current.flags & DrawFlag.POLYGON_OFFSET_FILL:
            GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)


batch = Batch()


def rotation_zyx(around_z: float, around_y: float, around_x: float) -> np.ndarray:
    """Yaw, pitch and roll: R_z * R_y * R_x, in degrees (the names as
    http://planning.cs.uiuc.edu/node102.html)."""
    alpha = hmm.to_radians(around_z)
    beta = hmm.to_radians(around_y)
    gamma = hmm.to_radians(around_x)
    sin_a, cos_a = math.sin(alpha), math.cos(alpha)
    sin_b, cos_b = math.sin(beta), math.cos(beta)
    sin_g, cos_g = math.sin(gamma), math.cos(gamma)
    return np.array([  # by columns
        [cos_a * cos_b, sin_a * cos_b, -sin_b, 0],
        [cos_a * sin_b * sin_g - sin_a * cos_g, sin_a * sin_b * sin_g + cos_a * cos_g,
         cos_b * sin_g, 0],
        [cos_a * sin_b * cos_g + sin_a * sin_g, sin_a * sin_b * cos_g - cos_a * sin_g,
         cos_b * cos_g, 0],
        [0, 0, 0, 1],
    ], dtype=np.float32)


def rotation_xyz(around_x: float, around_y: float, around_z: float) -> np.ndarray:
    """R_x * R_y * R_z, in degrees."""
    alpha = hmm.to_radians(around_x)
    beta = hmm.to_radians(around_y)
    gamma = hmm.to_radians(around_z)
    sin_a, cos_a = math.sin(alpha), math.cos(alpha)
    sin_b, cos_b = math.sin(beta), math.cos(beta)
    sin_g, cos_g = math.sin(gamma), math.cos(gamma)
    return np.array([  # by columns
        [cos_b * cos_g, sin_a * sin_b * cos_g + cos_a * sin_g,
         -cos_a * sin_b * cos_g + sin_a * sin_g, 0],
        [-cos_b * sin_g, -sin_a * sin_b * sin_g + cos_a * cos_g,
         cos_a * sin_b * sin_g + sin_a * cos_g, 0],
        [sin_b, -sin_a * cos_b, cos_a * cos_b, 0],
        [0, 0, 0, 1],
    ], dtype=np.float32)


def entity_matrix(entity: Any) -> np.ndarray:
    """The entity's model matrix: turned by its angles (pitch about y, yaw
    about z, roll about x), then moved to its origin."""
    matrix = rotation_zyx(entity.angles[1], -entity.angles[0], -entity.angles[2])
    for i in range(3):
        matrix[3][i] = entity.origin[i]
    return matrix


def rotate_uni3d_for_entity(entity: Any) -> None:
    """uni3D's model matrix times the entity's."""
    model_slice = slice(local.UNI_3D_MODEL, local.UNI_3D_MODEL + 16)
    model_matrix = state.uni_3d[model_slice].reshape(4, 4)
    state.uni_3d[model_slice] = hmm.multiply(model_matrix, entity_matrix(entity)).flatten()
    gl3_shaders.update_ubo_3d()


def rotate_for_entity(entity: Any, command: DrawCommand) -> None:
    """The command's model matrix is the entity's."""
    batch.set_model_matrix(command, entity_matrix(entity))


def print_strings(show_extensions: bool) -> None:
    """The GL strings; the extensions too, else only to the developer."""
    print_extensions = clientserver.printf if show_extensions else clientserver.dprintf
    clientserver.printf(f"GL_VENDOR: {config.vendor_string}\n")
    clientserver.printf(f"GL_RENDERER: {config.renderer_string}\n")
    clientserver.printf(f"GL_VERSION: {config.version_string}\n")
    clientserver.printf(f"GL_SHADING_LANGUAGE_VERSION: {config.glsl_version_string}\n")
    count = GL.glGetIntegerv(GL.GL_NUM_EXTENSIONS)
    print_extensions("GL_EXTENSIONS:")
    for i in range(count):
        print_extensions(" {}".format(GL.glGetStringi(GL.GL_EXTENSIONS, i).decode("ascii")))
    print_extensions("\n")
    clientserver.printf(f"GL_NUM_EXTENSIONS: {count}\n")


def strings_command() -> None:
    """gl_strings"""
    print_strings(True)


def register_cvars() -> None:
    """The cvars and the commands."""
    for name, cvar_name, default, flags in _CVARS:
        setattr(cvars, name, ri.Cvar_Get(cvar_name, default, flags))
    ri.Cmd_AddCommand("imagelist", gl3_image.image_list_command)
    ri.Cmd_AddCommand("screenshot", gl3_misc.screenshot)
    ri.Cmd_AddCommand("modellist", gl3_model.GL3_Mod_Modellist_f)
    ri.Cmd_AddCommand("gl_strings", strings_command)


class ModeResult(IntEnum):
    OK = 0
    INVALID_MODE = 1
    UNKNOWN = 2


def _try_mode(width: int, height: int, mode: float,
              fullscreen: int) -> tuple[ModeResult, int, int]:
    """Makes the window in the mode (-1: the given size; -2: the desktop's),
    and the drawable's size."""
    clientserver.printf(f"Setting mode {int(mode)}:")
    if mode >= 0:
        ok, w, h = ri.Vid_GetModeInfo(int(mode))
        if not ok:
            clientserver.printf(" invalid mode\n")
            return ModeResult.INVALID_MODE, width, height
        width, height = w, h
    if mode == -2:
        ok, w, h = ri.GLimp_GetDesktopMode()
        if not ok:
            clientserver.printf(" can't detect mode\n")
            return ModeResult.INVALID_MODE, width, height
        width, height = w, h
    clientserver.printf(f" {width}x{height} (vid_fullscreen {int(fullscreen)})\n")

    if not ri.GLimp_InitGraphics(int(fullscreen), width, height):
        return ModeResult.INVALID_MODE, width, height
    if mode == -2 or fullscreen:
        state.bind_vbo(0)

    # The renderer has the size twice: the client's (in the refdef) and
    # vid's. They are the same: the window's size goes to the client, which
    # puts it in the refdef. But with high DPI the drawable can differ from
    # the size asked for, and is known only now that there's a context, so
    # vid takes the drawable's size as the client does. A fullscreen window
    # (vid_fullscreen 2) takes it only for the desktop's mode; otherwise it
    # would scale every mode to the window.
    if gl3_sdl.context.high_dpi_aware:
        if cvars.vid_fullscreen.value != 2 or cvars.r_mode.value == -2:
            width, height = gl3_sdl.context.drawable_size()
    return ModeResult.OK, width, height


def set_mode() -> bool:
    """The window in r_mode; else without multisampling; else in the last
    mode that worked."""
    fullscreen = int(cvars.vid_fullscreen.value)
    r_mode = cvars.r_mode
    # mode -1 takes the custom size
    vid.width = int(cvars.r_customwidth.value)
    vid.height = int(cvars.r_customheight.value)

    result, vid.width, vid.height = _try_mode(vid.width, vid.height, r_mode.value, fullscreen)
    if result == ModeResult.OK:
        state.prev_mode = 4 if r_mode.value == -1 else int(r_mode.value)  # 4: safe for custom
        return True

    if result == ModeResult.INVALID_MODE:
        clientserver.printf("ref_gl3::GL3_SetMode() - invalid mode\n")
        msaa = cvars.r_msaa_samples
        if msaa.value != 0.0:
            clientserver.printf(f"gl_msaa_samples was {int(msaa.value)} - will try again "
                                "with gl_msaa_samples = 0\n")
            ri.Cvar_SetValue("r_msaa_samples", 0.0)
            msaa.modified = False
            result, vid.width, vid.height = _try_mode(vid.width, vid.height, r_mode.value, 0)
            if result == ModeResult.OK:
                return True
        if r_mode.value == state.prev_mode:
            # trying again would crash anyway (it already failed in the safe mode)
            return False
        ri.Cvar_SetValue("r_mode", state.prev_mode)
        r_mode.modified = False

    # back to something safe
    result, vid.width, vid.height = _try_mode(vid.width, vid.height, state.prev_mode, 0)
    if result != ModeResult.OK:
        clientserver.printf("ref_gl3::GL3_SetMode() - could not revert to safe mode\n")
        return False
    return True


def reset_clear_color() -> None:
    GL.glClearColor(1, 0, 0.5, 0.5)


def init() -> bool:
    shared_c.Swap_Init()
    clientserver.printf("Refresh: " + REF_VERSION + "\n")
    clientserver.printf("Client: " + common_h.YQ2VERSION + "\n\n")

    gl3_draw.palette[:] = files_pcx.load_palette()
    batch.reset()
    register_cvars()

    state.prev_mode = 4  # safe
    if not set_mode():
        clientserver.printf("ref_gl3::R_Init() - could not R_SetMode()\n")
        return False
    ri.Vid_MenuInit()

    config.vendor_string = GL.glGetString(GL.GL_VENDOR).decode("ascii", "replace")
    config.renderer_string = GL.glGetString(GL.GL_RENDERER).decode("ascii", "replace")
    config.version_string = GL.glGetString(GL.GL_VERSION).decode("ascii", "replace")
    config.glsl_version_string = GL.glGetString(
        GL.GL_SHADING_LANGUAGE_VERSION).decode("ascii", "replace")
    clientserver.printf("\nOpenGL features:\n")
    print_strings(False)

    clientserver.printf("\nProbing for OpenGL extensions:\n")
    clientserver.printf(" - Anisotropic Filtering: ")
    if config.anisotropic:
        config.max_anisotropy = float(GL.glGetFloatv(GL_MAX_TEXTURE_MAX_ANISOTROPY_EXT))
        clientserver.printf(f"Max level: {int(config.max_anisotropy)}x\n")
    else:
        config.max_anisotropy = 0.0
        clientserver.printf("Not supported\n")
    if config.debug_output:
        clientserver.printf(" - OpenGL Debug Output: Supported ")
        debug_context = cvars.gl3_debugcontext.value
        if debug_context == 0.0:
            clientserver.printf("(but disabled with gl3_debugcontext = 0)\n")
        else:
            clientserver.printf(f"and enabled with gl3_debugcontext = {int(debug_context)}\n")
    else:
        clientserver.printf(" - OpenGL Debug Output: Not Supported\n")

    # the textures of every lightmap there can be
    per_lightmap = local.MAX_LIGHTMAPS_PER_SURFACE
    ids = GL.glGenTextures(local.MAX_LIGHTMAPS * per_lightmap)
    for i in range(local.MAX_LIGHTMAPS):
        for j in range(per_lightmap):
            state.lightmap_texture_ids[i][j] = int(ids[i * per_lightmap + j])

    reset_clear_color()
    gl3_misc.set_default_state()
    if gl3_shaders.init_shaders():
        clientserver.printf("Loading shaders succeeded.\n")
    else:
        clientserver.printf("Loading shaders failed.\n")
        return False

    gl3_model.cache.registration_sequence = 1
    gl3_image.scrap_init()
    gl3_model.GL3_Mod_Init()
    gl3_misc.init_particle_texture()
    gl3_draw.init_local()
    gl3_surf.surf_init()

    # its texture and renderbuffer are made in setup_gl, at the view's size
    state.fbo = GL.glGenFramebuffers(1)
    state.fbo_width = state.fbo_height = -1
    clientserver.printf("\n")
    return True


def shutdown() -> None:
    for command in ("modellist", "screenshot", "imagelist", "gl_strings"):
        ri.Cmd_RemoveCommand(command)

    # the GL objects only exist if the context did (and with it the shaders)
    if state.shaders.two_d.program != 0:
        gl3_model.GL3_Mod_FreeAll()
        gl3_mesh.shutdown_meshes()
        gl3_image.shutdown_images()
        gl3_surf.surf_shutdown()
        gl3_draw.shutdown_local()
        gl3_shaders.shutdown_shaders()
        if state.fbo_renderbuffer != 0:
            GL.glDeleteRenderbuffers(1, [state.fbo_renderbuffer])
        if state.fbo_texture != 0:
            GL.glDeleteTextures(1, [state.fbo_texture])
        if state.fbo != 0:
            GL.glDeleteFramebuffers(1, [state.fbo])
        state.fbo_renderbuffer = state.fbo_texture = state.fbo = 0
        state.fbo_bound = False
        state.fbo_width = state.fbo_height = -1

    batch.clear()
    gl3_sdl.context.shutdown()
    # The C unloads the renderer here, so its state is zero when it's loaded
    # again; this module stays. The new context has nothing bound, and objects
    # with the old ones' ids would not be bound (a GLError on vid_restart).
    state.forget_bindings()


def draw_beam(entity: Any) -> None:
    """A beam: a tube from the entity's origin to its old origin, as wide
    as its frame, in its skin's palette colour."""
    command = DrawCommand()
    origin = np.array(entity.origin[:3], dtype=np.float32)
    direction = np.array(entity.oldorigin[:3], dtype=np.float32) - origin
    normalized = direction.copy()
    if shared_c.VectorNormalize(normalized) == 0:
        return
    perpendicular = _vector()
    shared_c.PerpendicularVector(perpendicular, normalized)
    shared_c.VectorScale(perpendicular, entity.frame / 2, perpendicular)

    starts = np.zeros((BEAM_SEGMENTS, 3), dtype=np.float32)
    for i in range(BEAM_SEGMENTS):
        shared_c.RotatePointAroundVector(starts[i], normalized, perpendicular,
                                         (360.0 / BEAM_SEGMENTS) * i)
        starts[i] += origin
    ends = starts + direction

    command.flags |= DrawFlag.BLEND | DrawFlag.DISABLE_DEPTH_MASK | DrawFlag.USE_COLOR
    command.shader = state.shaders.color_only
    color = gl3_draw.palette[entity.skinnum & 0xFF]
    command.color = [color[0] & 0xFF, color[1] & 0xFF, color[2] & 0xFF]
    command.alpha = entity.alpha

    vertices = np.zeros(BEAM_SEGMENTS * 4, dtype=BRUSH_VERTEX)
    following = (np.arange(BEAM_SEGMENTS) + 1) % BEAM_SEGMENTS
    positions = vertices["pos"]
    positions[0::4] = starts
    positions[1::4] = ends
    positions[2::4] = starts[following]
    positions[3::4] = ends[following]
    batch.add(vertices, BEAM_SEGMENTS * 4, GL.GL_TRIANGLE_STRIP, command)


def draw_sprite_model(entity: Any, sprite_model: Any) -> None:
    """A sprite: its frame's quad, facing the view (never culled: it's one
    polygon without a surface cache)."""
    command = DrawCommand()
    sprite = sprite_model.extra_data
    entity.frame %= sprite.num_frames
    frame = sprite.frames[entity.frame]
    up, right = view.up, view.right

    alpha = 1.0
    if entity.flags & shared.RF_TRANSLUCENT:
        command.flags |= DrawFlag.DISABLE_DEPTH_MASK
        alpha = entity.alpha
    command.alpha = alpha
    skin = sprite_model.skins[entity.frame] or gl3_misc.notexture
    command.texnum = skin.texnum
    if alpha == 1.0:
        command.shader = state.shaders.sprite_alpha  # alpha-tested
    else:
        command.flags |= DrawFlag.BLEND
        command.shader = state.shaders.sprite

    vertices = np.zeros(4, dtype=BRUSH_VERTEX)
    vertices["texCoord"] = ((0, 1), (0, 0), (1, 0), (1, 1))
    position = _vector()
    corners = ((-frame.origin_y, -frame.origin_x),
               (frame.height - frame.origin_y, -frame.origin_x),
               (frame.height - frame.origin_y, frame.width - frame.origin_x),
               (-frame.origin_y, frame.width - frame.origin_x))
    for i, (along_up, along_right) in enumerate(corners):
        shared_c.VectorMA(entity.origin, along_up, up, position)
        shared_c.VectorMA(position, along_right, right, position)
        vertices[i]["pos"] = position
    batch.add(vertices, 4, GL.GL_TRIANGLE_FAN, command)


# the null model: a double pyramid, its fans' points
_NULL_RING = [(16 * math.cos(i * math.pi / 2), 16 * math.sin(i * math.pi / 2), 0)
              for i in range(5)]


def draw_null_model(entity: Any) -> None:
    """An entity without a model: a small double pyramid in its light."""
    command = DrawCommand()
    if entity.flags & shared.RF_TRANSLUCENT:
        command.flags |= DrawFlag.DISABLE_DEPTH_MASK
    light = _vector()
    if entity.flags & shared.RF_FULLBRIGHT:
        light[:] = 1.0
    else:
        light[:] = gl3_light.light_point(entity, entity.origin)
    rotate_for_entity(entity, command)
    command.alpha = 1.0
    command.color = [int(light[i] * 255.0) & 255 for i in range(3)]
    command.flags |= DrawFlag.USE_COLOR
    command.shader = state.shaders.color_only

    below = np.zeros(6, dtype=BRUSH_VERTEX)
    below["pos"] = [(0, 0, -16), *_NULL_RING]
    batch.add(below, 6, GL.GL_TRIANGLE_FAN, command)
    above = np.zeros(6, dtype=BRUSH_VERTEX)
    above[0]["pos"] = (0, 0, 16)
    above[1:] = below[5:0:-1]
    batch.add(above, 6, GL.GL_TRIANGLE_FAN, command)


# a particle's vertex: its position, size, distance from the view and colour
PARTICLE_VERTEX = np.dtype([("pos", "<f4", 3), ("size", "<f4"), ("dist", "<f4"),
                            ("color", "<f4", 4)])
assert PARTICLE_VERTEX.itemsize == 9 * 4  # gl3_surf.surf_init's attributes depend on it


def draw_particles() -> None:
    """The refdef's particles, as points sized in the shader."""
    refdef = view.refdef
    count = refdef.num_particles
    # the size looks right 480 pixels high; scaled to the real height
    point_size = cvars.gl3_particle_size.value * float(refdef.height) / 480.0
    if count == 0:
        return
    vertices = np.zeros(count, dtype=PARTICLE_VERTEX)
    view_origin = np.array(refdef.vieworg, dtype=np.float32)

    GL.glDepthMask(GL.GL_FALSE)
    GL.glEnable(GL.GL_BLEND)
    # GLES hasn't this (it may be always on); the shader sets gl_PointSize
    GL.glEnable(GL.GL_PROGRAM_POINT_SIZE)
    state.use_program(state.shaders.particle.program)

    particles = refdef.particles[:count]
    origins = np.array([p.origin for p in particles], dtype=np.float32)
    colors = np.array([gl3_draw.palette[p.color & 0xFF] for p in particles], dtype=np.float32)
    vertices["pos"] = origins
    vertices["size"] = point_size
    vertices["dist"] = np.linalg.norm(view_origin - origins, axis=1)
    vertices["color"][:, 0:3] = colors[:, 0:3] * (1.0 / 255.0)
    vertices["color"][:, 3] = [p.alpha for p in particles]

    state.bind_vao(state.vao_particle)
    state.bind_vbo(state.vbo_particle)
    GL.glBufferData(GL.GL_ARRAY_BUFFER, vertices.nbytes, vertices.view(np.uint8),
                    GL.GL_STREAM_DRAW)
    GL.glDrawArrays(GL.GL_POINTS, 0, count)
    gl3_draw.stats.num_3d_draws += 1
    gl3_draw.stats.num_buffer_vertex_data += 1

    GL.glDisable(GL.GL_BLEND)
    GL.glDepthMask(GL.GL_TRUE)
    GL.glDisable(GL.GL_PROGRAM_POINT_SIZE)


def _draw_entity(entity: Any) -> None:
    if entity.flags & shared.RF_BEAM:
        draw_beam(entity)
        return
    entity_model = entity.model
    if entity_model is None:
        draw_null_model(entity)
    elif entity_model.type == ref_shared.ModelType.ALIAS:
        gl3_mesh.draw_alias_model(entity)
    elif entity_model.type == ref_shared.ModelType.BRUSH:
        gl3_surf.draw_brush_model(entity, entity_model)
    elif entity_model.type == ref_shared.ModelType.SPRITE:
        draw_sprite_model(entity, entity_model)
    else:
        clientserver.error(shared.ERR_DROP, "Bad modeltype")


def draw_entities() -> None:
    """The solid entities, then the translucent ones (unsorted), then the
    models' shadows."""
    if not cvars.r_drawentities.value:
        return
    gl3_mesh.reset_shadow_alias_models()
    entities = view.refdef.entities[:view.refdef.num_entities]
    for entity in entities:
        if not entity.flags & shared.RF_TRANSLUCENT:
            _draw_entity(entity)
    batch.draw()  # the solid ones first

    GL.glDepthMask(GL.GL_FALSE)
    for entity in entities:
        if entity.flags & shared.RF_TRANSLUCENT:
            _draw_entity(entity)
    batch.draw()  # the entities before their shadows

    GL.glDepthMask(GL.GL_FALSE)
    gl3_mesh.draw_alias_shadows()
    GL.glDepthMask(GL.GL_TRUE)


def _other_cluster(point: np.ndarray) -> None:
    """The point's cluster as the second, when it's in a different one that
    isn't solid."""
    leaf = files_models.point_in_leaf(point, view.world_model.nodes[0])
    if not leaf.contents & shared.CONTENTS_SOLID and leaf.cluster != view.cluster2:
        view.cluster2 = leaf.cluster


def setup_frame() -> None:
    """The view's vectors and PVS clusters, and the frame's counts; clears
    the view of a refdef without a world (the player menu's model)."""
    refdef = view.refdef
    view.frame_count += 1
    view.origin[:] = refdef.vieworg
    shared_c.AngleVectors(refdef.viewangles, view.forward, view.right, view.up)

    if not refdef.rdflags & shared.RDF_NOWORLDMODEL:
        if view.world_model is None:
            clientserver.error(shared.ERR_DROP, "SetupFrame: bad world model")
            return
        view.old_cluster = view.cluster
        view.old_cluster2 = view.cluster2
        leaf = files_models.point_in_leaf(view.origin, view.world_model.nodes[0])
        view.cluster = view.cluster2 = leaf.cluster
        # also the cluster a little below (in the open) or above, so that
        # crossing solid water doesn't draw wrong
        point = view.origin.copy()
        point[2] += -16 if not leaf.contents else 16
        _other_cluster(point)

    view.blend[:] = refdef.blend[:4]
    view.brush_polys = 0
    view.alias_polys = 0

    if refdef.rdflags & shared.RDF_NOWORLDMODEL:
        GL.glEnable(GL.GL_SCISSOR_TEST)
        GL.glClearColor(0.3, 0.3, 0.3, 1)
        GL.glScissor(refdef.x, vid.height - refdef.height - refdef.y, refdef.width, refdef.height)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        reset_clear_color()
        GL.glDisable(GL.GL_SCISSOR_TEST)


def set_gl_2d() -> None:
    """Drawing in 2D: the whole window, in its pixels."""
    GL.glViewport(0, 0, vid.width, vid.height)
    matrix = hmm.orthographic(0, vid.width, vid.height, 0, -99999, 99999)
    state.uni_2d[local.UNI_2D_TRANSFORM:local.UNI_2D_TRANSFORM + 16] = matrix.flatten()
    gl3_shaders.update_ubo_2d()
    GL.glDisable(GL.GL_DEPTH_TEST)
    GL.glDisable(GL.GL_CULL_FACE)
    GL.glDisable(GL.GL_BLEND)


def perspective(fov_y: float) -> np.ndarray:
    """The projection: glFrustum's matrix, with the old gl backend's
    left/right/top/bottom (not quite gluPerspective's)."""
    z_near = max(cvars.gl_znear.value, 0.1)
    z_far = 8192.0 if cvars.r_farsee.value else 4096.0
    aspect = float(view.refdef.width) / view.refdef.height
    top = z_near * math.tan(fov_y * math.pi / 360.0)
    right = top * aspect
    bottom = -top
    left = -right
    a = (right + left) / (right - left)
    b = (top + bottom) / (top - bottom)
    c = -(z_far + z_near) / (z_far - z_near)
    d = -(2.0 * z_far * z_near) / (z_far - z_near)
    return np.array([  # by columns
        [(2.0 * z_near) / (right - left), 0, 0, 0],
        [0, (2.0 * z_near) / (top - bottom), 0, 0],
        [a, b, c, -1.0],
        [0, 0, d, 0],
    ], dtype=np.float32)


def _bind_post_process_fbo(width: int, height: int) -> None:
    """Draws to the framebuffer object, (re)made at the view's size."""
    GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, state.fbo)
    state.fbo_bound = True
    if state.fbo_texture == 0:
        state.fbo_width = -1  # the storage is made below
        state.fbo_texture = GL.glGenTextures(1)
    if state.fbo_renderbuffer == 0:
        state.fbo_width = -1
        state.fbo_renderbuffer = GL.glGenRenderbuffers(1)

    if state.fbo_width != width or state.fbo_height != height:
        state.fbo_width = width
        state.fbo_height = height
        gl3_image.bind(state.fbo_texture)
        GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGB, width, height, 0, GL.GL_RGB,
                        GL.GL_UNSIGNED_BYTE, None)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
        gl3_image.bind(0)
        GL.glFramebufferTexture2D(GL.GL_FRAMEBUFFER, GL.GL_COLOR_ATTACHMENT0, GL.GL_TEXTURE_2D,
                                  state.fbo_texture, 0)
        # its depth and stencil buffer
        GL.glBindRenderbuffer(GL.GL_RENDERBUFFER, state.fbo_renderbuffer)
        GL.glRenderbufferStorage(GL.GL_RENDERBUFFER, GL.GL_DEPTH24_STENCIL8, width, height)
        GL.glBindRenderbuffer(GL.GL_RENDERBUFFER, 0)
        GL.glFramebufferRenderbuffer(GL.GL_FRAMEBUFFER, GL.GL_DEPTH_STENCIL_ATTACHMENT,
                                     GL.GL_RENDERBUFFER, state.fbo_renderbuffer)
        status = GL.glCheckFramebufferStatus(GL.GL_FRAMEBUFFER)
        if status != GL.GL_FRAMEBUFFER_COMPLETE:
            clientserver.printf(
                f"GL3 SetupGL(): WARNING: FBO is not complete, status = 0x{status:x}\n")
            state.fbo_width = -1  # to try again next frame
            state.fbo_bound = False
            GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, 0)
    clear()


def setup_gl() -> None:
    """The viewport (or the framebuffer object, under water), the projection
    and view matrices, and the 3D state."""
    refdef = view.refdef
    x = math.floor(refdef.x * vid.width / float(vid.width))
    x2 = math.ceil((refdef.x + refdef.width) * vid.width / float(vid.width))
    y = math.floor(vid.height - refdef.y * vid.height / float(vid.height))
    y2 = math.ceil(vid.height - (refdef.y + refdef.height) * vid.height / float(vid.height))
    w = x2 - x
    h = y - y2

    # the framebuffer object only for the world under water (it costs on
    # some systems; not for the player menu's model)
    if (cvars.gl3_usefbo.value and state.fbo != 0
            and refdef.rdflags & (shared.RDF_NOWORLDMODEL | shared.RDF_UNDERWATER)
            == shared.RDF_UNDERWATER):
        _bind_post_process_fbo(w, h)
        GL.glViewport(0, 0, w, h)  # it's put at the view's place when drawn
    else:
        GL.glViewport(x, y2, w, h)

    state.projection_matrix = perspective(refdef.fov_y)
    GL.glCullFace(GL.GL_FRONT)

    # the view: z up, turned by the view's angles, moved to its origin
    view_matrix = np.array([  # by columns
        [0, 0, -1, 0],
        [-1, 0, 0, 0],
        [0, 1, 0, 0],
        [0, 0, 0, 1],
    ], dtype=np.float32)
    angles = refdef.viewangles
    view_matrix = hmm.multiply(view_matrix, rotation_xyz(-angles[2], -angles[0], -angles[1]))
    origin = refdef.vieworg
    view_matrix = hmm.multiply(view_matrix,
                               hmm.translate(hmm.vec3(-origin[0], -origin[1], -origin[2])))
    state.view_matrix = view_matrix

    # one matrix for the projection and view, one multiplication less in
    # the shaders
    uni_3d = state.uni_3d
    uni_3d[local.UNI_3D_PROJECTION_VIEW:local.UNI_3D_PROJECTION_VIEW + 16] = \
        hmm.multiply(state.projection_matrix, view_matrix).flatten()
    uni_3d[local.UNI_3D_MODEL:local.UNI_3D_MODEL + 16] = local.IDENTITY.flatten()
    uni_3d[local.UNI_3D_TIME] = refdef.time
    gl3_shaders.update_ubo_3d()

    if cvars.r_cull.value:
        GL.glEnable(GL.GL_CULL_FACE)
    else:
        GL.glDisable(GL.GL_CULL_FACE)
    GL.glEnable(GL.GL_DEPTH_TEST)


def render_view(refdef: Any) -> None:
    if cvars.r_norefresh.value:
        return
    view.refdef = copy.copy(refdef)
    if view.world_model is None and not view.refdef.rdflags & shared.RDF_NOWORLDMODEL:
        clientserver.error(shared.ERR_DROP, "R_RenderView: NULL worldmodel")
    r_speeds = cvars.r_speeds.value
    if r_speeds:
        view.brush_polys = 0
        view.alias_polys = 0

    gl3_light.push_dlights()
    if cvars.gl_finish.value:
        GL.glFinish()
    setup_frame()
    files_surf.set_frustum(view.up, view.forward, view.right, view.origin,
                           view.refdef.fov_x, view.refdef.fov_y, view.frustum)
    setup_gl()
    gl3_surf.mark_leaves()  # here, so that it's known whether the view is in water
    gl3_surf.draw_world()
    draw_entities()
    draw_particles()
    gl3_surf.draw_alpha_surfaces()
    batch.draw()  # what is still batched
    # the flash (the C's R_Flash) is drawn by render_frame

    if r_speeds:
        clientserver.printf(f"{view.brush_polys:4} wpoly {view.alias_polys:4} epoly "
                            f"{gl3_surf.c_visible_textures} tex "
                            f"{gl3_surf.c_visible_lightmaps} lmaps\n")


def set_light_level() -> None:
    """r_lightlevel, for the server: the brightest of the light at the
    view (as the software renderer's mono value)."""
    if view.refdef.rdflags & shared.RDF_NOWORLDMODEL:
        return
    light = _vector()
    light[:] = gl3_light.light_point(None, view.refdef.vieworg)
    if light[0] > light[1]:
        brightest = light[0] if light[0] > light[2] else light[2]
    else:
        brightest = light[1] if light[1] > light[2] else light[2]
    cvars.r_lightlevel.value = 150 * brightest


def render_frame(refdef: Any) -> None:
    # batched 2D first, to keep the order (the player menu's model)
    gl3_draw.flush_batch()
    render_view(refdef)
    set_light_level()
    used_fbo = state.fbo_bound
    if used_fbo:
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, 0)  # the default framebuffer again
        state.fbo_bound = False
    set_gl_2d()

    refdef = view.refdef
    x = (vid.width - refdef.width) // 2
    y = (vid.height - refdef.height) // 2
    if used_fbo:
        gl3_draw.draw_frame_buffer_object(x, y, refdef.width, refdef.height, state.fbo_texture,
                                          view.blend)
    elif view.blend[3] != 0.0:
        gl3_draw.draw_flash(view.blend, x, y, refdef.width, refdef.height)


def clear() -> None:
    """Clears the depth buffer (the colour too with r_clear, the stencil for
    the shadows), and sets the depth range."""
    flags = GL.GL_DEPTH_BUFFER_BIT
    if cvars.r_clear.value:
        flags |= GL.GL_COLOR_BUFFER_BIT
    if cvars.r_shadows.value and config.stencil:
        GL.glClearStencil(1)
        flags |= GL.GL_STENCIL_BUFFER_BIT
    GL.glClear(flags)

    view.depth_min = 0
    view.depth_max = 1
    GL.glDepthFunc(GL.GL_LEQUAL)
    GL.glDepthRange(view.depth_min, view.depth_max)
    if cvars.gl_zfix.value:
        if view.depth_max > view.depth_min:
            GL.glPolygonOffset(0.05, 1)
        else:
            GL.glPolygonOffset(-0.05, -1)


def begin_frame(camera_separation: float) -> None:
    """What the changed cvars change, then 2D and a clear screen."""
    vid_gamma, intensity, intensity_2d = (cvars.vid_gamma, cvars.gl3_intensity,
                                          cvars.gl3_intensity_2d)
    if vid_gamma.modified or intensity.modified or intensity_2d.modified:
        vid_gamma.modified = intensity.modified = intensity_2d.modified = False
        state.uni_common[local.UNI_COMMON_GAMMA] = 1.0 / vid_gamma.value
        state.uni_common[local.UNI_COMMON_INTENSITY] = intensity.value
        state.uni_common[local.UNI_COMMON_INTENSITY_2D] = intensity_2d.value
        gl3_shaders.update_ubo_common()

    # any positive overbright bits
    overbright = cvars.gl3_overbrightbits
    if overbright.modified:
        overbright.modified = False
        if overbright.value < 0.0:
            ri.Cvar_Set("gl3_overbrightbits", "0")
        state.uni_3d[local.UNI_3D_OVERBRIGHT_BITS] = \
            1.0 if overbright.value <= 0.0 else overbright.value
        gl3_shaders.update_ubo_3d()

    fade = cvars.gl3_particle_fade_factor
    if fade.modified:
        fade.modified = False
        state.uni_3d[local.UNI_3D_PARTICLE_FADE_FACTOR] = fade.value
        gl3_shaders.update_ubo_3d()

    if cvars.gl3_particle_square.modified or cvars.gl3_colorlight.modified:
        cvars.gl3_particle_square.modified = False
        cvars.gl3_colorlight.modified = False
        gl3_shaders.recreate_shaders()

    set_gl_2d()

    draw_buffer = cvars.gl_drawbuffer
    if draw_buffer.modified:
        draw_buffer.modified = False
        front = shared_c.Q_stricmp(draw_buffer.string, "GL_FRONT") == 0
        GL.glDrawBuffer(GL.GL_FRONT if front else GL.GL_BACK)

    filtering = (cvars.gl_texturemode, cvars.r_anisotropic, cvars.r_nolerp_list,
                 cvars.r_lerp_list, cvars.r_2d_unfiltered, cvars.r_videos_unfiltered)
    if (cvars.gl_texturemode.modified or (config.anisotropic and cvars.r_anisotropic.modified)
            or any(cvar.modified for cvar in filtering[2:])):
        gl3_image.texture_mode(cvars.gl_texturemode.string)
        for cvar in filtering:
            cvar.modified = False

    if cvars.r_vsync.modified:
        cvars.r_vsync.modified = False
        gl3_sdl.set_vsync()

    clear()


def set_palette(palette: Any) -> None:
    """The palette for the raw (cinematic) pictures: the given one, or the
    game's for None; and a black screen."""
    rgba = raw_palette.view(np.uint8).reshape(256, 4)
    if palette is not None:
        rgba[:, :3] = np.frombuffer(bytes(palette[:768]), dtype=np.uint8).reshape(256, 3)
    else:
        rgba[:, :3] = np.array(gl3_draw.palette, dtype=np.uint8)[:, :3]
    rgba[:, 3] = 0xFF
    GL.glClearColor(0, 0, 0, 0)
    GL.glClear(GL.GL_COLOR_BUFFER_BIT)
    reset_clear_color()


def end_world_renderpass() -> bool:
    return True


def get_ref_api(imports: Any) -> renderer.Renderer:
    global ri
    ri = imports
    # the client is told the renderer uses the new restart API
    ri.Vid_RequestRestart(ref.RestartKind.NO)
    return renderer.Renderer(
        init=init,
        shutdown=shutdown,
        prepare_for_window=gl3_sdl.prepare_for_window,
        init_context=gl3_sdl.init_context,
        get_drawable_size=gl3_sdl.context.drawable_size,
        shutdown_context=gl3_sdl.context.shutdown,
        is_vsync_active=gl3_sdl.context.is_vsync_active,
        begin_registration=gl3_model.GL3_BeginRegistration,
        register_model=gl3_model.GL3_RegisterModel,
        register_skin=gl3_image.register_skin,
        set_sky=gl3_warp.set_sky,
        end_registration=gl3_model.GL3_EndRegistration,
        render_frame=render_frame,
        find_pic=gl3_draw.find_pic,
        pic_size=gl3_draw.pic_size,
        draw_pic_scaled=gl3_draw.draw_pic_scaled,
        draw_pic_scaled_col=gl3_draw.draw_pic_scaled_col,
        draw_stretch_pic=gl3_draw.draw_stretch_pic,
        draw_char_scaled=gl3_draw.draw_char_scaled,
        draw_tile_clear=gl3_draw.draw_tile_clear,
        draw_fill=gl3_draw.draw_fill,
        draw_fade_screen=gl3_draw.draw_fade_screen,
        draw_stretch_raw=gl3_draw.draw_stretch_raw,
        set_palette=set_palette,
        begin_frame=begin_frame,
        end_world_renderpass=end_world_renderpass,
        end_frame=gl3_draw.end_frame,
    )
