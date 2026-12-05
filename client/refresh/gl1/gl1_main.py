"""The gl1 renderer's set-up and the frame (Yamagi's gl1_main.c): its cvars,
the video mode and the extensions, the stereo modes, the view's matrices,
the entities, beams, sprites, particles and the flash, and the entry
points the client calls.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any

import numpy as np
import OpenGL.GL as GL

from client import ref
from client.refresh import ref_shared, renderer
from client.refresh.files import models as files_models
from client.refresh.files import pcx as files_pcx
from client.refresh.files import surf as files_surf
from client.refresh.gl1 import (
    gl1_buffer,
    gl1_draw,
    gl1_image,
    gl1_light,
    gl1_lightmap,
    gl1_mesh,
    gl1_misc,
    gl1_model,
    gl1_scrap,
    gl1_sdl,
    gl1_surf,
    gl1_warp,
    qgl,
)
from common import clientserver
from common.header import common as common_h
from common.header import shared
from common.shared import shared as shared_c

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


@dataclass(slots=True)
class Gl1Cvars:
    """The renderer's cvars (made by register_cvars), by their names."""

    hand: Any = None
    r_gunfov: Any = None
    r_farsee: Any = None
    r_norefresh: Any = None
    r_fullbright: Any = None
    r_drawentities: Any = None
    r_drawworld: Any = None
    r_novis: Any = None
    r_lerpmodels: Any = None
    r_speeds: Any = None
    r_lightlevel: Any = None
    gl1_overbrightbits: Any = None
    gl1_particle_min_size: Any = None
    gl1_particle_max_size: Any = None
    gl1_particle_size: Any = None
    gl1_particle_att_a: Any = None
    gl1_particle_att_b: Any = None
    gl1_particle_att_c: Any = None
    gl1_particle_square: Any = None
    r_modulate: Any = None
    r_mode: Any = None
    r_lightmap: Any = None
    r_shadows: Any = None
    gl1_stencilshadow: Any = None
    gl1_dynamic: Any = None
    gl_nobind: Any = None
    gl1_round_down: Any = None
    gl1_picmip: Any = None
    gl_showtris: Any = None
    gl_showbbox: Any = None
    gl1_ztrick: Any = None
    gl_zfix: Any = None
    gl_finish: Any = None
    r_clear: Any = None
    r_cull: Any = None
    gl_polyblend: Any = None
    gl1_flashblend: Any = None
    r_fixsurfsky: Any = None
    gl_znear: Any = None
    gl1_minlight: Any = None
    gl_texturemode: Any = None
    gl1_texturealphamode: Any = None
    gl1_texturesolidmode: Any = None
    r_anisotropic: Any = None
    r_lockpvs: Any = None
    r_palettedtextures: Any = None
    gl1_pointparameters: Any = None
    gl1_multitexture: Any = None
    gl1_tilerendering: Any = None
    gl_drawbuffer: Any = None
    r_vsync: Any = None
    gl1_saturatelighting: Any = None
    vid_fullscreen: Any = None
    vid_gamma: Any = None
    r_customwidth: Any = None
    r_customheight: Any = None
    r_msaa_samples: Any = None
    r_retexturing: Any = None
    r_validation: Any = None
    r_scale8bittextures: Any = None
    r_nolerp_list: Any = None
    r_lerp_list: Any = None
    r_2d_unfiltered: Any = None
    r_videos_unfiltered: Any = None
    gl1_stereo: Any = None
    gl1_stereo_separation: Any = None
    gl1_stereo_anaglyph_colors: Any = None
    gl1_stereo_convergence: Any = None
    gl1_waterwarp: Any = None


