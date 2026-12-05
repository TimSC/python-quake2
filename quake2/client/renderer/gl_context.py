"""What gl1 and gl3 share of their window glue (Yamagi's gl1_sdl.c and
gl3_sdl.c): the GL attributes they ask for, the context in the game's window,
the vsync and the buffer swap.

Copyright (C) 2010 Yamagi Burmeister; (C) 1997-2001 Id Software, Inc.;
GPL version 2 or later.
"""

import numpy as np
import OpenGL.GL as GL

from quake2.engine import printing
from quake2.engine.engine import engine
from quake2.platform import windowing
from quake2.platform.windowing import Window, WindowError, WindowFlag


def set_window_attributes(msaa_samples: int) -> None:
    """The attributes both renderers ask for: 8 bits a colour, a 24 bit depth
    buffer, 8 stencil bits, double buffering, and MSAA if asked for. pyglet
    takes any attributes here (it fails when the window is made), so the C's
    fallbacks for MSAA SDL refused aren't needed."""
    attributes = windowing.system.gl_attributes
    attributes.red_size = attributes.green_size = attributes.blue_size = 8
    attributes.depth_size = 24
    attributes.stencil_size = 8
    attributes.double_buffer = True
    attributes.multisample_buffers = 1 if msaa_samples else 0
    attributes.multisample_samples = msaa_samples


class GLContext:
    """A renderer's GL context: the game window's (pyglet makes it with the
    window)."""

    def __init__(self) -> None:
        self.window: Window | None = None
        self.vsync_active = False
        self.high_dpi_aware = False

    def create(self, window: Window, caller: str) -> bool:
        """Makes the window's context current; caller names the renderer's
        function in the error."""
        if window.native.context is None:
            printing.printf(f"{caller}: Creating OpenGL Context failed: "
                                "The specified window isn't an OpenGL window\n")
            return False
        window.make_current()
        self.window = window
        self.high_dpi_aware = bool(window.flags & WindowFlag.ALLOW_HIGHDPI)
        return True

    def check_msaa(self, asked: float) -> None:
        """r_msaa_samples is set to the samples the context got."""
        if asked and self.window is not None:
            engine.cvars.set_value("r_msaa_samples", self.window.multisample_samples)

    def has_stencil(self) -> bool:
        return self.window is not None and self.window.stencil_size >= 8

    def set_vsync(self, r_vsync: float) -> None:
        """r_vsync: 0 off, 1 on, 2 adaptive (normal vsync where there's none)."""
        assert self.window is not None
        interval = 1 if r_vsync == 1 else -1 if r_vsync == 2 else 0
        try:
            self.window.set_swap_interval(interval)
        except WindowError:
            if interval == -1:
                printing.printf("Failed to set adaptive vsync, reverting to normal vsync.\n")
                self.window.set_swap_interval(1)
        self.vsync_active = self.window.swap_interval != 0

    def is_vsync_active(self) -> bool:
        return self.vsync_active

    def drawable_size(self) -> tuple[int, int]:
        assert self.window is not None
        return self.window.drawable_size()

    def swap(self) -> None:
        assert self.window is not None
        self.window.swap()

    def shutdown(self) -> None:
        """Nothing to do: the context goes with its window, when the window
        closes."""


def read_screenshot(width: int, height: int) -> bytes:
    """The frame's RGB pixels, top row first (GL reads from the bottom)."""
    GL.glPixelStorei(GL.GL_PACK_ALIGNMENT, 1)
    pixels = GL.glReadPixels(0, 0, width, height, GL.GL_RGB, GL.GL_UNSIGNED_BYTE)
    return np.frombuffer(pixels, dtype=np.uint8).reshape(height, width * 3)[::-1].tobytes()
