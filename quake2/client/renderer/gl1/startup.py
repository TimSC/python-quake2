"""The gl1 renderer's start and shut down (from Yamagi's gl1_main.c): the
video mode, the OpenGL extensions and their cvars.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from enum import IntEnum

import OpenGL.GL as GL

from quake2.client.renderer.files import pcx as files_pcx
from quake2.client.renderer.gl1 import (
    buffer,
    draw,
    image,
    lightmap,
    main,
    misc,
    model,
    qgl,
    scrap,
    sdl,
)
from quake2.client.renderer.gl1 import warp as gl1_warp
from quake2.engine import printing, protocol, text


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
        printing.printf("ref_gl::R_SetMode() - invalid mode\n")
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
        printing.printf("ref_gl::R_SetMode() - could not revert to safe mode\n")
        return False
    return True


def _report(cvar_value: float, available: bool) -> bool:
    """Whether an extension is used: when its cvar asks for it and it's
    there ("Okay"; "Failed" if not; "Disabled" without the cvar)."""
    if not cvar_value:
        printing.printf("Disabled\n")
        return False
    printing.printf("Okay\n" if available else "Failed\n")
    return available


def _probe_extensions() -> None:
    extensions = main.config.extensions_string
    extension_functions = qgl.extensions

    printing.printf(" - Point parameters: ")
    # should exist for all OpenGL 1.4 hardware
    if "GL_ARB_point_parameters" in extensions or "GL_EXT_point_parameters" in extensions:
        found = [sdl.get_proc_address("glPointParameterf"),
                 sdl.get_proc_address("glPointParameterfv")]
        if not all(found):
            found = [sdl.get_proc_address("glPointParameterfARB"),
                     sdl.get_proc_address("glPointParameterfvARB")]
        if not all(found):
            found = [sdl.get_proc_address("glPointParameterfEXT"),
                     sdl.get_proc_address("glPointParameterfvEXT")]
        extension_functions.point_parameterf, extension_functions.point_parameterfv = found
    main.config.point_parameters = _report(
        main.cvars.gl1_pointparameters.value,
        bool(extension_functions.point_parameterf and extension_functions.point_parameterfv))

    printing.printf(" - Paletted texture: ")
    if "GL_EXT_paletted_texture" in extensions and "GL_EXT_shared_texture_palette" in extensions:
        extension_functions.color_table = sdl.get_proc_address("glColorTableEXT")
    main.config.paletted_texture = _report(main.cvars.r_palettedtextures.value,
                                      bool(extension_functions.color_table))

    printing.printf(" - Anisotropic: ")
    if "GL_EXT_texture_filter_anisotropic" in extensions:
        main.config.anisotropic = True
        main.config.max_anisotropy = float(GL.glGetFloatv(qgl.GL_MAX_TEXTURE_MAX_ANISOTROPY_EXT))
        printing.printf(f"{int(main.config.max_anisotropy)}x\n")
    else:
        main.config.anisotropic = False
        main.config.max_anisotropy = 0.0
        printing.printf("Failed\n")

    printing.printf(" - Non power of two textures: ")
    main.config.npot_textures = main.NPOT_EXTENSION in extensions
    printing.printf("Okay\n" if main.config.npot_textures else "Failed\n")

    printing.printf(" - Multitexturing: ")
    if "GL_ARB_multitexture" in extensions:
        found = [sdl.get_proc_address("glActiveTexture"),
                 sdl.get_proc_address("glClientActiveTexture")]
        if not all(found):
            found = [sdl.get_proc_address("glActiveTextureARB"),
                     sdl.get_proc_address("glClientActiveTextureARB")]
        extension_functions.active_texture, extension_functions.client_active_texture = found
    main.config.multitexture = _report(
        main.cvars.gl1_multitexture.value,
        bool(extension_functions.active_texture and extension_functions.client_active_texture))

    # Tile-based rendering (gl1_tilerendering, for embedded and mobile GPUs):
    # copies of the lightmaps, so that one changed in the last frames isn't
    # used (needs multitexturing), and a whole clear each frame.
    printing.printf("Optimizations target: ")
    main.config.tile_rendering = bool(main.config.multitexture
                                      and main.cvars.gl1_tilerendering.value)
    printing.printf("SBC / embedded (TBR)\n" if main.config.tile_rendering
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
    printing.print_byte_order()
    # The C loads the renderer again for each vid_restart; this module stays
    # loaded, so what the C has zero (or as compiled) when it's loaded is
    # set again here: the halved turbulence table, the texture state (the
    # new context has multitexturing off), the config and the state.
    gl1_warp.turbsin[:] = gl1_warp.load_turbsin()
    for j in range(256):
        gl1_warp.turbsin[j] *= 0.5
    image.reset_texture_state()
    main.config = main.Config()
    main.state = main.State()

    printing.printf("Refresh: " + main.REF_VERSION + "\n")
    printing.printf("Client: " + protocol.YQ2VERSION + "\n\n")
    image.palette[:] = files_pcx.load_palette()
    main.register_cvars()
    qgl.extensions.reset()

    main.state.prev_mode = 4  # safe
    main.state.stereo_mode = int(main.cvars.gl1_stereo.value)
    if not set_mode():
        qgl.extensions.reset()
        printing.printf("ref_gl1::RI_Init - could not R_SetMode()\n")
        return False
    main.ri.menu_init()

    main.config.vendor_string = GL.glGetString(GL.GL_VENDOR).decode("ascii", "ignore")
    main.config.renderer_string = GL.glGetString(GL.GL_RENDERER).decode("ascii", "ignore")
    main.config.version_string = GL.glGetString(GL.GL_VERSION).decode("ascii", "ignore")
    main.config.extensions_string = GL.glGetString(GL.GL_EXTENSIONS).decode("ascii", "ignore")
    main.config.num_extensions = text.word_count(main.config.extensions_string)
    printing.printf("\nOpenGL features:\n")
    misc.print_strings(False)

    main.config.major_version, main.config.minor_version = _version(main.config.version_string)
    if main.config.major_version == 1 and main.config.minor_version < 4:
        qgl.extensions.reset()
        printing.printf("Support for OpenGL 1.4 is not available\n")
        return False

    printing.printf("\nProbing for OpenGL extensions:\n")
    _probe_extensions()

    main.reset_clear_color()
    misc.set_default_state()
    scrap.scraps.clear()
    image.init_images()
    model.init_models()
    misc.init_particle_texture()
    draw.init_local()
    buffer.buffer.reset()
    return True


def shutdown() -> None:
    for command in ("modellist", "screenshot", "imagelist", "gl_strings"):
        main.ri.remove_command(command)
    lightmap.free_lightmap_buffers()
    model.free_all_models()
    image.shutdown_images()
    sdl.context.shutdown()
    qgl.extensions.reset()
