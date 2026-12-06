"""gl1's window glue (Yamagi's gl1_sdl.c): the GL attributes for the
window, the GL 1.4 context, the vsync, the hardware gamma ramp and the
buffer swap.

Copyright (C) 2010 Yamagi Burmeister; (C) 1997-2001 Id Software, Inc.;
GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import OpenGL.GL as GL

from quake2.client.renderer import gl_context
from quake2.engine import printing, protocol
from quake2.engine.protocol import ERR_FATAL
from quake2.platform import windowing
from quake2.platform.windowing import Window, WindowError, WindowFlag

if TYPE_CHECKING:
    pass


def get_proc_address(name: str) -> Any:
    """A GL function, None if the driver hasn't it (PyOpenGL resolves them)."""
    function = getattr(GL, name, None)
    if function is None or not bool(function):
        return None
    return function


class Window:
    """The renderer's methods: The window's GL context and the frame's end."""

    def end_frame(self) -> None:
        """Draws the buffered 2D text and shows the frame."""
        self.buffer.apply()
        self.context.swap()

    def prepare_for_window(self) -> int:
        """Sets the GL attributes; the window's flags."""
        gl_context.set_window_attributes(int(self.cvars.r_msaa_samples.value))
        self.state.stencil = True
        return WindowFlag.OPENGL

    def set_vsync(self) -> None:
        self.context.set_vsync(self.cvars.r_vsync.value)

    def update_gamma(self) -> None:
        """vid_gamma as the display's gamma ramp (gl1 has no shader to do it)."""
        assert self.context.window is not None
        try:
            self.context.window.set_gamma_ramp(windowing.gamma_ramp(self.cvars.vid_gamma.value))
        except WindowError as err:
            printing.printf(f"Setting gamma failed: {err}\n")

    def init_context(self, window: Window) -> bool:
        """The window's context, which must be at least GL 1.4."""
        if window is None:
            printing.error(ERR_FATAL,
                           "RI_InitContext must not be called with NULL argument!")
            return False
        if not self.context.create(window, "RI_InitContext"):
            return False

        version = GL.glGetString(GL.GL_VERSION).decode("ascii", "ignore")
        try:
            major, minor = (int(x) for x in version.split(" ")[0].split(".")[:2])
        except ValueError:
            major, minor = 0, 0
        self.config.major_version, self.config.minor_version = major, minor
        if (major, minor) < (1, 4):
            printing.printf(f"RI_InitContext: Got an OpenGL version {major}.{minor} context - "
                            "need (at least) 1.4!\n")
            return False

        samples = self.context.msaa_samples(self.cvars.r_msaa_samples.value)
        if samples is not None:
            self.ri.cvar_set_value("r_msaa_samples", samples)
        self.set_vsync()
        if self.state.stencil and not self.context.has_stencil():
            self.state.stencil = False
        self.cvars.vid_gamma.modified = True  # the ramp is set at the next frame
        # the title has the renderer's name
        window.set_title(f"{protocol.APPNAME} {protocol.YQ2VERSION} - OpenGL 1.4")
        return True
