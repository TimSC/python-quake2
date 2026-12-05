"""The gl1 renderer's start and shut down (from Yamagi's gl1_main.c): the
video mode, the OpenGL extensions and their cvars.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from enum import IntEnum
from typing import TYPE_CHECKING

import OpenGL.GL as GL

from quake2.client.renderer.files import pcx as files_pcx
from quake2.client.renderer.gl1 import (
    draw,
    image,
    lightmap,
    main,
    misc,
    model,
    qgl,
    sdl,
)
from quake2.client.renderer.gl1 import warp as gl1_warp
from quake2.engine import printing, protocol, text

if TYPE_CHECKING:
    from quake2.client.renderer.gl1.main import Gl1Renderer


class ModeResult(IntEnum):
    OK = 0
    INVALID_MODE = 1
    UNKNOWN = 2


def _try_mode(r: "Gl1Renderer", width: int, height: int, mode: float,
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


def set_mode(r: "Gl1Renderer") -> bool:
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
        printing.printf("ref_gl::R_SetMode() - invalid mode\n")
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


def _probe_extensions(r: "Gl1Renderer") -> None:
    extensions = r.config.extensions_string
    extension_functions = r.extensions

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
    r.config.point_parameters = _report(
        r.cvars.gl1_pointparameters.value,
        bool(extension_functions.point_parameterf and extension_functions.point_parameterfv))

    printing.printf(" - Paletted texture: ")
    if "GL_EXT_paletted_texture" in extensions and "GL_EXT_shared_texture_palette" in extensions:
        extension_functions.color_table = sdl.get_proc_address("glColorTableEXT")
    r.config.paletted_texture = _report(r.cvars.r_palettedtextures.value,
                                        bool(extension_functions.color_table))

    printing.printf(" - Anisotropic: ")
    if "GL_EXT_texture_filter_anisotropic" in extensions:
        r.config.anisotropic = True
        r.config.max_anisotropy = float(GL.glGetFloatv(qgl.GL_MAX_TEXTURE_MAX_ANISOTROPY_EXT))
        printing.printf(f"{int(r.config.max_anisotropy)}x\n")
    else:
        r.config.anisotropic = False
        r.config.max_anisotropy = 0.0
        printing.printf("Failed\n")

    printing.printf(" - Non power of two textures: ")
    r.config.npot_textures = main.NPOT_EXTENSION in extensions
    printing.printf("Okay\n" if r.config.npot_textures else "Failed\n")

    printing.printf(" - Multitexturing: ")
    if "GL_ARB_multitexture" in extensions:
        found = [sdl.get_proc_address("glActiveTexture"),
                 sdl.get_proc_address("glClientActiveTexture")]
        if not all(found):
            found = [sdl.get_proc_address("glActiveTextureARB"),
                     sdl.get_proc_address("glClientActiveTextureARB")]
        extension_functions.active_texture, extension_functions.client_active_texture = found
    r.config.multitexture = _report(
        r.cvars.gl1_multitexture.value,
        bool(extension_functions.active_texture and extension_functions.client_active_texture))

    # Tile-based rendering (gl1_tilerendering, for embedded and mobile GPUs):
    # copies of the lightmaps, so that one changed in the last frames isn't
    # used (needs multitexturing), and a whole clear each frame.
    printing.printf("Optimizations target: ")
    r.config.tile_rendering = bool(r.config.multitexture
                                   and r.cvars.gl1_tilerendering.value)
    printing.printf("SBC / embedded (TBR)\n" if r.config.tile_rendering
                    else "Desktop (IMR)\n")


def _version(version_string: str) -> tuple[int, int]:
    """The major and minor version at the start of the GL version (0, 0 if
    it isn't one)."""
    try:
        major, minor = (int(x) for x in version_string.split(" ")[0].split(".")[:2])
    except ValueError:
        return 0, 0
    return major, minor


def init(r: "Gl1Renderer") -> bool:
    printing.print_byte_order()
    # The C loads the renderer again for each vid_restart; this module stays
    # loaded, so what the C has zero (or as compiled) when it's loaded is
    # set again here: the halved turbulence table, the texture state (the
    # new context has multitexturing off), the config and the state.
    r.turbsin[:] = gl1_warp.load_turbsin()
    for j in range(256):
        r.turbsin[j] *= 0.5
    image.reset_texture_state(r)
    r.config = main.Config()
    r.state = main.State()

    printing.printf("Refresh: " + main.REF_VERSION + "\n")
    printing.printf("Client: " + protocol.YQ2VERSION + "\n\n")
    r.palette[:] = files_pcx.load_palette()
    main.register_cvars(r)
    r.extensions.reset()

    r.state.prev_mode = 4  # safe
    r.state.stereo_mode = int(r.cvars.gl1_stereo.value)
    if not set_mode(r):
        r.extensions.reset()
        printing.printf("ref_gl1::RI_Init - could not R_SetMode()\n")
        return False
    r.ri.menu_init()

    r.config.vendor_string = GL.glGetString(GL.GL_VENDOR).decode("ascii", "ignore")
    r.config.renderer_string = GL.glGetString(GL.GL_RENDERER).decode("ascii", "ignore")
    r.config.version_string = GL.glGetString(GL.GL_VERSION).decode("ascii", "ignore")
    r.config.extensions_string = GL.glGetString(GL.GL_EXTENSIONS).decode("ascii", "ignore")
    r.config.num_extensions = text.word_count(r.config.extensions_string)
    printing.printf("\nOpenGL features:\n")
    misc.print_strings(r, False)

    r.config.major_version, r.config.minor_version = _version(r.config.version_string)
    if r.config.major_version == 1 and r.config.minor_version < 4:
        r.extensions.reset()
        printing.printf("Support for OpenGL 1.4 is not available\n")
        return False

    printing.printf("\nProbing for OpenGL extensions:\n")
    _probe_extensions(r)

    main.reset_clear_color(r)
    misc.set_default_state(r)
    r.scraps.clear()
    image.init_images(r)
    model.init_models(r)
    misc.init_particle_texture(r)
    draw.init_local(r)
    r.buffer.reset()
    return True


def shutdown(r: "Gl1Renderer") -> None:
    for command in ("modellist", "screenshot", "imagelist", "gl_strings"):
        r.ri.remove_command(command)
    lightmap.free_lightmap_buffers(r)
    model.free_all_models(r)
    image.shutdown_images(r)
    r.context.shutdown()
    r.extensions.reset()
