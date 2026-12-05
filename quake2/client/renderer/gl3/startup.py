"""The gl3 renderer's start and shut down (from Yamagi's gl3_main.c): the
video mode, the OpenGL information and the shaders.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from enum import IntEnum
from typing import TYPE_CHECKING

import OpenGL.GL as GL
from OpenGL.GL.EXT.texture_filter_anisotropic import GL_MAX_TEXTURE_MAX_ANISOTROPY_EXT

from quake2.client.renderer.files import pcx as files_pcx
from quake2.client.renderer.gl3 import draw as gl3_draw
from quake2.client.renderer.gl3 import image, main, mesh, misc, shaders
from quake2.client.renderer.gl3 import model as gl3_model
from quake2.client.renderer.gl3 import state as local
from quake2.client.renderer.gl3 import surf as gl3_surf
from quake2.engine import printing, protocol

if TYPE_CHECKING:
    from quake2.client.renderer.gl3.main import Gl3Renderer


class ModeResult(IntEnum):
    OK = 0
    INVALID_MODE = 1
    UNKNOWN = 2


def _try_mode(r: "Gl3Renderer", width: int, height: int, mode: float,
              fullscreen: int) -> tuple[ModeResult, int, int]:
    """Makes the window in the mode (-1: the given size; -2: the desktop's),
    and the drawable's size."""
    printing.printf(f"Setting mode {int(mode)}:")
    if mode >= 0:
        ok, w, h = r.ri.mode_info(int(mode))
        if not ok:
            printing.printf(" invalid mode\n")
            return ModeResult.INVALID_MODE, width, height
        width, height = w, h
    if mode == -2:
        ok, w, h = r.ri.desktop_mode()
        if not ok:
            printing.printf(" can't detect mode\n")
            return ModeResult.INVALID_MODE, width, height
        width, height = w, h
    printing.printf(f" {width}x{height} (vid_fullscreen {int(fullscreen)})\n")

    if not r.ri.init_graphics(int(fullscreen), width, height):
        return ModeResult.INVALID_MODE, width, height
    if mode == -2 or fullscreen:
        r.state.bind_vbo(0)

    # The renderer has the size twice: the client's (in the refdef) and
    # vid's. They are the same: the window's size goes to the client, which
    # puts it in the refdef. But with high DPI the drawable can differ from
    # the size asked for, and is known only now that there's a context, so
    # vid takes the drawable's size as the client does. A fullscreen window
    # (vid_fullscreen 2) takes it only for the desktop's mode; otherwise it
    # would scale every mode to the window.
    if r.context.high_dpi_aware:
        if r.cvars.vid_fullscreen.value != 2 or r.cvars.r_mode.value == -2:
            width, height = r.context.drawable_size()
    return ModeResult.OK, width, height


def set_mode(r: "Gl3Renderer") -> bool:
    """The window in r_mode; else without multisampling; else in the last
    mode that worked."""
    vid = r.vid
    fullscreen = int(r.cvars.vid_fullscreen.value)
    r_mode = r.cvars.r_mode
    # mode -1 takes the custom size
    vid.width = int(r.cvars.r_customwidth.value)
    vid.height = int(r.cvars.r_customheight.value)

    result, vid.width, vid.height = _try_mode(r, vid.width, vid.height, r_mode.value, fullscreen)
    if result == ModeResult.OK:
        r.state.prev_mode = 4 if r_mode.value == -1 else int(r_mode.value)  # 4: safe for custom
        return True

    if result == ModeResult.INVALID_MODE:
        printing.printf("ref_gl3::GL3_SetMode() - invalid mode\n")
        msaa = r.cvars.r_msaa_samples
        if msaa.value != 0.0:
            printing.printf(f"gl_msaa_samples was {int(msaa.value)} - will try again "
                            "with gl_msaa_samples = 0\n")
            r.ri.cvar_set_value("r_msaa_samples", 0.0)
            msaa.modified = False
            result, vid.width, vid.height = _try_mode(r, vid.width, vid.height, r_mode.value, 0)
            if result == ModeResult.OK:
                return True
        if r_mode.value == r.state.prev_mode:
            # trying again would crash anyway (it already failed in the safe mode)
            return False
        r.ri.cvar_set_value("r_mode", r.state.prev_mode)
        r_mode.modified = False

    # back to something safe
    result, vid.width, vid.height = _try_mode(r, vid.width, vid.height, r.state.prev_mode, 0)
    if result != ModeResult.OK:
        printing.printf("ref_gl3::GL3_SetMode() - could not revert to safe mode\n")
        return False
    return True


def init(r: "Gl3Renderer") -> bool:
    printing.print_byte_order()
    printing.printf("Refresh: " + main.REF_VERSION + "\n")
    printing.printf("Client: " + protocol.YQ2VERSION + "\n\n")

    r.palette[:] = files_pcx.load_palette()
    r.batch.reset()
    main.register_cvars(r)

    r.state.prev_mode = 4  # safe
    if not set_mode(r):
        printing.printf("ref_gl3::R_Init() - could not R_SetMode()\n")
        return False
    r.ri.menu_init()

    r.config.vendor_string = GL.glGetString(GL.GL_VENDOR).decode("ascii", "replace")
    r.config.renderer_string = GL.glGetString(GL.GL_RENDERER).decode("ascii", "replace")
    r.config.version_string = GL.glGetString(GL.GL_VERSION).decode("ascii", "replace")
    r.config.glsl_version_string = GL.glGetString(
        GL.GL_SHADING_LANGUAGE_VERSION).decode("ascii", "replace")
    printing.printf("\nOpenGL features:\n")
    main.print_strings(r, False)

    printing.printf("\nProbing for OpenGL extensions:\n")
    printing.printf(" - Anisotropic Filtering: ")
    if r.config.anisotropic:
        r.config.max_anisotropy = float(GL.glGetFloatv(GL_MAX_TEXTURE_MAX_ANISOTROPY_EXT))
        printing.printf(f"Max level: {int(r.config.max_anisotropy)}x\n")
    else:
        r.config.max_anisotropy = 0.0
        printing.printf("Not supported\n")
    if r.config.debug_output:
        printing.printf(" - OpenGL Debug Output: Supported ")
        debug_context = r.cvars.gl3_debugcontext.value
        if debug_context == 0.0:
            printing.printf("(but disabled with gl3_debugcontext = 0)\n")
        else:
            printing.printf(f"and enabled with gl3_debugcontext = {int(debug_context)}\n")
    else:
        printing.printf(" - OpenGL Debug Output: Not Supported\n")

    # the textures of every lightmap there can be
    per_lightmap = local.MAX_LIGHTMAPS_PER_SURFACE
    ids = GL.glGenTextures(local.MAX_LIGHTMAPS * per_lightmap)
    for i in range(local.MAX_LIGHTMAPS):
        for j in range(per_lightmap):
            r.state.lightmap_texture_ids[i][j] = int(ids[i * per_lightmap + j])

    main.reset_clear_color()
    misc.set_default_state(r)
    if shaders.init_shaders(r):
        printing.printf("Loading shaders succeeded.\n")
    else:
        printing.printf("Loading shaders failed.\n")
        return False

    r.models.registration_sequence = 1
    image.scrap_init(r)
    gl3_model.init_models(r)
    misc.init_particle_texture(r)
    gl3_draw.init_local(r)
    gl3_surf.surf_init(r)

    # its texture and renderbuffer are made in setup_gl, at the view's size
    r.state.fbo = GL.glGenFramebuffers(1)
    r.state.fbo_width = r.state.fbo_height = -1
    printing.printf("\n")
    return True


def shutdown(r: "Gl3Renderer") -> None:
    for command in ("modellist", "screenshot", "imagelist", "gl_strings"):
        r.ri.remove_command(command)

    # the GL objects only exist if the context did (and with it the shaders)
    if r.state.shaders.two_d.program != 0:
        gl3_model.free_all_models(r)
        mesh.shutdown_meshes(r)
        image.shutdown_images(r)
        gl3_surf.surf_shutdown(r)
        gl3_draw.shutdown_local(r)
        shaders.shutdown_shaders(r)
        if r.state.fbo_renderbuffer != 0:
            GL.glDeleteRenderbuffers(1, [r.state.fbo_renderbuffer])
        if r.state.fbo_texture != 0:
            GL.glDeleteTextures(1, [r.state.fbo_texture])
        if r.state.fbo != 0:
            GL.glDeleteFramebuffers(1, [r.state.fbo])
        r.state.fbo_renderbuffer = r.state.fbo_texture = r.state.fbo = 0
        r.state.fbo_bound = False
        r.state.fbo_width = r.state.fbo_height = -1

    r.batch.clear()
    r.context.shutdown()