_ARCHIVE = shared.CVAR_ARCHIVE
# (the field, the cvar's name, its default, its flags)
_CVARS = (
    ("hand", "hand", "0", shared.CVAR_USERINFO | _ARCHIVE),
    ("r_gunfov", "r_gunfov", "80", _ARCHIVE),
    ("r_farsee", "r_farsee", "0", shared.CVAR_LATCH | _ARCHIVE),
    ("r_norefresh", "r_norefresh", "0", 0),
    ("r_fullbright", "r_fullbright", "0", 0),
    ("r_drawentities", "r_drawentities", "1", 0),
    ("r_drawworld", "r_drawworld", "1", 0),
    ("r_novis", "r_novis", "0", 0),
    ("r_lerpmodels", "r_lerpmodels", "1", 0),
    ("r_speeds", "r_speeds", "0", 0),
    ("r_lightlevel", "r_lightlevel", "0", 0),
    ("gl1_overbrightbits", "gl1_overbrightbits", "0", _ARCHIVE),
    ("gl1_particle_min_size", "gl1_particle_min_size", "2", _ARCHIVE),
    ("gl1_particle_max_size", "gl1_particle_max_size", "40", _ARCHIVE),
    ("gl1_particle_size", "gl1_particle_size", "40", _ARCHIVE),
    ("gl1_particle_att_a", "gl1_particle_att_a", "0.01", _ARCHIVE),
    ("gl1_particle_att_b", "gl1_particle_att_b", "0.0", _ARCHIVE),
    ("gl1_particle_att_c", "gl1_particle_att_c", "0.01", _ARCHIVE),
    ("gl1_particle_square", "gl1_particle_square", "0", _ARCHIVE),
    ("r_modulate", "r_modulate", "1", _ARCHIVE),
    ("r_mode", "r_mode", "4", _ARCHIVE),
    ("r_lightmap", "r_lightmap", "0", 0),
    ("r_shadows", "r_shadows", "0", _ARCHIVE),
    ("gl1_stencilshadow", "gl1_stencilshadow", "0", _ARCHIVE),
    ("gl1_dynamic", "gl1_dynamic", "1", 0),
    ("gl_nobind", "gl_nobind", "0", 0),
    ("gl1_round_down", "gl1_round_down", "1", 0),
    ("gl1_picmip", "gl1_picmip", "0", 0),
    ("gl_showtris", "gl_showtris", "0", 0),
    ("gl_showbbox", "gl_showbbox", "0", 0),
    ("gl1_ztrick", "gl1_ztrick", "0", 0),
    ("gl_zfix", "gl_zfix", "0", 0),
    ("gl_finish", "gl_finish", "0", _ARCHIVE),
    ("r_clear", "r_clear", "0", 0),
    ("r_cull", "r_cull", "1", 0),
    ("gl_polyblend", "gl_polyblend", "1", 0),
    ("gl1_flashblend", "gl1_flashblend", "0", 0),
    ("r_fixsurfsky", "r_fixsurfsky", "0", _ARCHIVE),
    ("gl_znear", "gl_znear", "4", _ARCHIVE),
    ("gl1_minlight", "gl1_minlight", "0", _ARCHIVE),
    ("gl_texturemode", "gl_texturemode", "GL_LINEAR_MIPMAP_NEAREST", _ARCHIVE),
    ("gl1_texturealphamode", "gl1_texturealphamode", "default", _ARCHIVE),
    ("gl1_texturesolidmode", "gl1_texturesolidmode", "default", _ARCHIVE),
    ("r_anisotropic", "r_anisotropic", "0", _ARCHIVE),
    ("r_lockpvs", "r_lockpvs", "0", 0),
    ("r_palettedtextures", "r_palettedtextures", "0", _ARCHIVE),
    ("gl1_pointparameters", "gl1_pointparameters", "1", _ARCHIVE),  # GLES: 0
    ("gl1_multitexture", "gl1_multitexture", "1", _ARCHIVE),
    ("gl1_tilerendering", "gl1_tilerendering", "0", _ARCHIVE),
    ("gl_drawbuffer", "gl_drawbuffer", "GL_BACK", 0),
    ("r_vsync", "r_vsync", "1", _ARCHIVE),
    ("gl1_saturatelighting", "gl1_saturatelighting", "0", 0),
    ("vid_fullscreen", "vid_fullscreen", "0", _ARCHIVE),
    ("vid_gamma", "vid_gamma", "1.2", _ARCHIVE),
    ("r_customwidth", "r_customwidth", "1024", _ARCHIVE),
    ("r_customheight", "r_customheight", "768", _ARCHIVE),
    ("r_msaa_samples", "r_msaa_samples", "0", _ARCHIVE),
    ("r_retexturing", "r_retexturing", "1", _ARCHIVE),
    ("r_validation", "r_validation", "0", _ARCHIVE),
    ("r_scale8bittextures", "r_scale8bittextures", "0", _ARCHIVE),
    # the characters and crosshairs aren't filtered
    ("r_nolerp_list", "r_nolerp_list",
     "pics/conchars.pcx pics/ch1.pcx pics/ch2.pcx pics/ch3.pcx", _ARCHIVE),
    # always filtered, even with r_2D_unfiltered or an unfiltered texture mode
    ("r_lerp_list", "r_lerp_list", "", _ARCHIVE),
    ("r_2d_unfiltered", "r_2D_unfiltered", "0", _ARCHIVE),  # no 2D is filtered
    ("r_videos_unfiltered", "r_videos_unfiltered", "0", _ARCHIVE),
    ("gl1_stereo", "gl1_stereo", "0", _ARCHIVE),
    ("gl1_stereo_separation", "gl1_stereo_separation", "-0.4", _ARCHIVE),
    ("gl1_stereo_anaglyph_colors", "gl1_stereo_anaglyph_colors", "rc", _ARCHIVE),
    ("gl1_stereo_convergence", "gl1_stereo_convergence", "1", _ARCHIVE),
    ("gl1_waterwarp", "gl1_waterwarp", "1.0", _ARCHIVE),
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
    world_matrix: np.ndarray = field(default_factory=lambda: np.zeros(16, dtype=np.float32))
    # the view's PVS clusters (two, when the view is near water), and last frame's
    cluster: int = -1
    cluster2: int = -1
    old_cluster: int = -1
    old_cluster2: int = -1
    vis_frame_count: int = 0  # bumped when the PVS changes
    frame_count: int = 0  # for the dynamic lights' marks
    depth_min: float = 0.0
    depth_max: float = 0.0
    ztrick_frame: int = 0  # gl1_ztrick's: odd and even frames use half the depth each
    blend: np.ndarray = field(default_factory=lambda: np.zeros(4, dtype=np.float32))  # flash
    brush_polys: int = 0  # r_speeds
    alias_polys: int = 0


ri: Any = ref.RefImport()  # the client's imports (get_ref_api's)
vid = VideoSize()
config = Config()
state = State()
cvars = Gl1Cvars()
view = View()
raw_palette = [0] * 256  # set_palette's, packed RGBA


def register_cvars() -> None:
    """The cvars and the commands."""
    for name, cvar_name, default, flags in _CVARS:
        setattr(cvars, name, ri.Cvar_Get(cvar_name, default, flags))
    ri.Cmd_AddCommand("imagelist", gl1_image.image_list_command)
    ri.Cmd_AddCommand("screenshot", gl1_misc.screenshot)
    ri.Cmd_AddCommand("modellist", gl1_model.Mod_Modellist_f)
    ri.Cmd_AddCommand("gl_strings", strings_command)


def strings_command() -> None:
    """gl_strings"""
    gl1_misc.print_strings(True)


def rotate_for_entity(entity: Any) -> None:
    """The modelview matrix moved to the entity and turned by its angles."""
    GL.glTranslatef(entity.origin[0], entity.origin[1], entity.origin[2])
    GL.glRotatef(entity.angles[1], 0, 0, 1)
    GL.glRotatef(-entity.angles[0], 0, 1, 0)
    GL.glRotatef(-entity.angles[2], 1, 0, 0)


def _draw_arrays(mode: int, count: int, vertices: np.ndarray, size: int = 3,
                 vertex_type: int = GL.GL_FLOAT, tex_coords: np.ndarray | None = None,
                 colors: np.ndarray | None = None) -> None:
    """Draws from client-side arrays, enabled only for the draw."""
    arrays = [GL.GL_VERTEX_ARRAY]
    GL.glEnableClientState(GL.GL_VERTEX_ARRAY)
    GL.glVertexPointer(size, vertex_type, 0, vertices)
    if tex_coords is not None:
        arrays.append(GL.GL_TEXTURE_COORD_ARRAY)
        GL.glEnableClientState(GL.GL_TEXTURE_COORD_ARRAY)
        GL.glTexCoordPointer(2, GL.GL_FLOAT, 0, tex_coords)
    if colors is not None:
        arrays.append(GL.GL_COLOR_ARRAY)
        GL.glEnableClientState(GL.GL_COLOR_ARRAY)
        GL.glColorPointer(4, GL.GL_UNSIGNED_BYTE, 0, colors)
    GL.glDrawArrays(mode, 0, count)
    for array in arrays:
        GL.glDisableClientState(array)


_SPRITE_TEX_COORDS = np.array([0, 1, 0, 0, 1, 0, 1, 1], dtype=np.float32)


def draw_sprite_model(entity: Any, sprite_model: Any) -> None:
    """A sprite: its frame's quad, facing the view (never culled: it's one
    polygon without a surface cache)."""
    gl1_image.enable_multitexture(False)
    sprite = sprite_model.extra_data
    entity.frame %= sprite.num_frames
    frame = sprite.frames[entity.frame]
    up, right = view.up, view.right

    alpha = entity.alpha if entity.flags & shared.RF_TRANSLUCENT else 1.0
    if alpha != 1.0:
        GL.glEnable(GL.GL_BLEND)
    GL.glColor4f(1, 1, 1, alpha)
    skin = sprite_model.skins[entity.frame] or gl1_misc.notexture
    gl1_image.bind(skin.texnum)
    gl1_image.tex_env(GL.GL_MODULATE)
    if alpha == 1.0:
        GL.glEnable(GL.GL_ALPHA_TEST)
    else:
        GL.glDisable(GL.GL_ALPHA_TEST)

    points = np.zeros((4, 3), dtype=np.float32)
    corners = ((-frame.origin_y, -frame.origin_x),
               (frame.height - frame.origin_y, -frame.origin_x),
               (frame.height - frame.origin_y, frame.width - frame.origin_x),
               (-frame.origin_y, frame.width - frame.origin_x))
    for point, (along_up, along_right) in zip(points, corners, strict=True):
        shared_c.VectorMA(entity.origin, along_up, up, point)
        shared_c.VectorMA(point, along_right, right, point)
    _draw_arrays(GL.GL_TRIANGLE_FAN, 4, points, tex_coords=_SPRITE_TEX_COORDS)

    GL.glDisable(GL.GL_ALPHA_TEST)
    gl1_image.tex_env(GL.GL_REPLACE)
    if alpha != 1.0:
        GL.glDisable(GL.GL_BLEND)
    GL.glColor4f(1, 1, 1, 1)


# the null model: a double pyramid, as two fans
_NULL_RING = [(16 * math.cos(i * math.pi / 2), 16 * math.sin(i * math.pi / 2), 0)
              for i in range(5)]
_NULL_BELOW = np.array([(0, 0, -16), *_NULL_RING], dtype=np.float32)
_NULL_ABOVE = np.array([(0, 0, 16), *reversed(_NULL_RING)], dtype=np.float32)


def draw_null_model(entity: Any) -> None:
    """An entity without a model: a small double pyramid in its light."""
    light = _vector()
    if entity.flags & shared.RF_FULLBRIGHT:
        light[:] = 1.0
    else:
        light[:] = gl1_light.light_point(entity, entity.origin)
    gl1_image.enable_multitexture(False)
    GL.glPushMatrix()
    rotate_for_entity(entity)
    GL.glDisable(GL.GL_TEXTURE_2D)
    GL.glColor4f(light[0], light[1], light[2], 1)
    _draw_arrays(GL.GL_TRIANGLE_FAN, 6, _NULL_BELOW)
    _draw_arrays(GL.GL_TRIANGLE_FAN, 6, _NULL_ABOVE)
    GL.glColor4f(1, 1, 1, 1)
    GL.glPopMatrix()
    GL.glEnable(GL.GL_TEXTURE_2D)


def _draw_entity(entity: Any) -> None:
    if entity.flags & shared.RF_BEAM:
        draw_beam(entity)
        return
    entity_model = entity.model
    if entity_model is None:
        draw_null_model(entity)
    elif entity_model.type == ref_shared.ModelType.ALIAS:
        gl1_mesh.draw_alias_model(entity, entity_model)
    elif entity_model.type == ref_shared.ModelType.BRUSH:
        gl1_surf.draw_brush_model(entity, entity_model)
    elif entity_model.type == ref_shared.ModelType.SPRITE:
        draw_sprite_model(entity, entity_model)
    else:
        clientserver.error(shared.ERR_DROP, "Bad modeltype")


def draw_entities() -> None:
    """The solid entities, then the translucent ones (unsorted)."""
    if not cvars.r_drawentities.value:
        return
    entities = view.refdef.entities[:view.refdef.num_entities]
    for entity in entities:
        if not entity.flags & shared.RF_TRANSLUCENT:
            _draw_entity(entity)
    GL.glDepthMask(GL.GL_FALSE)
    for entity in entities:
        if entity.flags & shared.RF_TRANSLUCENT:
            _draw_entity(entity)
    GL.glDepthMask(GL.GL_TRUE)
    gl1_image.enable_multitexture(False)


def _particle_arrays(count: int, particles: Any,
                     color_table: Any) -> tuple[np.ndarray, np.ndarray]:
    """The particles' origins, and their colours (through the gamma table,
    with their alpha) as bytes."""
    origins = np.array([particles[i].origin for i in range(count)],
                       dtype=np.float32).reshape(count, 3)
    table = np.array(color_table, dtype=np.uint8)  # (r, g, b, a) each
    gamma = np.frombuffer(bytes(gl1_image.gamma_table), dtype=np.uint8)
    colors = np.empty((count, 4), dtype=np.uint8)
    indices = np.array([particles[i].color & 0xFF for i in range(count)], dtype=np.intp)
    colors[:, :3] = gamma[table[indices, :3]]
    colors[:, 3] = np.array([particles[i].alpha * 255 for i in range(count)],
                            dtype=np.float32).astype(np.uint8)
    return origins, colors


_PARTICLE_TEX_COORDS = np.array([0.0625, 0.0625, 1.0625, 0.0625, 0.0625, 1.0625],
                                dtype=np.float32)


def draw_particle_triangles(count: int, particles: Any, color_table: Any) -> None:
    """The particles as small textured triangles facing the view (without
    point parameters, or in a split stereo mode)."""
    gl1_image.bind(gl1_misc.particle_texture.texnum)
    GL.glDepthMask(GL.GL_FALSE)  # no z buffering
    GL.glEnable(GL.GL_BLEND)
    gl1_image.tex_env(GL.GL_MODULATE)

    up = _vector()
    right = _vector()
    shared_c.VectorScale(view.up, 1.5, up)
    shared_c.VectorScale(view.right, 1.5, right)
    origins, colors = _particle_arrays(count, particles, color_table)
    # scaled up with the distance, so they don't disappear
    scale = (origins - view.origin) @ view.forward
    scale = np.where(scale < 20, 1.0, 1 + scale * 0.004).astype(np.float32)
    vertices = np.empty((count, 3, 3), dtype=np.float32)
    vertices[:, 0] = origins
    vertices[:, 1] = origins + up[np.newaxis, :] * scale[:, np.newaxis]
    vertices[:, 2] = origins + right[np.newaxis, :] * scale[:, np.newaxis]
    _draw_arrays(GL.GL_TRIANGLES, count * 3, vertices,
                 tex_coords=np.tile(_PARTICLE_TEX_COORDS, count),
                 colors=np.repeat(colors, 3, axis=0))

    GL.glDisable(GL.GL_BLEND)
    GL.glColor4f(1, 1, 1, 1)
    GL.glDepthMask(GL.GL_TRUE)
    gl1_image.tex_env(GL.GL_REPLACE)


def _split_stereo() -> tuple[bool, bool, bool]:
    """(drawing the left eye, split top and bottom, split left and right)."""
    separation = state.camera_separation
    return (separation < 0,
            bool(state.stereo_mode == StereoMode.SPLIT_VERTICAL and separation),
            bool(state.stereo_mode == StereoMode.SPLIT_HORIZONTAL and separation))


def draw_particles() -> None:
    """The particles: as points, with point parameters (sized by the
    window's height against 480), else as triangles."""
    refdef = view.refdef
    count = refdef.num_particles
    if count <= 0:
        return
    _, split_tb, split_lr = _split_stereo()
    if not config.point_parameters or split_tb or split_lr:
        draw_particle_triangles(count, refdef.particles, gl1_image.palette)
        return
    GL.glDepthMask(GL.GL_FALSE)
    GL.glEnable(GL.GL_BLEND)
    GL.glDisable(GL.GL_TEXTURE_2D)
    GL.glPointSize(cvars.gl1_particle_size.value * refdef.height / 480.0)
    origins, colors = _particle_arrays(count, refdef.particles, gl1_image.palette)
    _draw_arrays(GL.GL_POINTS, count, origins, colors=colors)
    GL.glDisable(GL.GL_BLEND)
    GL.glColor4f(1, 1, 1, 1)
    GL.glDepthMask(GL.GL_TRUE)
    GL.glEnable(GL.GL_TEXTURE_2D)


_FLASH_QUAD = np.array([(10, 100, 100), (10, -100, 100), (10, -100, -100), (10, 100, -100)],
                       dtype=np.float32)


def poly_blend() -> None:
    """The flash (the refdef's blend) over the view."""
    if not cvars.gl_polyblend.value or not view.blend[3]:
        return
    GL.glDisable(GL.GL_ALPHA_TEST)
    GL.glEnable(GL.GL_BLEND)
    GL.glDisable(GL.GL_DEPTH_TEST)
    GL.glDisable(GL.GL_TEXTURE_2D)
    GL.glLoadIdentity()
    GL.glRotatef(-90, 1, 0, 0)  # z up
    GL.glRotatef(90, 0, 0, 1)
    blend = view.blend
    GL.glColor4f(blend[0], blend[1], blend[2], blend[3])
    _draw_arrays(GL.GL_TRIANGLE_FAN, 4, _FLASH_QUAD)
    GL.glDisable(GL.GL_BLEND)
    GL.glEnable(GL.GL_TEXTURE_2D)
    GL.glEnable(GL.GL_ALPHA_TEST)
    GL.glColor4f(1, 1, 1, 1)


def reset_clear_color() -> None:
    if config.tile_rendering and not cvars.r_clear.value:
        GL.glClearColor(0, 0, 0, 0.5)
    else:
        GL.glClearColor(1, 0, 0.5, 0.5)


def _other_cluster(point: np.ndarray) -> None:
    """The point's cluster as the second, when it's in a different one that
    isn't solid."""
    leaf = files_models.point_in_leaf(point, view.world_model.nodes[0])
    if not leaf.contents & shared.CONTENTS_SOLID and leaf.cluster != view.cluster2:
        view.cluster2 = leaf.cluster


def setup_frame() -> None:
    """The view's vectors and PVS clusters, the flash and the frame's
    counts; clears the view of a refdef without a world (the player menu's
    model)."""
    refdef = view.refdef
    view.frame_count += 1
    view.origin[:] = refdef.vieworg
    shared_c.AngleVectors(refdef.viewangles, view.forward, view.right, view.up)

    if not refdef.rdflags & shared.RDF_NOWORLDMODEL:
        if view.world_model is None:
            clientserver.error(shared.ERR_DROP, "R_SetupFrame: bad world model")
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

    for i in range(3):
        view.blend[i] = refdef.blend[i] * state.sw_gamma
    view.blend[3] = refdef.blend[3]
    view.brush_polys = 0
    view.alias_polys = 0

    if refdef.rdflags & shared.RDF_NOWORLDMODEL:
        GL.glEnable(GL.GL_SCISSOR_TEST)
        GL.glClearColor(0.3, 0.3, 0.3, 1)
        GL.glScissor(refdef.x, vid.height - refdef.height - refdef.y, refdef.width, refdef.height)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        reset_clear_color()
        GL.glDisable(GL.GL_SCISSOR_TEST)


def set_perspective(fov_y: float) -> None:
    """glFrustum for the field of view (gluPerspective's), wobbling under
    water with gl1_waterwarp, and shifted for the stereo eye."""
    refdef = view.refdef
    z_near = shared.Q_max(cvars.gl_znear.value, 0.1)
    z_far = 8192.0 if cvars.r_farsee.value else 4096.0
    aspect = refdef.width / refdef.height
    y_max = z_near * math.tan(fov_y * math.pi / 360.0)
    x_max = y_max * aspect
    waterwarp = cvars.gl1_waterwarp.value
    if refdef.rdflags & shared.RDF_UNDERWATER and waterwarp:
        warp = math.sin(refdef.time * 1.5) * 0.03 * waterwarp
        y_max *= 1.0 - warp
        x_max *= 1.0 + warp
    y_min = -y_max
    x_min = -x_max
    if state.camera_separation:
        separation = (-cvars.gl1_stereo_convergence.value * (2 * state.camera_separation)
                      / z_near)
        x_min += separation
        x_max += separation
    GL.glFrustum(x_min, x_max, y_min, y_max, z_near, z_far)


def setup_gl() -> None:
    """The viewport (half of it for a split stereo eye), the projection and
    the view's matrix, and the 3D state."""
    refdef = view.refdef
    x = math.floor(refdef.x * vid.width / vid.width)
    x2 = math.ceil((refdef.x + refdef.width) * vid.width / vid.width)
    y = math.floor(vid.height - refdef.y * vid.height / vid.height)
    y2 = math.ceil(vid.height - (refdef.y + refdef.height) * vid.height / vid.height)
    w = x2 - x
    h = y - y2
    left_eye, split_tb, split_lr = _split_stereo()
    if split_lr:
        w = int(w / 2)
        x = int(x / 2) if left_eye else int((x + vid.width) / 2)
    if split_tb:
        h = int(h / 2)
        y2 = int((y2 + vid.height) / 2) if left_eye else int(y2 / 2)
    GL.glViewport(x, y2, w, h)

    GL.glMatrixMode(GL.GL_PROJECTION)
    GL.glLoadIdentity()
    set_perspective(refdef.fov_y)
    GL.glCullFace(GL.GL_FRONT)

    # z up, turned by the view's angles, moved to its origin
    GL.glMatrixMode(GL.GL_MODELVIEW)
    GL.glLoadIdentity()
    GL.glRotatef(-90, 1, 0, 0)
    GL.glRotatef(90, 0, 0, 1)
    angles = refdef.viewangles
    GL.glRotatef(-angles[2], 1, 0, 0)
    GL.glRotatef(-angles[0], 0, 1, 0)
    GL.glRotatef(-angles[1], 0, 0, 1)
    origin = refdef.vieworg
    GL.glTranslatef(-origin[0], -origin[1], -origin[2])
    GL.glGetFloatv(GL.GL_MODELVIEW_MATRIX, view.world_matrix)

    if cvars.r_cull.value:
        GL.glEnable(GL.GL_CULL_FACE)
    else:
        GL.glDisable(GL.GL_CULL_FACE)
    GL.glDisable(GL.GL_BLEND)
    GL.glDisable(GL.GL_ALPHA_TEST)
    GL.glEnable(GL.GL_DEPTH_TEST)


def clear() -> None:
    """Clears what needs it (the stencil for the interleaved stereo modes
    and the shadows) and sets the depth range: with gl1_ztrick, half of it
    each frame in turn, without clearing the depth."""
    flags = 0
    depth_func = GL.GL_LEQUAL
    if cvars.r_clear.value:  # it breaks the stereo modes; the user's choice
        flags |= GL.GL_COLOR_BUFFER_BIT
    # no stencil shadows in the interleaved modes ("wallhack")
    if state.stereo_mode in INTERLEAVED:
        GL.glClearStencil(0)
        flags |= GL.GL_STENCIL_BUFFER_BIT
    elif cvars.r_shadows.value and state.stencil and cvars.gl1_stencilshadow.value:
        GL.glClearStencil(1)
        flags |= GL.GL_STENCIL_BUFFER_BIT

    if cvars.gl1_ztrick.value:
        view.ztrick_frame += 1
        if view.ztrick_frame & 1:
            view.depth_min = 0
            view.depth_max = 0.49999
        else:
            view.depth_min = 1
            view.depth_max = 0.5
            depth_func = GL.GL_GEQUAL
    else:
        flags |= GL.GL_DEPTH_BUFFER_BIT
        view.depth_min = 0
        view.depth_max = 1

    if config.tile_rendering:
        flags |= GL.GL_STENCIL_BUFFER_BIT
        if state.stereo_mode == StereoMode.NONE:
            flags |= GL.GL_COLOR_BUFFER_BIT
    if flags:
        GL.glClear(flags)
    GL.glDepthFunc(depth_func)
    GL.glDepthRange(view.depth_min, view.depth_max)
    if cvars.gl_zfix.value:
        if view.depth_max > view.depth_min:
            GL.glPolygonOffset(0.05, 1)
        else:
            GL.glPolygonOffset(-0.05, -1)


def set_gl_2d() -> None:
    """Drawing in 2D: the window (or the stereo eye's half), in its pixels."""
    left_eye, split_tb, split_lr = _split_stereo()
    x, y, w, h = 0, 0, vid.width, vid.height
    if split_lr:
        w = int(w / 2)
        x = 0 if left_eye else w
    if split_tb:
        h = int(h / 2)
        y = h if left_eye else 0
    GL.glViewport(x, y, w, h)
    GL.glMatrixMode(GL.GL_PROJECTION)
    GL.glLoadIdentity()
    GL.glOrtho(0, vid.width, vid.height, 0, -99999, 99999)
    GL.glMatrixMode(GL.GL_MODELVIEW)
    GL.glLoadIdentity()
    GL.glDisable(GL.GL_DEPTH_TEST)
    GL.glDisable(GL.GL_CULL_FACE)
    GL.glDisable(GL.GL_BLEND)
    GL.glEnable(GL.GL_ALPHA_TEST)
    GL.glColor4f(1, 1, 1, 1)


# the anaglyph colours' letters; a letter's colour (bits: red 4, green 2,
# blue 1) is its count from the end of the list (the C's switch falls
# through the cases below the one it enters)
_ANAGLYPH_LETTERS = "BGCRMY"


def _anaglyph_colors(names: str) -> list[int]:
    """The two eyes' colour bits, right eye first (render_view indexes them
    by whether it draws the left eye), with the bits neither has given to
    both."""
    colors = [0x4, 0x3]
    if len(names) == 2:
        for eye in range(2):
            letter = names[eye].upper()
            if letter in _ANAGLYPH_LETTERS:
                colors[eye] = 6 - _ANAGLYPH_LETTERS.index(letter)
        missing = ~(colors[0] | colors[1]) & 0x3
        colors = [color | missing for color in colors]
    return colors


def _interleave_stencil(left_eye: bool) -> None:
    """The stencil marks every other row, column or both, and the eye draws
    only where its parity is."""
    flip_eyes = True
    client_x = client_y = 0  # the window's client area's offset
    set_gl_2d()
    GL.glEnable(GL.GL_STENCIL_TEST)
    GL.glStencilMask(1)
    GL.glColorMask(GL.GL_FALSE, GL.GL_FALSE, GL.GL_FALSE, GL.GL_FALSE)
    GL.glStencilOp(GL.GL_REPLACE, GL.GL_KEEP, GL.GL_KEEP)
    GL.glStencilFunc(GL.GL_NEVER, 0, 1)
    screen = np.array([0, 0, vid.width, 0, vid.width, vid.height, 0, vid.height],
                      dtype=np.int16)
    _draw_arrays(GL.GL_TRIANGLE_FAN, 4, screen, size=2, vertex_type=GL.GL_SHORT)
    GL.glStencilOp(GL.GL_INVERT, GL.GL_KEEP, GL.GL_KEEP)
    GL.glStencilFunc(GL.GL_NEVER, 1, 1)

    lines = gl1_buffer.buffer
    vertices = lines.vertices
    if state.stereo_mode in (StereoMode.ROW_INTERLEAVED, StereoMode.PIXEL_INTERLEAVED):
        for y in range(0, vid.height + 1, 2):
            end = lines.vertex_end
            vertices[end:end + 4] = (0, y - 0.5, vid.width, y - 0.5)
            lines.vertex_end += 4
        flip_eyes ^= bool(client_y & 1)
    if state.stereo_mode in (StereoMode.COLUMN_INTERLEAVED, StereoMode.PIXEL_INTERLEAVED):
        for x in range(0, vid.width + 1, 2):
            end = lines.vertex_end
            vertices[end:end + 4] = (x - 0.5, 0, x - 0.5, vid.height)
            lines.vertex_end += 4
        flip_eyes ^= bool(client_x & 1)
    _draw_arrays(GL.GL_LINES, lines.vertex_end // 2, vertices, size=2)
    lines.vertex_end = 0

    GL.glStencilMask(0)
    GL.glColorMask(GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE)
    GL.glStencilFunc(GL.GL_EQUAL, int(left_eye) ^ int(flip_eyes), 1)
    GL.glStencilOp(GL.GL_KEEP, GL.GL_KEEP, GL.GL_KEEP)


def _begin_stereo_eye() -> None:
    """The anaglyph eye's colours, or the interleaved eye's stencil."""
    if state.stereo_mode == StereoMode.NONE or not state.camera_separation:
        return
    left_eye = state.camera_separation < 0
    if state.stereo_mode == StereoMode.ANAGLYPH:
        color = _anaglyph_colors(cvars.gl1_stereo_anaglyph_colors.string)[left_eye]
        GL.glColorMask(bool(color & 0x4), bool(color & 0x2), bool(color & 0x1), GL.GL_TRUE)
    elif state.stereo_mode in INTERLEAVED:
        _interleave_stencil(left_eye)


def _end_stereo_eye() -> None:
    if state.stereo_mode == StereoMode.ANAGLYPH:
        GL.glColorMask(GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE, GL.GL_TRUE)
    elif state.stereo_mode in INTERLEAVED:
        GL.glDisable(GL.GL_STENCIL_TEST)


def render_view(refdef: Any) -> None:
    _begin_stereo_eye()
    if cvars.r_norefresh.value:
        return
    view.refdef = refdef.copy()
    if view.world_model is None and not view.refdef.rdflags & shared.RDF_NOWORLDMODEL:
        clientserver.error(shared.ERR_DROP, "R_RenderView: NULL worldmodel")
    r_speeds = cvars.r_speeds.value
    if r_speeds:
        view.brush_polys = 0
        view.alias_polys = 0

    gl1_light.push_dlights()
    if cvars.gl_finish.value:
        GL.glFinish()
    setup_frame()
    files_surf.set_frustum(view.up, view.forward, view.right, view.origin,
                           view.refdef.fov_x, view.refdef.fov_y, view.frustum)
    setup_gl()
    gl1_surf.mark_leaves()  # here, so that it's known whether the view is in water
    gl1_surf.draw_world()
    draw_entities()
    gl1_light.render_dlights()
    draw_particles()
    gl1_surf.draw_alpha_surfaces()
    poly_blend()

    if r_speeds:
        clientserver.printf(f"{view.brush_polys:4d} wpoly {view.alias_polys:4d} epoly "
                            f"{gl1_surf.c_visible_textures} tex "
                            f"{gl1_surf.c_visible_lightmaps} lmaps\n")
    _end_stereo_eye()


def set_light_level() -> None:
    """r_lightlevel, for the server: the brightest of the light at the
    view (as the software renderer's mono value)."""
    if view.refdef.rdflags & shared.RDF_NOWORLDMODEL:
        return
    light = _vector()
    light[:] = gl1_light.light_point(None, view.refdef.vieworg)
    if light[0] > light[1]:
        brightest = light[0] if light[0] > light[2] else light[2]
    else:
        brightest = light[1] if light[1] > light[2] else light[2]
    cvars.r_lightlevel.value = 150 * brightest


def render_frame(refdef: Any) -> None:
    gl1_buffer.buffer.apply()  # the batched 2D first (the player menu's model)
    render_view(refdef)
    set_light_level()
    set_gl_2d()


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

    # The renderer has the size twice: the client's (in the refdef) and
    # vid's. They are the same: the window's size goes to the client, which
    # puts it in the refdef. But with high DPI the drawable can differ from
    # the size asked for, and is known only now that there's a context, so
    # vid takes the drawable's size as the client does. A fullscreen window
    # (vid_fullscreen 2) takes it only for the desktop's mode; otherwise it
    # would scale every mode to the window.
    if gl1_sdl.context.high_dpi_aware:
        if cvars.vid_fullscreen.value != 2 or cvars.r_mode.value == -2:
            width, height = gl1_sdl.context.drawable_size()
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
        clientserver.printf("ref_gl::R_SetMode() - invalid mode\n")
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
        clientserver.printf("ref_gl::R_SetMode() - could not revert to safe mode\n")
        return False
    return True


def _report(cvar_value: float, available: bool) -> bool:
    """Whether an extension is used: when its cvar asks for it and it's
    there ("Okay"; "Failed" if not; "Disabled" without the cvar)."""
    if not cvar_value:
        clientserver.printf("Disabled\n")
        return False
    clientserver.printf("Okay\n" if available else "Failed\n")
    return available


def _probe_extensions() -> None:
    extensions = config.extensions_string
    extension_functions = qgl.extensions

    clientserver.printf(" - Point parameters: ")
    # should exist for all OpenGL 1.4 hardware
    if "GL_ARB_point_parameters" in extensions or "GL_EXT_point_parameters" in extensions:
        found = [gl1_sdl.get_proc_address("glPointParameterf"),
                 gl1_sdl.get_proc_address("glPointParameterfv")]
        if not all(found):
            found = [gl1_sdl.get_proc_address("glPointParameterfARB"),
                     gl1_sdl.get_proc_address("glPointParameterfvARB")]
        if not all(found):
            found = [gl1_sdl.get_proc_address("glPointParameterfEXT"),
                     gl1_sdl.get_proc_address("glPointParameterfvEXT")]
        extension_functions.point_parameterf, extension_functions.point_parameterfv = found
    config.point_parameters = _report(
        cvars.gl1_pointparameters.value,
        bool(extension_functions.point_parameterf and extension_functions.point_parameterfv))

    clientserver.printf(" - Paletted texture: ")
    if "GL_EXT_paletted_texture" in extensions and "GL_EXT_shared_texture_palette" in extensions:
        extension_functions.color_table = gl1_sdl.get_proc_address("glColorTableEXT")
    config.paletted_texture = _report(cvars.r_palettedtextures.value,
                                      bool(extension_functions.color_table))

    clientserver.printf(" - Anisotropic: ")
    if "GL_EXT_texture_filter_anisotropic" in extensions:
        config.anisotropic = True
        config.max_anisotropy = float(GL.glGetFloatv(qgl.GL_MAX_TEXTURE_MAX_ANISOTROPY_EXT))
        clientserver.printf(f"{int(config.max_anisotropy)}x\n")
    else:
        config.anisotropic = False
        config.max_anisotropy = 0.0
        clientserver.printf("Failed\n")

    clientserver.printf(" - Non power of two textures: ")
    config.npot_textures = NPOT_EXTENSION in extensions
    clientserver.printf("Okay\n" if config.npot_textures else "Failed\n")

    clientserver.printf(" - Multitexturing: ")
    if "GL_ARB_multitexture" in extensions:
        found = [gl1_sdl.get_proc_address("glActiveTexture"),
                 gl1_sdl.get_proc_address("glClientActiveTexture")]
        if not all(found):
            found = [gl1_sdl.get_proc_address("glActiveTextureARB"),
                     gl1_sdl.get_proc_address("glClientActiveTextureARB")]
        extension_functions.active_texture, extension_functions.client_active_texture = found
    config.multitexture = _report(
        cvars.gl1_multitexture.value,
        bool(extension_functions.active_texture and extension_functions.client_active_texture))

    # Tile-based rendering (gl1_tilerendering, for embedded and mobile GPUs):
    # copies of the lightmaps, so that one changed in the last frames isn't
    # used (needs multitexturing), and a whole clear each frame.
    clientserver.printf("Optimizations target: ")
    config.tile_rendering = bool(config.multitexture and cvars.gl1_tilerendering.value)
    clientserver.printf("SBC / embedded (TBR)\n" if config.tile_rendering
                        else "Desktop (IMR)\n")


def _version(version_string: str) -> tuple[int, int]:
    """The major and minor version at the start of the GL version (0, 0 if
    it isn't one)."""
    try:
        major, minor = (int(x) for x in version_string.split(" ")[0].split(".")[:2])
    except ValueError:
        return 0, 0
    return major, minor


def init() -> bool:
    global config, state
    shared_c.Swap_Init()
    # The C loads the renderer again for each vid_restart; this module stays
    # loaded, so what the C has zero (or as compiled) when it's loaded is
    # set again here: the halved turbulence table, the texture state (the
    # new context has multitexturing off), the config and the state.
    gl1_warp.turbsin[:] = gl1_warp.load_turbsin()
    for j in range(256):
        gl1_warp.turbsin[j] *= 0.5
    gl1_image.reset_texture_state()
    config = Config()
    state = State()

    clientserver.printf("Refresh: " + REF_VERSION + "\n")
    clientserver.printf("Client: " + common_h.YQ2VERSION + "\n\n")
    gl1_image.palette[:] = files_pcx.load_palette()
    register_cvars()
    qgl.extensions.reset()

    state.prev_mode = 4  # safe
    state.stereo_mode = int(cvars.gl1_stereo.value)
    if not set_mode():
        qgl.extensions.reset()
        clientserver.printf("ref_gl1::RI_Init - could not R_SetMode()\n")
        return False
    ri.Vid_MenuInit()

    config.vendor_string = GL.glGetString(GL.GL_VENDOR).decode("ascii", "ignore")
    config.renderer_string = GL.glGetString(GL.GL_RENDERER).decode("ascii", "ignore")
    config.version_string = GL.glGetString(GL.GL_VERSION).decode("ascii", "ignore")
    config.extensions_string = GL.glGetString(GL.GL_EXTENSIONS).decode("ascii", "ignore")
    config.num_extensions = shared_c.Word_Count(config.extensions_string)
    clientserver.printf("\nOpenGL features:\n")
    gl1_misc.print_strings(False)

    config.major_version, config.minor_version = _version(config.version_string)
    if config.major_version == 1 and config.minor_version < 4:
        qgl.extensions.reset()
        clientserver.printf("Support for OpenGL 1.4 is not available\n")
        return False

    clientserver.printf("\nProbing for OpenGL extensions:\n")
    _probe_extensions()

    reset_clear_color()
    gl1_misc.set_default_state()
    gl1_scrap.scraps.clear()
    gl1_image.init_images()
    gl1_model.Mod_Init()
    gl1_misc.init_particle_texture()
    gl1_draw.init_local()
    gl1_buffer.buffer.reset()
    return True


def shutdown() -> None:
    for command in ("modellist", "screenshot", "imagelist", "gl_strings"):
        ri.Cmd_RemoveCommand(command)
    gl1_lightmap.free_lightmap_buffers()
    gl1_model.Mod_FreeAll()
    gl1_image.shutdown_images()
    gl1_sdl.context.shutdown()
    qgl.extensions.reset()


def begin_frame(camera_separation: float) -> None:
    """The stereo eye, what the changed cvars change, then 2D and a clear
    screen."""
    state.camera_separation = camera_separation
    # a stereo mode needing other buffers needs a vid_restart
    stereo = cvars.gl1_stereo.value
    if state.stereo_mode != stereo:
        if special_buffer(state.stereo_mode) == special_buffer(stereo):
            state.stereo_mode = int(stereo)
        else:
            clientserver.printf("stereo supermode changed, restarting video!\n")
            ri.Cmd_ExecuteText(common_h.EXEC_APPEND, "vid_restart\n")

    if cvars.vid_gamma.modified:
        cvars.vid_gamma.modified = False
        gl1_sdl.update_gamma()

    # overbright bits: 0, 1, 2 or 4
    overbright = cvars.gl1_overbrightbits
    if overbright.modified:
        value = shared.Q_clamp(int(overbright.value), 0, 4)
        if value == 3:
            value = 2
        ri.Cvar_SetValue("gl1_overbrightbits", value)
        overbright.modified = False

    set_gl_2d()

    square = cvars.gl1_particle_square
    if square.modified:
        if config.point_parameters:
            # GL_POINT_SMOOTH isn't in some drivers (Mesa's i915); square
            # points are no problem for Quake II
            if square.value:
                GL.glDisable(GL.GL_POINT_SMOOTH)
            else:
                GL.glEnable(GL.GL_POINT_SMOOTH)
        else:
            # the particles are textured triangles: their texture changes
            gl1_misc.init_particle_texture()
        square.modified = False

    draw_buffer = cvars.gl_drawbuffer
    if draw_buffer.modified:
        draw_buffer.modified = False
        if state.camera_separation == 0 or state.stereo_mode != StereoMode.OPENGL:
            front = shared_c.Q_stricmp(draw_buffer.string, "GL_FRONT") == 0
            GL.glDrawBuffer(GL.GL_FRONT if front else GL.GL_BACK)

    filtering = (cvars.gl_texturemode, cvars.r_anisotropic, cvars.r_nolerp_list,
                 cvars.r_lerp_list, cvars.r_2d_unfiltered, cvars.r_videos_unfiltered)
    if (cvars.gl_texturemode.modified or (config.anisotropic and cvars.r_anisotropic.modified)
            or any(cvar.modified for cvar in filtering[2:])):
        gl1_image.texture_mode(cvars.gl_texturemode.string)
        for cvar in filtering:
            cvar.modified = False
    if cvars.gl1_texturealphamode.modified:
        gl1_image.texture_alpha_mode(cvars.gl1_texturealphamode.string)
        cvars.gl1_texturealphamode.modified = False
    if cvars.gl1_texturesolidmode.modified:
        gl1_image.texture_solid_mode(cvars.gl1_texturesolidmode.string)
        cvars.gl1_texturesolidmode.modified = False
    if cvars.r_vsync.modified:
        cvars.r_vsync.modified = False
        gl1_sdl.set_vsync()

    clear()


def set_palette(palette: Any) -> None:
    """The palette for the raw (cinematic) pictures: the given one (through
    the gamma table), or the game's for None; and a black screen."""
    rgba = np.empty((256, 4), dtype=np.uint8)
    if palette is not None:
        gamma = np.frombuffer(bytes(gl1_image.gamma_table), dtype=np.uint8)
        rgba[:, :3] = gamma[np.frombuffer(bytes(palette[:768]), dtype=np.uint8).reshape(256, 3)]
    else:
        rgba[:, :3] = np.array(gl1_image.palette, dtype=np.uint8)[:, :3]
    rgba[:, 3] = 0xFF
    raw_palette[:] = rgba.view("<u4").ravel().tolist()
    gl1_image.set_texture_palette(raw_palette)
    GL.glClearColor(0, 0, 0, 0)
    GL.glClear(GL.GL_COLOR_BUFFER_BIT)
    reset_clear_color()


def draw_beam(entity: Any) -> None:
    """A beam: a tube from the entity's origin to its old origin, as wide
    as its frame, in its skin's palette colour."""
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

    gl1_image.enable_multitexture(False)
    GL.glDisable(GL.GL_TEXTURE_2D)
    GL.glEnable(GL.GL_BLEND)
    GL.glDepthMask(GL.GL_FALSE)
    color = gl1_image.palette[entity.skinnum & 0xFF]
    gamma = gl1_image.gamma_table
    GL.glColor4ub(gamma[color[0]], gamma[color[1]], gamma[color[2]], int(entity.alpha * 255))

    following = (np.arange(BEAM_SEGMENTS) + 1) % BEAM_SEGMENTS
    vertices = np.stack((starts, ends, starts[following], ends[following]), axis=1)
    _draw_arrays(GL.GL_TRIANGLE_STRIP, BEAM_SEGMENTS * 4, vertices.ravel())

    GL.glEnable(GL.GL_TEXTURE_2D)
    GL.glDisable(GL.GL_BLEND)
    GL.glDepthMask(GL.GL_TRUE)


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
        prepare_for_window=gl1_sdl.prepare_for_window,
        init_context=gl1_sdl.init_context,
        get_drawable_size=gl1_sdl.context.drawable_size,
        shutdown_context=gl1_sdl.context.shutdown,
        is_vsync_active=gl1_sdl.context.is_vsync_active,
        begin_registration=gl1_model.RI_BeginRegistration,
        register_model=gl1_model.RI_RegisterModel,
        register_skin=gl1_image.register_skin,
        set_sky=gl1_warp.set_sky,
        end_registration=gl1_model.RI_EndRegistration,
        render_frame=render_frame,
        find_pic=gl1_draw.find_pic,
        pic_size=gl1_draw.pic_size,
        draw_pic_scaled=gl1_draw.draw_pic_scaled,
        draw_pic_scaled_col=gl1_draw.draw_pic_scaled_col,
        draw_stretch_pic=gl1_draw.draw_stretch_pic,
        draw_char_scaled=gl1_draw.draw_char_scaled,
        draw_tile_clear=gl1_draw.draw_tile_clear,
        draw_fill=gl1_draw.draw_fill,
        draw_fade_screen=gl1_draw.draw_fade_screen,
        draw_stretch_raw=gl1_draw.draw_stretch_raw,
        set_palette=set_palette,
        begin_frame=begin_frame,
        end_world_renderpass=end_world_renderpass,
        end_frame=gl1_sdl.end_frame,
    )
