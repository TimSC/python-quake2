"""gl1's window glue (Yamagi's gl1_sdl.c): the GL attributes for the
window, the GL 1.4 context, the vsync, the hardware gamma ramp and the
buffer swap.

Copyright (C) 2010 Yamagi Burmeister; (C) 1997-2001 Id Software, Inc.;
GPL version 2 or later.
"""

from typing import Any

import OpenGL.GL as GL

from quake2.client.renderer import gl_context
from quake2.client.renderer.gl1 import buffer, main
from quake2.engine import printing, protocol, shared
from quake2.platform import windowing
from quake2.platform.windowing import Window, WindowError, WindowFlag

context = gl_context.GLContext()


def end_frame() -> None:
    """Draws the buffered 2D text and shows the frame."""
    buffer.buffer.apply()
    context.swap()


def get_proc_address(name: str) -> Any:
    """A GL function, None if the driver hasn't it (PyOpenGL resolves them)."""
    function = getattr(GL, name, None)
    if function is None or not bool(function):
        return None
    return function


def prepare_for_window() -> int:
    """Sets the GL attributes; the window's flags."""
    gl_context.set_window_attributes(int(main.cvars.r_msaa_samples.value))
    main.state.stencil = True
    return WindowFlag.OPENGL


def set_vsync() -> None:
    context.set_vsync(main.cvars.r_vsync.value)


def update_gamma() -> None:
    """vid_gamma as the display's gamma ramp (gl1 has no shader to do it)."""
    assert context.window is not None
    try:
        context.window.set_gamma_ramp(windowing.gamma_ramp(main.cvars.vid_gamma.value))
    except WindowError as err:
        printing.printf(f"Setting gamma failed: {err}\n")


def init_context(window: Window) -> bool:
    """The window's context, which must be at least GL 1.4."""
    if window is None:
        printing.error(shared.ERR_FATAL,
                           "RI_InitContext must not be called with NULL argument!")
        return False
    if not context.create(window, "RI_InitContext"):
        return False

    version = GL.glGetString(GL.GL_VERSION).decode("ascii", "ignore")
    try:
        major, minor = (int(x) for x in version.split(" ")[0].split(".")[:2])
    except ValueError:
        major, minor = 0, 0
    main.config.major_version, main.config.minor_version = major, minor
    if (major, minor) < (1, 4):
        printing.printf(f"RI_InitContext: Got an OpenGL version {major}.{minor} context - "
                            "need (at least) 1.4!\n")
        return False

    context.check_msaa(main.cvars.r_msaa_samples.value)
    set_vsync()
    if main.state.stencil and not context.has_stencil():
        main.state.stencil = False
    main.cvars.vid_gamma.modified = True  # the ramp is set at the next frame
    # the title has the renderer's name
    window.set_title(f"{protocol.APPNAME} {protocol.YQ2VERSION} - OpenGL 1.4")
    return True
