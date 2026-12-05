"""gl1's window glue (Yamagi's gl1_sdl.c): the GL attributes for the
window, the GL 1.4 context, the vsync, the hardware gamma ramp and the
buffer swap.

Copyright (C) 2010 Yamagi Burmeister; (C) 1997-2001 Id Software, Inc.;
GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import OpenGL.GL as GL

from quake2.client.renderer import gl_context
from quake2.engine import printing, protocol, shared
from quake2.platform import windowing
from quake2.platform.windowing import Window, WindowError, WindowFlag

if TYPE_CHECKING:
    from quake2.client.renderer.gl1.main import Gl1Renderer


def end_frame(r: "Gl1Renderer") -> None:
    """Draws the buffered 2D text and shows the frame."""
    r.buffer.apply()
    r.context.swap()


def get_proc_address(name: str) -> Any:
    """A GL function, None if the driver hasn't it (PyOpenGL resolves them)."""
    function = getattr(GL, name, None)
    if function is None or not bool(function):
        return None
    return function


def prepare_for_window(r: "Gl1Renderer") -> int:
    """Sets the GL attributes; the window's flags."""
    gl_context.set_window_attributes(int(r.cvars.r_msaa_samples.value))
    r.state.stencil = True
    return WindowFlag.OPENGL


def set_vsync(r: "Gl1Renderer") -> None:
    r.context.set_vsync(r.cvars.r_vsync.value)


def update_gamma(r: "Gl1Renderer") -> None:
    """vid_gamma as the display's gamma ramp (gl1 has no shader to do it)."""
    assert r.context.window is not None
    try:
        r.context.window.set_gamma_ramp(windowing.gamma_ramp(r.cvars.vid_gamma.value))
    except WindowError as err:
        printing.printf(f"Setting gamma failed: {err}\n")


def init_context(r: "Gl1Renderer", window: Window) -> bool:
    """The window's context, which must be at least GL 1.4."""
    if window is None:
        printing.error(shared.ERR_FATAL,
                       "RI_InitContext must not be called with NULL argument!")
        return False
    if not r.context.create(window, "RI_InitContext"):
        return False

    version = GL.glGetString(GL.GL_VERSION).decode("ascii", "ignore")
    try:
        major, minor = (int(x) for x in version.split(" ")[0].split(".")[:2])
    except ValueError:
        major, minor = 0, 0
    r.config.major_version, r.config.minor_version = major, minor
    if (major, minor) < (1, 4):
        printing.printf(f"RI_InitContext: Got an OpenGL version {major}.{minor} context - "
                        "need (at least) 1.4!\n")
        return False

    r.context.check_msaa(r.cvars.r_msaa_samples.value)
    set_vsync(r)
    if r.state.stencil and not r.context.has_stencil():
        r.state.stencil = False
    r.cvars.vid_gamma.modified = True  # the ramp is set at the next frame
    # the title has the renderer's name
    window.set_title(f"{protocol.APPNAME} {protocol.YQ2VERSION} - OpenGL 1.4")
    return True
