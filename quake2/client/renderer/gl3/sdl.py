"""gl3's window glue (Yamagi's gl3_sdl.c): the GL attributes for a 3.2
core context, the context's checks and extensions, the debug output, the
vsync and the buffer swap.

Copyright (C) 2010 Yamagi Burmeister; (C) 1997-2001 Id Software, Inc.;
GPL version 2 or later.
"""

import ctypes
from typing import TYPE_CHECKING

import OpenGL.GL as GL
from OpenGL.GL.ARB import debug_output

from quake2.client.renderer import gl_context
from quake2.engine import printing, protocol
from quake2.engine.protocol import ERR_FATAL
from quake2.platform import windowing
from quake2.platform.windowing import GLProfile, Window, WindowFlag
from quake2.shared.game_api import CVAR_ARCHIVE

if TYPE_CHECKING:
    pass

# not every GL header has it (the same value in GLES 3.2)
DEBUG_SEVERITY_NOTIFICATION = 0x826B

DEBUG_SOURCES = ("API", "WINDOW_SYSTEM", "SHADER_COMPILER", "THIRD_PARTY", "APPLICATION",
                 "OTHER")
DEBUG_TYPES = ("ERROR", "DEPRECATED_BEHAVIOR", "UNDEFINED_BEHAVIOR", "PORTABILITY",
               "PERFORMANCE", "OTHER")
DEBUG_SEVERITIES = {
    debug_output.GL_DEBUG_SEVERITY_HIGH_ARB: "High",
    debug_output.GL_DEBUG_SEVERITY_MEDIUM_ARB: "Medium",
    debug_output.GL_DEBUG_SEVERITY_LOW_ARB: "Low",
}


def _debug_name(value: int, names: tuple[str, ...], kind: str) -> str:
    for name in names:
        if value == getattr(debug_output, f"GL_DEBUG_{kind}_{name}_ARB"):
            return name
    return "Unknown"


def debug_callback(source: int, type_: int, id_: int, severity: int, length: int,
                   message: int, user_param: int) -> None:
    """Prints the driver's debug messages (only with gl3_debugcontext)."""
    if severity == DEBUG_SEVERITY_NOTIFICATION:
        return
    text = ctypes.string_at(message, length).decode("latin-1")
    printing.printf(f"GLDBG Source: {_debug_name(source, DEBUG_SOURCES, 'SOURCE')} "
                    f"Type: {_debug_name(type_, DEBUG_TYPES, 'TYPE')} "
                    f"Severity: {DEBUG_SEVERITIES.get(severity, 'Unknown')}: {text}\n")


class Window:
    """The renderer's methods: The window's GL context and the frame's end."""

    def swap_window(self) -> None:
        self.context.swap()

    def set_vsync(self) -> None:
        self.context.set_vsync(self.cvars.r_vsync.value)

    def prepare_for_window(self) -> int:
        """Sets the GL attributes for a 3.2 core, forward compatible context; the
        window's flags."""
        # pyglet loads libGL: gl3_libgl is registered (it is archived) but not used
        self.ri.cvar_get("gl3_libgl", "", CVAR_ARCHIVE)
        gl_context.set_window_attributes(int(self.cvars.r_msaa_samples.value))
        self.config.stencil = True
        attributes = windowing.system.gl_attributes
        attributes.major_version, attributes.minor_version = 3, 2
        attributes.profile = GLProfile.CORE
        attributes.forward_compatible = True
        debug = self.cvars.gl3_debugcontext
        attributes.debug = bool(debug is not None and debug.value)
        return WindowFlag.OPENGL

    def init_context(self, window: Window) -> bool:
        """The window's context, which must be at least GL 3.2."""

        if window is None:
            printing.error(ERR_FATAL,
                           "R_InitContext() must not be called with NULL argument!")
            return False
        if not self.context.create(window, "GL3_InitContext()"):
            return False
        samples = self.context.msaa_samples(self.cvars.r_msaa_samples.value)
        if samples is not None:
            self.ri.cvar_set_value("r_msaa_samples", samples)
        if self.config.stencil and not self.context.has_stencil():
            self.config.stencil = False
        self.set_vsync()

        major = GL.glGetIntegerv(GL.GL_MAJOR_VERSION)
        minor = GL.glGetIntegerv(GL.GL_MINOR_VERSION)
        if (major, minor) < (3, 2):
            printing.printf(
                f"GL3_InitContext(): ERROR: glad only got GL version {major}.{minor}!\n")
            return False
        # the C loads its GL functions with glad; PyOpenGL has them
        printing.printf("Successfully loaded OpenGL function pointers using glad, got version "
                        f"{major}.{minor}!\n")

        # pyglet can give a compatibility context on Windows though core was asked
        # for: there gl_PointCoord needs point sprites on, or the round particles'
        # shader discards every fragment (core contexts always have them, and
        # GL_POINT_SPRITE is an error there)
        if not GL.glGetIntegerv(GL.GL_CONTEXT_PROFILE_MASK) & GL.GL_CONTEXT_CORE_PROFILE_BIT:
            GL.glEnable(GL.GL_POINT_SPRITE)

        count = GL.glGetIntegerv(GL.GL_NUM_EXTENSIONS)
        extensions = {GL.glGetStringi(GL.GL_EXTENSIONS, i).decode("ascii") for i in range(count)}
        config = self.config
        config.debug_output = "GL_ARB_debug_output" in extensions
        config.anisotropic = "GL_EXT_texture_filter_anisotropic" in extensions
        config.major_version, config.minor_version = major, minor

        debug = self.cvars.gl3_debugcontext
        if debug is not None and debug.value and config.debug_output:
            self.debug_callback = debug_output.GLDEBUGPROCARB(debug_callback)
            debug_output.glDebugMessageCallbackARB(self.debug_callback, None)
            GL.glEnable(debug_output.GL_DEBUG_OUTPUT_SYNCHRONOUS_ARB)

        # the title has the renderer's name
        window.set_title(f"{protocol.APPNAME} {protocol.YQ2VERSION} - OpenGL 3.2")
        return True
