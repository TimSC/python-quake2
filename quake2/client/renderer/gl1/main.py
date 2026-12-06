"""The gl1 renderer's state and the frame (Yamagi's gl1_main.c): its cvars,
the view's matrices, the flash, and the entry points the client calls.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import OpenGL.GL as GL

from quake2.client import scene
from quake2.client.renderer import gl_context, image_cache, interface, model_cache
from quake2.client.renderer import light as renderer_light
from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer import warp as renderer_warp
from quake2.client.renderer.files import models as files_models
from quake2.client.renderer.files import surf as files_surf
from quake2.client.renderer.gl1 import (
    buffer,
    draw,
    entities,
    image,
    lightmap,
    mesh,
    misc,
    model,
    qgl,
    scrap,
    sdl,
    startup,
    stereo,
)
from quake2.client.renderer.gl1 import light as gl1_light
from quake2.client.renderer.gl1 import surf as gl1_surf
from quake2.client.renderer.gl1 import warp as gl1_warp
from quake2.client.renderer.gl1.state import (
    INTERLEAVED,
    Config,
    State,
    StereoMode,
    VideoSize,
    special_buffer,
    vector,
)
from quake2.engine import printing, protocol
from quake2.engine.protocol import ERR_DROP
from quake2.shared import text, vectors
from quake2.shared.collision import Plane
from quake2.shared.contents import CONTENTS_SOLID
from quake2.shared.effects import RDF_NOWORLDMODEL, RDF_UNDERWATER
from quake2.shared.game_api import CVAR_ARCHIVE, CVAR_LATCH, CVAR_USERINFO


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


_ARCHIVE = CVAR_ARCHIVE
# (the field, the cvar's name, its default, its flags)
_CVARS = (
    ("hand", "hand", "0", CVAR_USERINFO | _ARCHIVE),
    ("r_gunfov", "r_gunfov", "80", _ARCHIVE),
    ("r_farsee", "r_farsee", "0", CVAR_LATCH | _ARCHIVE),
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


@dataclass(slots=True)
class View:
    """The world and the frame being drawn: the refdef, where the view is,
    what is visible from it, and the frame's counts."""

    world_model: Any = None
    refdef: scene.RefDef = field(default_factory=scene.RefDef)
    origin: np.ndarray = field(default_factory=vector)
    forward: np.ndarray = field(default_factory=vector)
    right: np.ndarray = field(default_factory=vector)
    up: np.ndarray = field(default_factory=vector)
    frustum: list[Any] = field(default_factory=lambda: [Plane() for _ in range(4)])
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


