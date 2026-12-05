"""The gl3 renderer's start and shut down (from Yamagi's gl3_main.c): the
video mode, the OpenGL information and the shaders.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from enum import IntEnum

import OpenGL.GL as GL
from OpenGL.GL.EXT.texture_filter_anisotropic import GL_MAX_TEXTURE_MAX_ANISOTROPY_EXT

from quake2.client.renderer.files import pcx as files_pcx
from quake2.client.renderer.gl3 import batching, image, main, mesh, misc, sdl, shaders
from quake2.client.renderer.gl3 import draw as gl3_draw
from quake2.client.renderer.gl3 import model as gl3_model
from quake2.client.renderer.gl3 import state as local
from quake2.client.renderer.gl3 import surf as gl3_surf
from quake2.engine import printing, protocol


class ModeResult(IntEnum):
    OK = 0
    INVALID_MODE = 1
    UNKNOWN = 2


def _try_mode(width: int, height: int, mode: float,
              fullscreen: int) -> tuple[ModeResult, int, int]:
    """Makes the window in the mode (-1: the given size; -2: the desktop's),
    and the drawable's size."""
    printing.printf(f"Setting mode {int(mode)}:")
    if mode >= 0:
        ok, w, h = main.ri.mode_info(int(mode))
        if not ok:
            printing.printf(" invalid mode\n")
            return ModeResult.INVALID_MODE, width, height
        width, height = w, h
    if mode == -2:
        ok, w, h = main.ri.desktop_mode()
        if not ok:
            printing.printf(" can't detect mode\n")
            return ModeResult.INVALID_MODE, width, height
        width, height = w, h
    printing.printf(f" {width}x{height} (vid_fullscreen {int(fullscreen)})\n")

    if not main.ri.init_graphics(int(fullscreen), width, height):
        return ModeResult.INVALID_MODE, width, height
    if mode == -2 or fullscreen:
        main.state.bind_vbo(0)

    # The renderer has the size twice: the client's (in the refdef) and
    # vid's. They are the same: the window's size goes to the client, which
    # puts it in the refdef. But with high DPI the drawable can differ from
    # the size asked for, and is known only now that there's a context, so
    # vid takes the drawable's size as the client does. A fullscreen window
    # (vid_fullscreen 2) takes it only for the desktop's mode; otherwise it
    # would scale every mode to the window.
    if sdl.context.high_dpi_aware:
        if main.cvars.vid_fullscreen.value != 2 or main.cvars.r_mode.value == -2:
            width, height = sdl.context.drawable_size()
    return ModeResult.OK, width, height


def set_mode() -> bool:
    """The window in r_mode; else without multisampling; else in the last
    mode that worked."""
    vid = main.vid
    fullscreen = int(main.cvars.vid_fullscreen.value)
    r_mode = main.cvars.r_mode
    # mode -1 takes the custom size
    vid.width = int(main.cvars.r_customwidth.value)
    vid.height = int(main.cvars.r_customheight.value)

    result, vid.width, vid.height = _try_mode(vid.width, vid.height, r_mode.value, fullscreen)
    if result == ModeResult.OK:
        main.state.prev_mode = 4 if r_mode.value == -1 else int(r_mode.value)  # 4: safe for custom
        return True

    if result == ModeResult.INVALID_MODE:
        printing.printf("ref_gl3::GL3_SetMode() - invalid mode\n")
        msaa = main.cvars.r_msaa_samples
        if msaa.value != 0.0:
            printing.printf(f"gl_msaa_samples was {int(msaa.value)} - will try again "
                                "with gl_msaa_samples = 0\n")
            main.ri.cvar_set_value("r_msaa_samples", 0.0)
            msaa.modified = False
            result, vid.width, vid.height = _try_mode(vid.width, vid.height, r_mode.value, 0)
            if result == ModeResult.OK:
                return True
        if r_mode.value == main.state.prev_mode:
            # trying again would crash anyway (it already failed in the safe mode)
            return False
        main.ri.cvar_set_value("r_mode", main.state.prev_mode)
        r_mode.modified = False

    # back to something safe
    result, vid.width, vid.height = _try_mode(vid.width, vid.height, main.state.prev_mode, 0)
    if result != ModeResult.OK:
        printing.printf("ref_gl3::GL3_SetMode() - could not revert to safe mode\n")
        return False
    return True


def init() -> bool:
    printing.print_byte_order()
    printing.printf("Refresh: " + main.REF_VERSION + "\n")
    printing.printf("Client: " + protocol.YQ2VERSION + "\n\n")

    gl3_draw.palette[:] = files_pcx.load_palette()
    batching.batch.reset()
    main.register_cvars()

    main.state.prev_mode = 4  # safe
    if not set_mode():
        printing.printf("ref_gl3::R_Init() - could not R_SetMode()\n")
        return False
    main.ri.menu_init()

    main.config.vendor_string = GL.glGetString(GL.GL_VENDOR).decode("ascii", "replace")
    main.config.renderer_string = GL.glGetString(GL.GL_RENDERER).decode("ascii", "replace")
    main.config.version_string = GL.glGetString(GL.GL_VERSION).decode("ascii", "replace")
    main.config.glsl_version_string = GL.glGetString(
        GL.GL_SHADING_LANGUAGE_VERSION).decode("ascii", "replace")
    printing.printf("\nOpenGL features:\n")
    main.print_strings(False)

    printing.printf("\nProbing for OpenGL extensions:\n")
    printing.printf(" - Anisotropic Filtering: ")
    if main.config.anisotropic:
        main.config.max_anisotropy = float(GL.glGetFloatv(GL_MAX_TEXTURE_MAX_ANISOTROPY_EXT))
        printing.printf(f"Max level: {int(main.config.max_anisotropy)}x\n")
    else:
        main.config.max_anisotropy = 0.0
        printing.printf("Not supported\n")
    if main.config.debug_output:
        printing.printf(" - OpenGL Debug Output: Supported ")
        debug_context = main.cvars.gl3_debugcontext.value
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
            main.state.lightmap_texture_ids[i][j] = int(ids[i * per_lightmap + j])

    main.reset_clear_color()
    misc.set_default_state()
    if shaders.init_shaders():
        printing.printf("Loading shaders succeeded.\n")
    else:
        printing.printf("Loading shaders failed.\n")
        return False

    gl3_model.cache.registration_sequence = 1
    image.scrap_init()
    gl3_model.init_models()
    misc.init_particle_texture()
    gl3_draw.init_local()
    gl3_surf.surf_init()

    # its texture and renderbuffer are made in setup_gl, at the view's size
    main.state.fbo = GL.glGenFramebuffers(1)
    main.state.fbo_width = main.state.fbo_height = -1
    printing.printf("\n")
    return True


def shutdown() -> None:
    for command in ("modellist", "screenshot", "imagelist", "gl_strings"):
        main.ri.remove_command(command)

    # the GL objects only exist if the context did (and with it the shaders)
    if main.state.shaders.two_d.program != 0:
        gl3_model.free_all_models()
        mesh.shutdown_meshes()
        image.shutdown_images()
        gl3_surf.surf_shutdown()
        gl3_draw.shutdown_local()
        shaders.shutdown_shaders()
        if main.state.fbo_renderbuffer != 0:
            GL.glDeleteRenderbuffers(1, [main.state.fbo_renderbuffer])
        if main.state.fbo_texture != 0:
            GL.glDeleteTextures(1, [main.state.fbo_texture])
        if main.state.fbo != 0:
            GL.glDeleteFramebuffers(1, [main.state.fbo])
        main.state.fbo_renderbuffer = main.state.fbo_texture = main.state.fbo = 0
        main.state.fbo_bound = False
        main.state.fbo_width = main.state.fbo_height = -1

    batching.batch.clear()
    sdl.context.shutdown()
    # The C unloads the renderer here, so its state is zero when it's loaded
    # again; this module stays. The new context has nothing bound, and objects
    # with the old ones' ids would not be bound (a GLError on vid_restart).
    main.state.forget_bindings()
