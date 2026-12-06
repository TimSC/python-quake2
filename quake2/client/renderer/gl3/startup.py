"""The gl3 renderer's start and shut down (from Yamagi's gl3_main.c): the
video mode, the OpenGL information and the shaders.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from enum import IntEnum
from typing import TYPE_CHECKING

import OpenGL.GL as GL
from OpenGL.GL.EXT.texture_filter_anisotropic import GL_MAX_TEXTURE_MAX_ANISOTROPY_EXT

from quake2.client.renderer.files import pcx as files_pcx
from quake2.client.renderer.gl3 import state as local
from quake2.engine import printing, protocol

if TYPE_CHECKING:
    pass


class ModeResult(IntEnum):
    OK = 0
    INVALID_MODE = 1
    UNKNOWN = 2


class StartUp:
    """The renderer's methods: Starting the renderer and shutting it down."""

    def _try_mode(self, width: int, height: int, mode: float,
                  fullscreen: int) -> tuple[ModeResult, int, int]:
        """Makes the window in the mode (-1: the given size; -2: the desktop's),
        and the drawable's size."""
        printing.printf(f"Setting mode {int(mode)}:")
        if mode >= 0:
            ok, w, h = self.ri.mode_info(int(mode))
            if not ok:
                printing.printf(" invalid mode\n")
                return ModeResult.INVALID_MODE, width, height
            width, height = w, h
        if mode == -2:
            ok, w, h = self.ri.desktop_mode()
            if not ok:
                printing.printf(" can't detect mode\n")
                return ModeResult.INVALID_MODE, width, height
            width, height = w, h
        printing.printf(f" {width}x{height} (vid_fullscreen {int(fullscreen)})\n")

        if not self.ri.init_graphics(int(fullscreen), width, height):
            return ModeResult.INVALID_MODE, width, height
        if mode == -2 or fullscreen:
            self.state.bind_vbo(0)

        # The renderer has the size twice: the client's (in the refdef) and
        # vid's. They are the same: the window's size goes to the client, which
        # puts it in the refdef. But with high DPI the drawable can differ from
        # the size asked for, and is known only now that there's a context, so
        # vid takes the drawable's size as the client does. A fullscreen window
        # (vid_fullscreen 2) takes it only for the desktop's mode; otherwise it
        # would scale every mode to the window.
        if self.context.high_dpi_aware:
            if self.cvars.vid_fullscreen.value != 2 or self.cvars.r_mode.value == -2:
                width, height = self.context.drawable_size()
        return ModeResult.OK, width, height

    def set_mode(self) -> bool:
        """The window in r_mode; else without multisampling; else in the last
        mode that worked."""
        vid = self.vid
        fullscreen = int(self.cvars.vid_fullscreen.value)
        r_mode = self.cvars.r_mode
        # mode -1 takes the custom size
        vid.width = int(self.cvars.r_customwidth.value)
        vid.height = int(self.cvars.r_customheight.value)

        result, vid.width, vid.height = self._try_mode(vid.width, vid.height, r_mode.value,
                                                       fullscreen)
        if result == ModeResult.OK:
            # 4: safe for a custom mode
            self.state.prev_mode = 4 if r_mode.value == -1 else int(r_mode.value)
            return True

        if result == ModeResult.INVALID_MODE:
            printing.printf("ref_gl3::GL3_SetMode() - invalid mode\n")
            msaa = self.cvars.r_msaa_samples
            if msaa.value != 0.0:
                printing.printf(f"gl_msaa_samples was {int(msaa.value)} - will try again "
                                "with gl_msaa_samples = 0\n")
                self.ri.cvar_set_value("r_msaa_samples", 0.0)
                msaa.modified = False
                result, vid.width, vid.height = self._try_mode(vid.width, vid.height, r_mode.value,
                                                               0)
                if result == ModeResult.OK:
                    return True
            if r_mode.value == self.state.prev_mode:
                # trying again would crash anyway (it already failed in the safe mode)
                return False
            self.ri.cvar_set_value("r_mode", self.state.prev_mode)
            r_mode.modified = False

        # back to something safe
        result, vid.width, vid.height = self._try_mode(vid.width, vid.height, self.state.prev_mode,
                                                       0)
        if result != ModeResult.OK:
            printing.printf("ref_gl3::GL3_SetMode() - could not revert to safe mode\n")
            return False
        return True

    def init(self) -> bool:
        printing.print_byte_order()
        printing.printf("Refresh: " + local.REF_VERSION + "\n")
        printing.printf("Client: " + protocol.YQ2VERSION + "\n\n")

        self.palette[:] = files_pcx.load_palette(self.ri.load_file)
        self.batch.reset()
        self.register_cvars()

        self.state.prev_mode = 4  # safe
        if not self.set_mode():
            printing.printf("ref_gl3::R_Init() - could not R_SetMode()\n")
            return False
        self.ri.menu_init()

        self.config.vendor_string = GL.glGetString(GL.GL_VENDOR).decode("ascii", "replace")
        self.config.renderer_string = GL.glGetString(GL.GL_RENDERER).decode("ascii", "replace")
        self.config.version_string = GL.glGetString(GL.GL_VERSION).decode("ascii", "replace")
        self.config.glsl_version_string = GL.glGetString(
            GL.GL_SHADING_LANGUAGE_VERSION).decode("ascii", "replace")
        printing.printf("\nOpenGL features:\n")
        self.print_strings(False)

        printing.printf("\nProbing for OpenGL extensions:\n")
        printing.printf(" - Anisotropic Filtering: ")
        if self.config.anisotropic:
            self.config.max_anisotropy = float(GL.glGetFloatv(GL_MAX_TEXTURE_MAX_ANISOTROPY_EXT))
            printing.printf(f"Max level: {int(self.config.max_anisotropy)}x\n")
        else:
            self.config.max_anisotropy = 0.0
            printing.printf("Not supported\n")
        if self.config.debug_output:
            printing.printf(" - OpenGL Debug Output: Supported ")
            debug_context = self.cvars.gl3_debugcontext.value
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
                self.state.lightmap_texture_ids[i][j] = int(ids[i * per_lightmap + j])

        local.reset_clear_color()
        self.set_default_state()
        if self.init_shaders():
            printing.printf("Loading shaders succeeded.\n")
        else:
            printing.printf("Loading shaders failed.\n")
            return False

        self.models.registration_sequence = 1
        self.scrap_init()
        self.init_models()
        self.init_particle_texture()
        self.init_local()
        self.surf_init()

        # its texture and renderbuffer are made in setup_gl, at the view's size
        self.state.fbo = GL.glGenFramebuffers(1)
        self.state.fbo_width = self.state.fbo_height = -1
        printing.printf("\n")
        return True

    def shutdown(self) -> None:
        for command in ("modellist", "screenshot", "imagelist", "gl_strings"):
            self.ri.remove_command(command)

        # the GL objects only exist if the context did (and with it the shaders)
        if self.state.shaders.two_d.program != 0:
            self.free_all_models()
            self.shutdown_meshes()
            self.shutdown_images()
            self.surf_shutdown()
            self.shutdown_local()
            self.shutdown_shaders()
            if self.state.fbo_renderbuffer != 0:
                GL.glDeleteRenderbuffers(1, [self.state.fbo_renderbuffer])
            if self.state.fbo_texture != 0:
                GL.glDeleteTextures(1, [self.state.fbo_texture])
            if self.state.fbo != 0:
                GL.glDeleteFramebuffers(1, [self.state.fbo])
            self.state.fbo_renderbuffer = self.state.fbo_texture = self.state.fbo = 0
            self.state.fbo_bound = False
            self.state.fbo_width = self.state.fbo_height = -1

        self.batch.clear()
        self.context.shutdown()
