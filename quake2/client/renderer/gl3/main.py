"""The gl3 renderer's state and the frame (Yamagi's gl3_main.c): its cvars,
the view's matrices, the post-processing buffer, and the entry points the
client calls.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import copy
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
from quake2.client.renderer.block_alloc import BlockAllocator
from quake2.client.renderer.files import models as files_models
from quake2.client.renderer.files import surf as files_surf
from quake2.client.renderer.gl3 import (
    batching,
    entities,
    hmm,
    image,
    mesh,
    misc,
    sdl,
    shaders,
    startup,
    warp,
)
from quake2.client.renderer.gl3 import draw as gl3_draw
from quake2.client.renderer.gl3 import light as gl3_light
from quake2.client.renderer.gl3 import lightmap as gl3_lightmap
from quake2.client.renderer.gl3 import model as gl3_model
from quake2.client.renderer.gl3 import state as local
from quake2.client.renderer.gl3 import surf as gl3_surf
from quake2.client.renderer.gl3.state import reset_clear_color, vector
from quake2.engine import printing
from quake2.engine.protocol import ERR_DROP
from quake2.shared import text, vectors
from quake2.shared.collision import Plane
from quake2.shared.contents import CONTENTS_SOLID
from quake2.shared.effects import RDF_NOWORLDMODEL, RDF_UNDERWATER
from quake2.shared.game_api import CVAR_ARCHIVE, CVAR_LATCH, CVAR_USERINFO


@dataclass(slots=True)
class VideoSize:
    """The window's drawable size (the C's vid)."""

    width: int = 0
    height: int = 0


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


_ARCHIVE = CVAR_ARCHIVE
# (the field, the cvar's name, its default, its flags)
_CVARS = (
    ("hand", "hand", "0", CVAR_USERINFO | _ARCHIVE),
    ("r_gunfov", "r_gunfov", "80", _ARCHIVE),
    ("r_farsee", "r_farsee", "0", CVAR_LATCH | _ARCHIVE),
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


class Gl3Renderer(startup.StartUp, sdl.Window, shaders.Shaders, gl3_model.Models, image.Images,
                  gl3_lightmap.Lightmaps, gl3_surf.Surfaces, warp.Warps, mesh.MeshDrawing,
                  entities.EntityDrawing, gl3_light.Lighting, gl3_draw.Drawing, misc.Misc):
    """The gl3 renderer: its state, and its methods, which each module adds
    as a mixin (the shaders', the surfaces', the 2D drawing's, ...). One is
    made each time the renderer is loaded (Yamagi loads it as a library, so
    a restart starts from nothing)."""

    def __init__(self, imports: Any) -> None:
        self.ri = imports  # the client's imports (get_ref_api's)
        self.config = local.Config()
        self.state = local.State()
        # the palette SetPalette sets (a cinematic's, or the game's): RGBA bytes
        self.raw_palette = np.zeros(256, dtype=np.uint32)
        self.vid = VideoSize()
        self.cvars = Gl3Cvars()
        self.view = View()
        self.context = gl_context.GLContext()
        # the callback given to the driver, kept so it isn't collected while
        # the driver may call it
        self.debug_callback: Any = None
        self.batch = batching.Batch(self)  # the 3D draws
        self.shadows: list[Any] = []  # the models' shadows, drawn after them
        self.sky = renderer_warp.SkyBox()
        self.notexture: Any = None  # drawn for missing textures
        self.particle_texture: Any = None

        # the 2D drawing
        # the palette, (r, g, b, a) an entry (as files_pcx.load_palette gives it)
        self.palette: list[tuple[int, int, int, int]] = [(0, 0, 0, 0)] * 256
        self.draw_chars: Any = None  # the console's characters
        self.draw_stats = gl3_draw.DrawStats()
        self.draw_objects = gl3_draw.Objects()
        self.batch_2d = gl3_draw.Batch2D()

        # the textures, and the scrap: one texture of the small pics, RGBA rows
        self.filter_min = GL.GL_LINEAR_MIPMAP_NEAREST
        self.filter_max = GL.GL_LINEAR
        self.images = image_cache.ImageCache(local.Image, local.MAX_TEXTURES)
        self.scrap_blocks = BlockAllocator(image.SCRAP_WIDTH, image.SCRAP_HEIGHT)
        self.scrap_texture = 0
        self.scrap_texels = np.zeros((image.SCRAP_HEIGHT, image.SCRAP_WIDTH * 4),
                                     dtype=np.uint8)
        self.scrap_dirty = False

        # the lights
        self.dlight_frame_count = 0  # the frame the dynamic lights were marked for
        self.lighting = renderer_light.PointLighting()

        # the surfaces
        self.c_visible_lightmaps = 0
        self.c_visible_textures = 0
        self.modelorg = np.zeros(3, dtype=np.float32)  # the view, in the model being drawn
        # the translucent surfaces, drawn last, back to front (the walk is front
        # to back: the C prepends to its chain, this appends and is walked reversed)
        self.alpha_surfaces: list[ref_shared.Surface] = []
        self.lightmaps = local.LightmapState()

        self.models = model_cache.ModelCache(model_cache.ModelHooks(
            find_image=self.find_image,
            notexture=lambda: self.notexture,
            subdivide_surface=warp.subdivide_surface,
            fix_surface_sky=lambda: bool(self.cvars.r_fixsurfsky.value),
            begin_lightmaps=self.begin_building_lightmaps,
            create_surface_lightmap=self.create_surface_lightmap,
            build_polygon=gl3_lightmap.build_polygon_from_surface,
            end_lightmaps=self.end_building_lightmaps,
            load_file=lambda name: self.ri.load_file(name),
            free_file=lambda buf: self.ri.free_file(buf),
            cvar_get=lambda *args: self.ri.cvar_get(*args),
        ))

    def print_strings(self, show_extensions: bool) -> None:
        """The GL strings; the extensions too, else only to the developer."""
        print_extensions = printing.printf if show_extensions else printing.dprintf
        printing.printf(f"GL_VENDOR: {self.config.vendor_string}\n")
        printing.printf(f"GL_RENDERER: {self.config.renderer_string}\n")
        printing.printf(f"GL_VERSION: {self.config.version_string}\n")
        printing.printf(f"GL_SHADING_LANGUAGE_VERSION: {self.config.glsl_version_string}\n")
        count = GL.glGetIntegerv(GL.GL_NUM_EXTENSIONS)
        print_extensions("GL_EXTENSIONS:")
        for i in range(count):
            print_extensions(" {}".format(GL.glGetStringi(GL.GL_EXTENSIONS, i).decode("ascii")))
        print_extensions("\n")
        printing.printf(f"GL_NUM_EXTENSIONS: {count}\n")

    def strings_command(self) -> None:
        """gl_strings"""
        self.print_strings(True)

    def register_cvars(self) -> None:
        """The cvars and the commands."""
        for name, cvar_name, default, flags in _CVARS:
            setattr(self.cvars, name, self.ri.cvar_get(cvar_name, default, flags))
        self.ri.add_command("imagelist", self.image_list_command)
        self.ri.add_command("screenshot", self.screenshot)
        self.ri.add_command("modellist", self.model_list_command)
        self.ri.add_command("gl_strings", self.strings_command)

    def _other_cluster(self, point: np.ndarray) -> None:
        """The point's cluster as the second, when it's in a different one that
        isn't solid."""
        leaf = files_models.point_in_leaf(point, self.view.world_model.nodes[0])
        if not leaf.contents & CONTENTS_SOLID and leaf.cluster != self.view.cluster2:
            self.view.cluster2 = leaf.cluster

    def setup_frame(self) -> None:
        """The view's vectors and PVS clusters, and the frame's counts; clears
        the view of a refdef without a world (the player menu's model)."""
        refdef = self.view.refdef
        self.view.frame_count += 1
        self.view.origin[:] = refdef.vieworg
        vectors.angle_vectors(refdef.viewangles, self.view.forward, self.view.right, self.view.up)

        if not refdef.rdflags & RDF_NOWORLDMODEL:
            if self.view.world_model is None:
                printing.error(ERR_DROP, "SetupFrame: bad world model")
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

        self.view.blend[:] = refdef.blend[:4]
        self.view.brush_polys = 0
        self.view.alias_polys = 0

        if refdef.rdflags & RDF_NOWORLDMODEL:
            GL.glEnable(GL.GL_SCISSOR_TEST)
            GL.glClearColor(0.3, 0.3, 0.3, 1)
            GL.glScissor(refdef.x, self.vid.height - refdef.height - refdef.y, refdef.width,
                         refdef.height)
            GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
            reset_clear_color()
            GL.glDisable(GL.GL_SCISSOR_TEST)

    def set_gl_2d(self) -> None:
        """Drawing in 2D: the whole window, in its pixels."""
        GL.glViewport(0, 0, self.vid.width, self.vid.height)
        matrix = hmm.orthographic(0, self.vid.width, self.vid.height, 0, -99999, 99999)
        self.state.uni_2d[local.UNI_2D_TRANSFORM:local.UNI_2D_TRANSFORM + 16] = matrix.flatten()
        self.update_ubo_2d()
        GL.glDisable(GL.GL_DEPTH_TEST)
        GL.glDisable(GL.GL_CULL_FACE)
        GL.glDisable(GL.GL_BLEND)

    def perspective(self, fov_y: float) -> np.ndarray:
        """The projection: glFrustum's matrix, with the old gl backend's
        left/right/top/bottom (not quite gluPerspective's)."""
        z_near = max(self.cvars.gl_znear.value, 0.1)
        z_far = 8192.0 if self.cvars.r_farsee.value else 4096.0
        aspect = float(self.view.refdef.width) / self.view.refdef.height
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

    def _bind_post_process_fbo(self, width: int, height: int) -> None:
        """Draws to the framebuffer object, (re)made at the view's size."""
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, self.state.fbo)
        self.state.fbo_bound = True
        if self.state.fbo_texture == 0:
            self.state.fbo_width = -1  # the storage is made below
            self.state.fbo_texture = GL.glGenTextures(1)
        if self.state.fbo_renderbuffer == 0:
            self.state.fbo_width = -1
            self.state.fbo_renderbuffer = GL.glGenRenderbuffers(1)

        if self.state.fbo_width != width or self.state.fbo_height != height:
            self.state.fbo_width = width
            self.state.fbo_height = height
            self.bind(self.state.fbo_texture)
            GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGB, width, height, 0, GL.GL_RGB,
                            GL.GL_UNSIGNED_BYTE, None)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
            self.bind(0)
            GL.glFramebufferTexture2D(GL.GL_FRAMEBUFFER, GL.GL_COLOR_ATTACHMENT0, GL.GL_TEXTURE_2D,
                                      self.state.fbo_texture, 0)
            # its depth and stencil buffer
            GL.glBindRenderbuffer(GL.GL_RENDERBUFFER, self.state.fbo_renderbuffer)
            GL.glRenderbufferStorage(GL.GL_RENDERBUFFER, GL.GL_DEPTH24_STENCIL8, width, height)
            GL.glBindRenderbuffer(GL.GL_RENDERBUFFER, 0)
            GL.glFramebufferRenderbuffer(GL.GL_FRAMEBUFFER, GL.GL_DEPTH_STENCIL_ATTACHMENT,
                                         GL.GL_RENDERBUFFER, self.state.fbo_renderbuffer)
            status = GL.glCheckFramebufferStatus(GL.GL_FRAMEBUFFER)
            if status != GL.GL_FRAMEBUFFER_COMPLETE:
                printing.printf(
                    f"GL3 SetupGL(): WARNING: FBO is not complete, status = 0x{status:x}\n")
                self.state.fbo_width = -1  # to try again next frame
                self.state.fbo_bound = False
                GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, 0)
        self.clear()

    def setup_gl(self) -> None:
        """The viewport (or the framebuffer object, under water), the projection
        and view matrices, and the 3D state."""
        refdef = self.view.refdef
        x = math.floor(refdef.x * self.vid.width / float(self.vid.width))
        x2 = math.ceil((refdef.x + refdef.width) * self.vid.width / float(self.vid.width))
        height = self.vid.height
        y = math.floor(height - refdef.y * height / float(height))
        y2 = math.ceil(height - (refdef.y + refdef.height) * height / float(height))
        w = x2 - x
        h = y - y2

        # the framebuffer object only for the world under water (it costs on
        # some systems; not for the player menu's model)
        if (self.cvars.gl3_usefbo.value and self.state.fbo != 0
            and refdef.rdflags & (RDF_NOWORLDMODEL | RDF_UNDERWATER)
            == RDF_UNDERWATER):
            self._bind_post_process_fbo(w, h)
            GL.glViewport(0, 0, w, h)  # it's put at the view's place when drawn
        else:
            GL.glViewport(x, y2, w, h)

        self.state.projection_matrix = self.perspective(refdef.fov_y)
        GL.glCullFace(GL.GL_FRONT)

        # the view: z up, turned by the view's angles, moved to its origin
        view_matrix = np.array([  # by columns
            [0, 0, -1, 0],
            [-1, 0, 0, 0],
            [0, 1, 0, 0],
            [0, 0, 0, 1],
        ], dtype=np.float32)
        angles = refdef.viewangles
        view_matrix = hmm.multiply(view_matrix,
                                   entities.rotation_xyz(-angles[2], -angles[0], -angles[1]))
        origin = refdef.vieworg
        view_matrix = hmm.multiply(view_matrix,
                                   hmm.translate(hmm.vec3(-origin[0], -origin[1], -origin[2])))
        self.state.view_matrix = view_matrix

        # one matrix for the projection and view, one multiplication less in
        # the shaders
        uni_3d = self.state.uni_3d
        uni_3d[local.UNI_3D_PROJECTION_VIEW:local.UNI_3D_PROJECTION_VIEW + 16] = \
            hmm.multiply(self.state.projection_matrix, view_matrix).flatten()
        uni_3d[local.UNI_3D_MODEL:local.UNI_3D_MODEL + 16] = local.IDENTITY.flatten()
        uni_3d[local.UNI_3D_TIME] = refdef.time
        self.update_ubo_3d()

        if self.cvars.r_cull.value:
            GL.glEnable(GL.GL_CULL_FACE)
        else:
            GL.glDisable(GL.GL_CULL_FACE)
        GL.glEnable(GL.GL_DEPTH_TEST)

    def render_view(self, refdef: Any) -> None:
        if self.cvars.r_norefresh.value:
            return
        self.view.refdef = copy.copy(refdef)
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
        self.draw_particles()
        self.draw_alpha_surfaces()
        self.batch.draw()  # what is still batched
        # the flash (the C's R_Flash) is drawn by render_frame

        if r_speeds:
            printing.printf(f"{self.view.brush_polys:4} wpoly {self.view.alias_polys:4} epoly "
                            f"{self.c_visible_textures} tex "
                            f"{self.c_visible_lightmaps} lmaps\n")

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
        # batched 2D first, to keep the order (the player menu's model)
        self.flush_batch()
        self.render_view(refdef)
        self.set_light_level()
        used_fbo = self.state.fbo_bound
        if used_fbo:
            GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, 0)  # the default framebuffer again
            self.state.fbo_bound = False
        self.set_gl_2d()

        refdef = self.view.refdef
        x = (self.vid.width - refdef.width) // 2
        y = (self.vid.height - refdef.height) // 2
        if used_fbo:
            self.draw_frame_buffer_object(x, y, refdef.width, refdef.height,
                                          self.state.fbo_texture,
                                          self.view.blend)
        elif self.view.blend[3] != 0.0:
            self.draw_flash(self.view.blend, x, y, refdef.width, refdef.height)

    def clear(self) -> None:
        """Clears the depth buffer (the colour too with r_clear, the stencil for
        the shadows), and sets the depth range."""
        flags = GL.GL_DEPTH_BUFFER_BIT
        if self.cvars.r_clear.value:
            flags |= GL.GL_COLOR_BUFFER_BIT
        if self.cvars.r_shadows.value and self.config.stencil:
            GL.glClearStencil(1)
            flags |= GL.GL_STENCIL_BUFFER_BIT
        GL.glClear(flags)

        self.view.depth_min = 0
        self.view.depth_max = 1
        GL.glDepthFunc(GL.GL_LEQUAL)
        GL.glDepthRange(self.view.depth_min, self.view.depth_max)
        if self.cvars.gl_zfix.value:
            if self.view.depth_max > self.view.depth_min:
                GL.glPolygonOffset(0.05, 1)
            else:
                GL.glPolygonOffset(-0.05, -1)

    def begin_frame(self, camera_separation: float) -> None:
        """What the changed cvars change, then 2D and a clear screen."""
        vid_gamma, intensity, intensity_2d = (self.cvars.vid_gamma, self.cvars.gl3_intensity,
                                              self.cvars.gl3_intensity_2d)
        if vid_gamma.modified or intensity.modified or intensity_2d.modified:
            vid_gamma.modified = intensity.modified = intensity_2d.modified = False
            self.state.uni_common[local.UNI_COMMON_GAMMA] = 1.0 / vid_gamma.value
            self.state.uni_common[local.UNI_COMMON_INTENSITY] = intensity.value
            self.state.uni_common[local.UNI_COMMON_INTENSITY_2D] = intensity_2d.value
            self.update_ubo_common()

        # any positive overbright bits
        overbright = self.cvars.gl3_overbrightbits
        if overbright.modified:
            overbright.modified = False
            if overbright.value < 0.0:
                self.ri.cvar_set("gl3_overbrightbits", "0")
            self.state.uni_3d[local.UNI_3D_OVERBRIGHT_BITS] = \
                1.0 if overbright.value <= 0.0 else overbright.value
            self.update_ubo_3d()

        fade = self.cvars.gl3_particle_fade_factor
        if fade.modified:
            fade.modified = False
            self.state.uni_3d[local.UNI_3D_PARTICLE_FADE_FACTOR] = fade.value
            self.update_ubo_3d()

        if self.cvars.gl3_particle_square.modified or self.cvars.gl3_colorlight.modified:
            self.cvars.gl3_particle_square.modified = False
            self.cvars.gl3_colorlight.modified = False
            self.recreate_shaders()

        self.set_gl_2d()

        draw_buffer = self.cvars.gl_drawbuffer
        if draw_buffer.modified:
            draw_buffer.modified = False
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

        if self.cvars.r_vsync.modified:
            self.cvars.r_vsync.modified = False
            self.set_vsync()

        self.clear()

    def set_palette(self, palette: Any) -> None:
        """The palette for the raw (cinematic) pictures: the given one, or the
        game's for None; and a black screen."""
        rgba = self.raw_palette.view(np.uint8).reshape(256, 4)
        if palette is not None:
            rgba[:, :3] = np.frombuffer(bytes(palette[:768]), dtype=np.uint8).reshape(256, 3)
        else:
            rgba[:, :3] = np.array(self.palette, dtype=np.uint8)[:, :3]
        rgba[:, 3] = 0xFF
        GL.glClearColor(0, 0, 0, 0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        reset_clear_color()


def end_world_renderpass() -> bool:
    return True


def get_ref_api(imports: Any) -> interface.Renderer:
    r = Gl3Renderer(imports)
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
