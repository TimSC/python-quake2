"""The gl1 renderer's start and shut down (from Yamagi's gl1_main.c): the
OpenGL extensions and their cvars (the video mode is common/startup.py).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING

import OpenGL.GL as GL

from quake2.client.renderer.common import startup as common_startup
from quake2.client.renderer.files import pcx as files_pcx
from quake2.client.renderer.gl1 import (
    qgl,
    sdl,
)
from quake2.client.renderer.gl1 import state as gl1_state
from quake2.client.renderer.gl1 import warp as gl1_warp
from quake2.engine import printing, protocol
from quake2.shared import text

if TYPE_CHECKING:
    pass


def _report(cvar_value: float, available: bool) -> bool:
    """Whether an extension is used: when its cvar asks for it and it's
    there ("Okay"; "Failed" if not; "Disabled" without the cvar)."""
    if not cvar_value:
        printing.printf("Disabled\n")
        return False
    printing.printf("Okay\n" if available else "Failed\n")
    return available


def _version(version_string: str) -> tuple[int, int]:
    """The major and minor version at the start of the GL version (0, 0 if
    it isn't one)."""
    try:
        major, minor = (int(x) for x in version_string.split(" ")[0].split(".")[:2])
    except ValueError:
        return 0, 0
    return major, minor


class StartUp(common_startup.StartUp):
    """The renderer's methods: Starting the renderer and shutting it down."""

    def _probe_extensions(self) -> None:
        extensions = self.config.extensions_string
        extension_functions = self.extensions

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
        self.config.point_parameters = _report(
            self.cvars.gl1_pointparameters.value,
            bool(extension_functions.point_parameterf and extension_functions.point_parameterfv))

        printing.printf(" - Paletted texture: ")
        if ("GL_EXT_paletted_texture" in extensions
            and "GL_EXT_shared_texture_palette" in extensions):
            extension_functions.color_table = sdl.get_proc_address("glColorTableEXT")
        self.config.paletted_texture = _report(self.cvars.r_palettedtextures.value,
                                               bool(extension_functions.color_table))

        printing.printf(" - Anisotropic: ")
        if "GL_EXT_texture_filter_anisotropic" in extensions:
            self.config.anisotropic = True
            self.config.max_anisotropy = float(
                GL.glGetFloatv(qgl.GL_MAX_TEXTURE_MAX_ANISOTROPY_EXT))
            printing.printf(f"{int(self.config.max_anisotropy)}x\n")
        else:
            self.config.anisotropic = False
            self.config.max_anisotropy = 0.0
            printing.printf("Failed\n")

        printing.printf(" - Non power of two textures: ")
        self.config.npot_textures = gl1_state.NPOT_EXTENSION in extensions
        printing.printf("Okay\n" if self.config.npot_textures else "Failed\n")

        printing.printf(" - Multitexturing: ")
        if "GL_ARB_multitexture" in extensions:
            found = [sdl.get_proc_address("glActiveTexture"),
                     sdl.get_proc_address("glClientActiveTexture")]
            if not all(found):
                found = [sdl.get_proc_address("glActiveTextureARB"),
                         sdl.get_proc_address("glClientActiveTextureARB")]
            extension_functions.active_texture, extension_functions.client_active_texture = found
        self.config.multitexture = _report(
            self.cvars.gl1_multitexture.value,
            bool(extension_functions.active_texture and extension_functions.client_active_texture))

        # Tile-based rendering (gl1_tilerendering, for embedded and mobile GPUs):
        # copies of the lightmaps, so that one changed in the last frames isn't
        # used (needs multitexturing), and a whole clear each frame.
        printing.printf("Optimizations target: ")
        self.config.tile_rendering = bool(self.config.multitexture
                                          and self.cvars.gl1_tilerendering.value)
        printing.printf("SBC / embedded (TBR)\n" if self.config.tile_rendering
                        else "Desktop (IMR)\n")

    def init(self) -> bool:
        printing.print_byte_order()
        # The C loads the renderer again for each vid_restart; this module stays
        # loaded, so what the C has zero (or as compiled) when it's loaded is
        # set again here: the halved turbulence table, the texture state (the
        # new context has multitexturing off), the config and the state.
        self.turbsin[:] = gl1_warp.load_turbsin()
        for j in range(256):
            self.turbsin[j] *= 0.5
        self.reset_texture_state()
        self.config = gl1_state.Config()
        self.state = gl1_state.State()

        printing.printf("Refresh: " + gl1_state.REF_VERSION + "\n")
        printing.printf("Client: " + protocol.YQ2VERSION + "\n\n")
        self.palette[:] = files_pcx.load_palette(self.ri.load_file)
        self.register_cvars()
        self.extensions.reset()

        self.state.prev_mode = 4  # safe
        self.state.stereo_mode = int(self.cvars.gl1_stereo.value)
        if not self.set_mode():
            self.extensions.reset()
            printing.printf("ref_gl1::RI_Init - could not R_SetMode()\n")
            return False
        self.ri.menu_init()

        self.config.vendor_string = GL.glGetString(GL.GL_VENDOR).decode("ascii", "ignore")
        self.config.renderer_string = GL.glGetString(GL.GL_RENDERER).decode("ascii", "ignore")
        self.config.version_string = GL.glGetString(GL.GL_VERSION).decode("ascii", "ignore")
        self.config.extensions_string = GL.glGetString(GL.GL_EXTENSIONS).decode("ascii", "ignore")
        self.config.num_extensions = text.word_count(self.config.extensions_string)
        printing.printf("\nOpenGL features:\n")
        self.print_strings(False)

        self.config.major_version, self.config.minor_version = _version(self.config.version_string)
        if self.config.major_version == 1 and self.config.minor_version < 4:
            self.extensions.reset()
            printing.printf("Support for OpenGL 1.4 is not available\n")
            return False

        printing.printf("\nProbing for OpenGL extensions:\n")
        self._probe_extensions()

        self.reset_clear_color()
        self.set_default_state()
        self.scraps.clear()
        self.init_images()
        self.init_models()
        self.init_particle_texture()
        self.init_local()
        self.buffer.reset()
        return True

    def shutdown(self) -> None:
        for command in ("modellist", "screenshot", "imagelist", "gl_strings"):
            self.ri.remove_command(command)
        self.free_lightmap_buffers()
        self.free_all_models()
        self.shutdown_images()
        self.context.shutdown()
        self.extensions.reset()
