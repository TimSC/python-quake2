"""gl1's window glue (Yamagi's gl1_sdl.c): the GL attributes for the
window, the GL 1.4 context, the vsync, the hardware gamma ramp and the
buffer swap.

Copyright (C) 2010 Yamagi Burmeister; (C) 1997-2001 Id Software, Inc.;
GPL version 2 or later.
"""

from typing import Any

import OpenGL.GL as GL

from backends import windowing
from backends.windowing import Window, WindowError, WindowFlag
from client.refresh import gl_context
from client.refresh.gl1 import gl1_buffer, gl1_main
from common import clientserver
from common.header import common as common_h
from common.header import shared

context = gl_context.GLContext()


def end_frame() -> None:
    """Draws the buffered 2D text and shows the frame."""
    gl1_buffer.buffer.apply()
    context.swap()


def get_proc_address(name: str) -> Any:
    """A GL function, None if the driver hasn't it (PyOpenGL resolves them)."""
    function = getattr(GL, name, None)
    if function is None or not bool(function):
        return None
    return function


def prepare_for_window() -> int:
    """Sets the GL attributes; the window's flags."""
    gl_context.set_window_attributes(int(gl1_main.cvars.r_msaa_samples.value))
    gl1_main.state.stencil = True
    return WindowFlag.OPENGL


def set_vsync() -> None:
    context.set_vsync(gl1_main.cvars.r_vsync.value)


def update_gamma() -> None:
    """vid_gamma as the display's gamma ramp (gl1 has no shader to do it)."""
    assert context.window is not None
    try:
        context.window.set_gamma_ramp(windowing.gamma_ramp(gl1_main.cvars.vid_gamma.value))
    except WindowError as err:
        clientserver.printf(f"Setting gamma failed: {err}\n")


def init_context(window: Window) -> bool:
    """The window's context, which must be at least GL 1.4."""
    if window is None:
        clientserver.error(shared.ERR_FATAL,
                           "RI_InitContext must not be called with NULL argument!")
        return False
    if not context.create(window, "RI_InitContext"):
        return False

    version = GL.glGetString(GL.GL_VERSION).decode("ascii", "ignore")
    try:
        major, minor = (int(x) for x in version.split(" ")[0].split(".")[:2])
    except ValueError:
        major, minor = 0, 0
    gl1_main.config.major_version, gl1_main.config.minor_version = major, minor
    if (major, minor) < (1, 4):
        clientserver.printf(f"RI_InitContext: Got an OpenGL version {major}.{minor} context - "
                            "need (at least) 1.4!\n")
        return False

    context.check_msaa(gl1_main.cvars.r_msaa_samples.value)
    set_vsync()
    if gl1_main.state.stencil and not context.has_stencil():
        gl1_main.state.stencil = False
    gl1_main.cvars.vid_gamma.modified = True  # the ramp is set at the next frame
    # the title has the renderer's name
    window.set_title(f"{common_h.APPNAME} {common_h.YQ2VERSION} - OpenGL 1.4")
    return True