class Gl1Renderer(startup.StartUp, sdl.Window, model.Models, image.Images, lightmap.Lightmaps,
                  gl1_surf.Surfaces, gl1_warp.Warps, mesh.MeshDrawing, entities.EntityDrawing,
                  gl1_light.Lighting, draw.Drawing, misc.Misc, stereo.Stereo):
    """The gl1 renderer: its state, and its methods, which each module adds
    as a mixin (the images', the surfaces', the 2D drawing's, ...). One is
    made each time the renderer is loaded (Yamagi loads it as a library, so
    a restart starts from nothing)."""

    def __init__(self, imports: Any) -> None:
        self.ri = imports  # the client's imports (get_ref_api's)
        self.vid = VideoSize()
        self.config = Config()
        self.state = State()
        self.cvars = Gl1Cvars()
        self.view = View()
        self.raw_palette = [0] * 256  # set_palette's, packed RGBA
        self.context = gl_context.GLContext()
        self.extensions = qgl.Extensions()
        self.buffer = buffer.DrawBuffer(self)
        self.draw_chars: Any = None  # the console's characters
        self.notexture: Any = None  # drawn for missing textures
        self.particle_texture: Any = None
        self.scraps = scrap.Scraps()
        self.sky = renderer_warp.SkyBox()
        self.turbsin = gl1_warp.load_turbsin()  # halved by init with gl1's scaled turbulence

        # the textures
        self.images = image_cache.ImageCache(image.Image, image.MAX_GLTEXTURES)
        self.intensity_table = bytearray(256)
        self.gamma_table = bytearray(256)
        self.intensity: Any = None  # gl1_intensity
        self.palette: list[tuple[int, int, int, int]] = [(0, 0, 0, 0)] * 256  # (r, g, b, a)
        self.tex_solid_format = image.SOLID_FORMAT
        self.tex_alpha_format = GL.GL_RGBA
        self.filter_min = GL.GL_LINEAR_MIPMAP_NEAREST
        self.filter_max = GL.GL_LINEAR
        self.texture_env = [-1, -1]  # each unit's, as last set
        self.multitexture_on = False

        # the lights
        self.dlight_frame_count = 0  # the frame the dynamic lights were marked for
        self.lighting = renderer_light.PointLighting()
        # the light being built, before it is stored as bytes (the C's s_blocklights)
        self.blocklights = np.zeros(34 * 34 * 3, dtype=np.float32)
        self.minlight = bytearray(256)  # each light level raised to gl1_minlight

        # the surfaces
        self.c_visible_lightmaps = 0
        self.c_visible_textures = 0
        self.modelorg = np.zeros(3, dtype=np.float32)  # the view, in the model being drawn
        # the translucent surfaces, drawn last, back to front (the walk is front
        # to back: the C prepends to its chain, this appends and is walked reversed)
        self.alpha_surfaces: list[ref_shared.Surface] = []
        self.lightmaps = gl1_surf.LightmapState()
        self.tile_changes = gl1_surf.TileChanges()

        self.models = model_cache.ModelCache(model_cache.ModelHooks(
            find_image=self.find_image,
            notexture=lambda: self.notexture,
            subdivide_surface=gl1_warp.subdivide_surface,
            fix_surface_sky=lambda: bool(self.cvars.r_fixsurfsky.value),
            begin_lightmaps=self.begin_building_lightmaps,
            create_surface_lightmap=self.create_surface_lightmap,
            build_polygon=lightmap.build_polygon_from_surface,
            end_lightmaps=self.end_building_lightmaps,
            load_file=lambda name: self.ri.load_file(name),
            free_file=lambda buf: self.ri.free_file(buf),
            cvar_get=lambda *args: self.ri.cvar_get(*args),
        ))

    def register_cvars(self) -> None:
        """The cvars and the commands."""
        for name, cvar_name, default, flags in _CVARS:
            setattr(self.cvars, name, self.ri.cvar_get(cvar_name, default, flags))
        self.ri.add_command("imagelist", self.image_list_command)
        self.ri.add_command("screenshot", self.screenshot)
        self.ri.add_command("modellist", self.model_list_command)
        self.ri.add_command("gl_strings", self.strings_command)

    def strings_command(self) -> None:
        """gl_strings"""
        self.print_strings(True)

    def poly_blend(self) -> None:
        """The flash (the refdef's blend) over the view."""
        if not self.cvars.gl_polyblend.value or not self.view.blend[3]:
            return
        GL.glDisable(GL.GL_ALPHA_TEST)
        GL.glEnable(GL.GL_BLEND)
        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glDisable(GL.GL_TEXTURE_2D)
        GL.glLoadIdentity()
        GL.glRotatef(-90, 1, 0, 0)  # z up
        GL.glRotatef(90, 0, 0, 1)
        blend = self.view.blend
        GL.glColor4f(blend[0], blend[1], blend[2], blend[3])
        entities.draw_arrays(GL.GL_TRIANGLE_FAN, 4, _FLASH_QUAD)
        GL.glDisable(GL.GL_BLEND)
        GL.glEnable(GL.GL_TEXTURE_2D)
        GL.glEnable(GL.GL_ALPHA_TEST)
        GL.glColor4f(1, 1, 1, 1)

    def reset_clear_color(self) -> None:
        if self.config.tile_rendering and not self.cvars.r_clear.value:
            GL.glClearColor(0, 0, 0, 0.5)
        else:
            GL.glClearColor(1, 0, 0.5, 0.5)

    def _other_cluster(self, point: np.ndarray) -> None:
        """The point's cluster as the second, when it's in a different one that
        isn't solid."""
        leaf = files_models.point_in_leaf(point, self.view.world_model.nodes[0])
        if not leaf.contents & CONTENTS_SOLID and leaf.cluster != self.view.cluster2:
            self.view.cluster2 = leaf.cluster

    def setup_frame(self) -> None:
        """The view's vectors and PVS clusters, the flash and the frame's
        counts; clears the view of a refdef without a world (the player menu's
        model)."""
        refdef = self.view.refdef
        self.view.frame_count += 1
        self.view.origin[:] = refdef.vieworg
        vectors.angle_vectors(refdef.viewangles, self.view.forward, self.view.right, self.view.up)

        if not refdef.rdflags & RDF_NOWORLDMODEL:
            if self.view.world_model is None:
                printing.error(ERR_DROP, "R_SetupFrame: bad world model")
                return
            self.view.old_cluster = self.view.cluster
            self.view.old_cluster2 = self.view.cluster2
            leaf = files_models.point_in_leaf(self.view.origin, self.view.world_model.nodes[0])
            self.view.cluster = self.view.cluster2 = leaf.cluster
            # also the cluster a little below (in the open) or above, so that
            # crossing solid water doesn't draw wrong
            point = self.view.origin.copy()
            point[2] += -16 if not leaf.contents else 16
            self._other_cluster(point)

        for i in range(3):
            self.view.blend[i] = refdef.blend[i] * self.state.sw_gamma
        self.view.blend[3] = refdef.blend[3]
        self.view.brush_polys = 0
        self.view.alias_polys = 0

        if refdef.rdflags & RDF_NOWORLDMODEL:
            GL.glEnable(GL.GL_SCISSOR_TEST)
            GL.glClearColor(0.3, 0.3, 0.3, 1)
            GL.glScissor(refdef.x, self.vid.height - refdef.height - refdef.y, refdef.width,
                         refdef.height)
            GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
            self.reset_clear_color()
            GL.glDisable(GL.GL_SCISSOR_TEST)

    def set_perspective(self, fov_y: float) -> None:
        """glFrustum for the field of view (gluPerspective's), wobbling under
        water with gl1_waterwarp, and shifted for the stereo eye."""
        refdef = self.view.refdef
        z_near = vectors.larger(self.cvars.gl_znear.value, 0.1)
        z_far = 8192.0 if self.cvars.r_farsee.value else 4096.0
        aspect = refdef.width / refdef.height
        y_max = z_near * math.tan(fov_y * math.pi / 360.0)
        x_max = y_max * aspect
        waterwarp = self.cvars.gl1_waterwarp.value
        if refdef.rdflags & RDF_UNDERWATER and waterwarp:
            warp = math.sin(refdef.time * 1.5) * 0.03 * waterwarp
            y_max *= 1.0 - warp
            x_max *= 1.0 + warp
        y_min = -y_max
        x_min = -x_max
        if self.state.camera_separation:
            convergence = self.cvars.gl1_stereo_convergence.value
            separation = -convergence * (2 * self.state.camera_separation) / z_near
            x_min += separation
            x_max += separation
        GL.glFrustum(x_min, x_max, y_min, y_max, z_near, z_far)

    def setup_gl(self) -> None:
        """The viewport (half of it for a split stereo eye), the projection and
        the view's matrix, and the 3D state."""
        refdef = self.view.refdef
        x = math.floor(refdef.x * self.vid.width / self.vid.width)
        x2 = math.ceil((refdef.x + refdef.width) * self.vid.width / self.vid.width)
        y = math.floor(self.vid.height - refdef.y * self.vid.height / self.vid.height)
        height = self.vid.height
        y2 = math.ceil(height - (refdef.y + refdef.height) * height / height)
        w = x2 - x
        h = y - y2
        left_eye, split_tb, split_lr = self.split_stereo()
        if split_lr:
            w = int(w / 2)
            x = int(x / 2) if left_eye else int((x + self.vid.width) / 2)
        if split_tb:
            h = int(h / 2)
            y2 = int((y2 + self.vid.height) / 2) if left_eye else int(y2 / 2)
        GL.glViewport(x, y2, w, h)

        GL.glMatrixMode(GL.GL_PROJECTION)
        GL.glLoadIdentity()
        self.set_perspective(refdef.fov_y)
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
        GL.glGetFloatv(GL.GL_MODELVIEW_MATRIX, self.view.world_matrix)

        if self.cvars.r_cull.value:
            GL.glEnable(GL.GL_CULL_FACE)
        else:
            GL.glDisable(GL.GL_CULL_FACE)
        GL.glDisable(GL.GL_BLEND)
        GL.glDisable(GL.GL_ALPHA_TEST)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def clear(self) -> None:
        """Clears what needs it (the stencil for the interleaved stereo modes
        and the shadows) and sets the depth range: with gl1_ztrick, half of it
        each frame in turn, without clearing the depth."""
        flags = 0
        depth_func = GL.GL_LEQUAL
        if self.cvars.r_clear.value:  # it breaks the stereo modes; the user's choice
            flags |= GL.GL_COLOR_BUFFER_BIT
        # no stencil shadows in the interleaved modes ("wallhack")
        if self.state.stereo_mode in INTERLEAVED:
            GL.glClearStencil(0)
            flags |= GL.GL_STENCIL_BUFFER_BIT
        elif (self.cvars.r_shadows.value and self.state.stencil
              and self.cvars.gl1_stencilshadow.value):
            GL.glClearStencil(1)
            flags |= GL.GL_STENCIL_BUFFER_BIT

        if self.cvars.gl1_ztrick.value:
            self.view.ztrick_frame += 1
            if self.view.ztrick_frame & 1:
                self.view.depth_min = 0
                self.view.depth_max = 0.49999
            else:
                self.view.depth_min = 1
                self.view.depth_max = 0.5
                depth_func = GL.GL_GEQUAL
        else:
            flags |= GL.GL_DEPTH_BUFFER_BIT
            self.view.depth_min = 0
            self.view.depth_max = 1

        if self.config.tile_rendering:
            flags |= GL.GL_STENCIL_BUFFER_BIT
            if self.state.stereo_mode == StereoMode.NONE:
                flags |= GL.GL_COLOR_BUFFER_BIT
        if flags:
            GL.glClear(flags)
        GL.glDepthFunc(depth_func)
        GL.glDepthRange(self.view.depth_min, self.view.depth_max)
        if self.cvars.gl_zfix.value:
            if self.view.depth_max > self.view.depth_min:
                GL.glPolygonOffset(0.05, 1)
            else:
                GL.glPolygonOffset(-0.05, -1)

    def set_gl_2d(self) -> None:
        """Drawing in 2D: the window (or the stereo eye's half), in its pixels."""
        left_eye, split_tb, split_lr = self.split_stereo()
        x, y, w, h = 0, 0, self.vid.width, self.vid.height
        if split_lr:
            w = int(w / 2)
            x = 0 if left_eye else w
        if split_tb:
            h = int(h / 2)
            y = h if left_eye else 0
        GL.glViewport(x, y, w, h)
        GL.glMatrixMode(GL.GL_PROJECTION)
        GL.glLoadIdentity()
        GL.glOrtho(0, self.vid.width, self.vid.height, 0, -99999, 99999)
        GL.glMatrixMode(GL.GL_MODELVIEW)
        GL.glLoadIdentity()
        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glDisable(GL.GL_CULL_FACE)
        GL.glDisable(GL.GL_BLEND)
        GL.glEnable(GL.GL_ALPHA_TEST)
        GL.glColor4f(1, 1, 1, 1)

    def render_view(self, refdef: Any) -> None:
        self.begin_stereo_eye()
        if self.cvars.r_norefresh.value:
            return
        self.view.refdef = refdef.copy()
        if (self.view.world_model is None
            and not self.view.refdef.rdflags & RDF_NOWORLDMODEL):
            printing.error(ERR_DROP, "R_RenderView: NULL worldmodel")
        r_speeds = self.cvars.r_speeds.value
        if r_speeds:
            self.view.brush_polys = 0
            self.view.alias_polys = 0

        self.push_dlights()
        if self.cvars.gl_finish.value:
            GL.glFinish()
        self.setup_frame()
        files_surf.set_frustum(self.view.up, self.view.forward, self.view.right, self.view.origin,
                               self.view.refdef.fov_x, self.view.refdef.fov_y, self.view.frustum)
        self.setup_gl()
        self.mark_leaves()  # here, so that it's known whether the view is in water
        self.draw_world()
        self.draw_entities()
        self.render_dlights()
        self.draw_particles()
        self.draw_alpha_surfaces()
        self.poly_blend()

        if r_speeds:
            printing.printf(f"{self.view.brush_polys:4d} wpoly {self.view.alias_polys:4d} epoly "
                            f"{self.c_visible_textures} tex "
                            f"{self.c_visible_lightmaps} lmaps\n")
        self.end_stereo_eye()

    def set_light_level(self) -> None:
        """r_lightlevel, for the server: the brightest of the light at the
        view (as the software renderer's mono value)."""
        if self.view.refdef.rdflags & RDF_NOWORLDMODEL:
            return
        light = vector()
        light[:] = self.light_point(None, self.view.refdef.vieworg)
        if light[0] > light[1]:
            brightest = light[0] if light[0] > light[2] else light[2]
        else:
            brightest = light[1] if light[1] > light[2] else light[2]
        self.cvars.r_lightlevel.value = 150 * brightest

    def render_frame(self, refdef: Any) -> None:
        self.buffer.apply()  # the batched 2D first (the player menu's model)
        self.render_view(refdef)
        self.set_light_level()
        self.set_gl_2d()

    def begin_frame(self, camera_separation: float) -> None:
        """The stereo eye, what the changed cvars change, then 2D and a clear
        screen."""
        self.state.camera_separation = camera_separation
        # a stereo mode needing other buffers needs a vid_restart
        stereo = self.cvars.gl1_stereo.value
        if self.state.stereo_mode != stereo:
            if special_buffer(self.state.stereo_mode) == special_buffer(stereo):
                self.state.stereo_mode = int(stereo)
            else:
                printing.printf("stereo supermode changed, restarting video!\n")
                self.ri.execute_text(protocol.EXEC_APPEND, "vid_restart\n")

        if self.cvars.vid_gamma.modified:
            self.cvars.vid_gamma.modified = False
            self.update_gamma()

        # overbright bits: 0, 1, 2 or 4
        overbright = self.cvars.gl1_overbrightbits
        if overbright.modified:
            value = vectors.clamp(int(overbright.value), 0, 4)
            if value == 3:
                value = 2
            self.ri.cvar_set_value("gl1_overbrightbits", value)
            overbright.modified = False

        self.set_gl_2d()

        square = self.cvars.gl1_particle_square
        if square.modified:
            if self.config.point_parameters:
                # GL_POINT_SMOOTH isn't in some drivers (Mesa's i915); square
                # points are no problem for Quake II
                if square.value:
                    GL.glDisable(GL.GL_POINT_SMOOTH)
                else:
                    GL.glEnable(GL.GL_POINT_SMOOTH)
            else:
                # the particles are textured triangles: their texture changes
                self.init_particle_texture()
            square.modified = False

        draw_buffer = self.cvars.gl_drawbuffer
        if draw_buffer.modified:
            draw_buffer.modified = False
            if self.state.camera_separation == 0 or self.state.stereo_mode != StereoMode.OPENGL:
                front = text.caseless_equal(draw_buffer.string, "GL_FRONT")
                GL.glDrawBuffer(GL.GL_FRONT if front else GL.GL_BACK)

        cvars = self.cvars
        filtering = (cvars.gl_texturemode, cvars.r_anisotropic, cvars.r_nolerp_list,
                     cvars.r_lerp_list, cvars.r_2d_unfiltered, cvars.r_videos_unfiltered)
        if (cvars.gl_texturemode.modified
            or (self.config.anisotropic and cvars.r_anisotropic.modified)
                or any(cvar.modified for cvar in filtering[2:])):
            self.texture_mode(self.cvars.gl_texturemode.string)
            for cvar in filtering:
                cvar.modified = False
        if self.cvars.gl1_texturealphamode.modified:
            self.texture_alpha_mode(self.cvars.gl1_texturealphamode.string)
            self.cvars.gl1_texturealphamode.modified = False
        if self.cvars.gl1_texturesolidmode.modified:
            self.texture_solid_mode(self.cvars.gl1_texturesolidmode.string)
            self.cvars.gl1_texturesolidmode.modified = False
        if self.cvars.r_vsync.modified:
            self.cvars.r_vsync.modified = False
            self.set_vsync()

        self.clear()

    def set_palette(self, palette: Any) -> None:
        """The palette for the raw (cinematic) pictures: the given one (through
        the gamma table), or the game's for None; and a black screen."""
        rgba = np.empty((256, 4), dtype=np.uint8)
        if palette is not None:
            gamma = np.frombuffer(bytes(self.gamma_table), dtype=np.uint8)
            rgba[:, :3] = gamma[np.frombuffer(bytes(palette[:768]), dtype=np.uint8).reshape(256,
                                                                                            3)]
        else:
            rgba[:, :3] = np.array(self.palette, dtype=np.uint8)[:, :3]
        rgba[:, 3] = 0xFF
        self.raw_palette[:] = rgba.view("<u4").ravel().tolist()
        self.set_texture_palette(self.raw_palette)
        GL.glClearColor(0, 0, 0, 0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        self.reset_clear_color()


_FLASH_QUAD = np.array([(10, 100, 100), (10, -100, 100), (10, -100, -100), (10, 100, -100)],
                       dtype=np.float32)


def end_world_renderpass() -> bool:
    return True


def get_ref_api(imports: Any) -> interface.Renderer:
    r = Gl1Renderer(imports)
    # the client is told the renderer uses the new restart API
    r.ri.request_restart(scene.RestartKind.NO)
    return interface.Renderer(
        init=r.init,
        shutdown=r.shutdown,
        prepare_for_window=r.prepare_for_window,
        init_context=r.init_context,
        get_drawable_size=r.context.drawable_size,
        shutdown_context=r.context.shutdown,
        is_vsync_active=r.context.is_vsync_active,
        begin_registration=r.begin_registration,
        register_model=r.register_model,
        register_skin=r.register_skin,
        set_sky=r.set_sky,
        end_registration=r.end_registration,
        render_frame=r.render_frame,
        find_pic=r.find_pic,
        pic_size=r.pic_size,
        draw_pic_scaled=r.draw_pic_scaled,
        draw_pic_scaled_col=r.draw_pic_scaled_col,
        draw_stretch_pic=r.draw_stretch_pic,
        draw_char_scaled=r.draw_char_scaled,
        draw_tile_clear=r.draw_tile_clear,
        draw_fill=r.draw_fill,
        draw_fade_screen=r.draw_fade_screen,
        draw_stretch_raw=r.draw_stretch_raw,
        set_palette=r.set_palette,
        begin_frame=r.begin_frame,
        end_world_renderpass=end_world_renderpass,
        end_frame=r.end_frame,
    )
