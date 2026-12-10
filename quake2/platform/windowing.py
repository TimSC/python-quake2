"""The window system, over pyglet: displays and their modes, the game's
window and its GL context (or, for the Vulkan renderer, its native window
handles), the input events, the clipboard and the X11 gamma ramp.

Yamagi's C does this with SDL 2; the behaviour kept from it is noted where
it matters (the window position, the display modes, the event order). The
differences:
 - pyglet creates the GL context with the window, so the GL attributes are
   read when the window is created;
 - pyglet reports key symbols, not scancodes: the scancodes come from the
   symbol through a US layout table;
 - adaptive vsync (swap interval -1) isn't supported.
Sound is not here: it is OpenAL (client/sound/openal.py).
"""

import ctypes
import os
import sys
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from enum import IntEnum, IntFlag
from typing import Any

import pyglet

# pyglet's hidden shadow window would make an extra GL context, and its GL
# error checks would trip over errors left by the renderers' PyOpenGL calls
pyglet.options["shadow_window"] = False
pyglet.options["debug_gl"] = False

import pyglet.window  # noqa: E402 (after the options)
from pyglet.display.base import Canvas  # noqa: E402
from pyglet.window import key as pyglet_key  # noqa: E402
from pyglet.window import mouse as pyglet_mouse  # noqa: E402

from quake2.platform.keys import Keycode, KeyMod, MouseButton, Scancode  # noqa: E402

if sys.platform == "win32":
    from pyglet.libs.win32 import _user32
    from pyglet.libs.win32 import constants as win32
    from pyglet.window.win32 import Win32EventHandler


class WindowError(Exception):
    """The window system couldn't do what was asked (SDL_GetError's text)."""


class WindowFlag(IntFlag):
    """How a window is made (SDL's values)."""

    NONE = 0
    OPENGL = 0x0002
    ALLOW_HIGHDPI = 0x2000
    VULKAN = 0x10000000  # no GL context: the renderer presents with Vulkan


class Fullscreen(IntEnum):
    """vid_fullscreen's values."""

    WINDOWED = 0
    EXCLUSIVE = 1  # at the window's size, the display's mode changed
    DESKTOP = 2  # at the desktop's size


class GLProfile(IntEnum):
    COMPATIBILITY = 0  # no profile asked for: the driver's compatibility context
    CORE = 1
    ES = 2


@dataclass(slots=True)
class GLAttributes:
    """The GL context the next window gets (SDL_GL_SetAttribute's, with SDL's
    defaults)."""

    red_size: int = 3
    green_size: int = 3
    blue_size: int = 2
    alpha_size: int = 0
    depth_size: int = 16
    stencil_size: int = 0
    double_buffer: bool = True
    multisample_buffers: int = 0
    multisample_samples: int = 0
    major_version: int = 2
    minor_version: int = 1
    profile: GLProfile = GLProfile.COMPATIBILITY
    forward_compatible: bool = False
    debug: bool = False

    def config(self) -> pyglet.gl.Config:
        kwargs: dict[str, Any] = dict(
            red_size=self.red_size, green_size=self.green_size, blue_size=self.blue_size,
            alpha_size=self.alpha_size, double_buffer=self.double_buffer,
            depth_size=self.depth_size, stencil_size=self.stencil_size,
            sample_buffers=self.multisample_buffers, samples=self.multisample_samples,
            forward_compatible=self.forward_compatible, debug=self.debug,
        )
        if self.profile == GLProfile.CORE:
            kwargs.update(major_version=self.major_version, minor_version=self.minor_version,
                          opengl_api="gl")  # pyglet asks for a core profile with "gl"
        elif self.profile == GLProfile.ES:
            kwargs.update(major_version=self.major_version, minor_version=self.minor_version,
                          opengl_api="gles")
        else:
            # as SDL without a profile: no version is asked for under 3, so the
            # driver gives its compatibility context
            if self.major_version >= 3:
                kwargs.update(major_version=self.major_version,
                              minor_version=self.minor_version)
            kwargs["opengl_api"] = "compatibility"
        return pyglet.gl.Config(**kwargs)


@dataclass(slots=True, frozen=True)
class DisplayMode:
    width: int
    height: int
    refresh_rate: int  # Hz, 0 if unknown


# The events, in the order the window had them

class WindowEventKind(IntEnum):
    SHOWN = 1
    HIDDEN = 2
    MOVED = 4
    SIZE_CHANGED = 6
    FOCUS_GAINED = 12
    FOCUS_LOST = 13


@dataclass(slots=True)
class KeyEvent:
    down: bool
    keycode: int  # a Keycode, or the key's character
    scancode: Scancode
    mod: KeyMod  # the modifiers after this key


@dataclass(slots=True)
class TextEvent:
    text: str


@dataclass(slots=True)
class MouseMotionEvent:
    x: int  # from the window's top left
    y: int
    dx: int  # y grows downwards
    dy: int


@dataclass(slots=True)
class MouseButtonEvent:
    down: bool
    button: int  # a MouseButton, 0 for the others
    x: int
    y: int


@dataclass(slots=True)
class MouseWheelEvent:
    x: int
    y: int  # up is positive
    precise_x: float
    precise_y: float


@dataclass(slots=True)
class WindowEvent:
    kind: WindowEventKind
    data1: int = 0
    data2: int = 0


@dataclass(slots=True)
class QuitEvent:
    pass


Event = (KeyEvent | TextEvent | MouseMotionEvent | MouseButtonEvent | MouseWheelEvent
         | WindowEvent | QuitEvent)


def gamma_ramp(gamma: float) -> list[int]:
    """The 16-bit ramp for a gamma (SDL_CalculateGammaRamp's)."""
    if gamma == 0.0:  # all black
        return [0] * 256
    if gamma == 1.0:  # the identity
        return [(i << 8) | i for i in range(256)]
    exponent = 1.0 / gamma
    return [min(int(((i / 256.0) ** exponent) * 65535.0 + 0.5), 65535) for i in range(256)]


# The tests set Q2PORT_NOFOCUS so that a new window doesn't take the keyboard
# focus, and they don't get in the way of other work
_NO_FOCUS = bool(os.environ.get("Q2PORT_NOFOCUS"))


def _ask_not_to_focus(native: pyglet.window.Window) -> None:
    # a window that takes no keyboard input (WM_HINTS) the window manager
    # doesn't focus; _NET_WM_USER_TIME 0 asks the same of those that read it
    if sys.platform != "linux" or not hasattr(native, "_x_display"):
        return
    # here: pyglet's X11 bindings load only on X11
    from pyglet.libs.x11 import xlib
    hints = xlib.XAllocWMHints()
    hints.contents.flags = xlib.InputHint
    hints.contents.input = False
    xlib.XSetWMHints(native._x_display, native._window, hints)
    xlib.XFree(hints)
    atom = xlib.XInternAtom(native._x_display, b"_NET_WM_USER_TIME", False)
    value = (ctypes.c_ulong * 1)(0)
    xa_cardinal = 6
    xlib.XChangeProperty(native._x_display, native._window, atom, xa_cardinal, 32,
                         xlib.PropModeReplace,
                         ctypes.cast(value, ctypes.POINTER(ctypes.c_ubyte)), 1)


class _Win32VulkanConfig(pyglet.gl.Config):
    """Skip pyglet's GL pixel format selection for a Vulkan window."""

    def is_complete(self) -> bool:
        return True

    def compatible(self, canvas: Canvas) -> bool:
        return True


class _Win32VulkanContext(pyglet.gl.Context):
    """Keep pyglet's window lifecycle without setting a WGL pixel format."""

    _context: None = None  # pyglet's Win32 window checks this for a WGL handle

    def set_vsync(self, vsync: bool) -> None:
        pass  # Vulkan's swapchain controls vsync.


class _NativeWindow(pyglet.window.Window):
    """Pyglet's window, queueing its events on the window system.

    On X11, detach the GL context when pyglet creates the drawable so the
    Vulkan driver can create a swapchain. On Win32, keep the drawable free
    of a WGL pixel format, which Windows only allows setting once.
    """

    def __init__(self, system: "WindowSystem", vulkan: bool = False, **kwargs: Any) -> None:
        self._system = system
        self.vulkan = vulkan
        self.generation = 0
        self._vulkan_win32 = vulkan and sys.platform == "win32"
        if self._vulkan_win32:
            config = _Win32VulkanConfig()
            kwargs.update(config=config, context=_Win32VulkanContext(config))
        super().__init__(**kwargs)

    def _create(self) -> None:
        super()._create()  # type: ignore[misc]  # pyglet's platform window's
        if self.vulkan and not self._vulkan_win32:
            self.context.detach()
        self.generation += 1

    def switch_to(self) -> None:
        # pyglet makes its context current on resize: a Vulkan window has none
        if not self.vulkan:
            super().switch_to()

    if sys.platform == "win32":
        @property
        def _hide_fullscreen_cursor(self) -> bool:
            return (self._vulkan_win32 and self.fullscreen and self._has_focus
                    and not os.environ.get("Q2PORT_NOMOUSE"))

        def set_mouse_platform_visible(self, platform_visible: bool | None = None) -> None:
            super().set_mouse_platform_visible(platform_visible)
            # Pyglet can set the arrow again when it changes mouse capture.
            if self._hide_fullscreen_cursor and (self._mouse_in_window or self._exclusive_mouse):
                _user32.SetCursor(None)

        @Win32EventHandler(win32.WM_SETCURSOR)
        def _event_setcursor(self, msg: int, wparam: int, lparam: int) -> int | None:
            # Consume the client-area message so Windows cannot restore the arrow on motion.
            if self._hide_fullscreen_cursor and lparam & 0xFFFF == win32.HTCLIENT:
                _user32.SetCursor(None)
                return 1
            return super()._event_setcursor(msg, wparam, lparam)

    def activate(self) -> None:
        # pyglet focuses a window as it shows it
        if not _NO_FOCUS:
            super().activate()

    # pyglet sets up its own shaders and projection for its drawing; the
    # renderers draw with their own GL (gl1 can be a compatibility context)
    def _create_projection(self) -> None:
        self._viewport = (0, 0, *self.get_framebuffer_size())

    def _on_internal_resize(self, width: int, height: int) -> None:
        self._viewport = (0, 0, *self.get_framebuffer_size())
        self.dispatch_event("on_resize", width, height)

    def _on_internal_scale(self, scale: float, dpi: int) -> None:
        pass

    # The handlers queue events (pyglet's defaults would close the window
    # on escape and set the viewport on resize). pyglet's y grows upwards.

    def _queue(self, event: Event) -> bool:
        self._system.events.append(event)
        return pyglet.event.EVENT_HANDLED

    def on_key_press(self, symbol: int, modifiers: int) -> bool:
        return self._queue(self._system.key_event(True, symbol, modifiers))

    def on_key_release(self, symbol: int, modifiers: int) -> bool:
        return self._queue(self._system.key_event(False, symbol, modifiers))

    def on_text(self, text: str) -> bool:
        return self._queue(TextEvent(text))

    def on_mouse_motion(self, x: int, y: int, dx: int, dy: int) -> bool:
        return self._queue(MouseMotionEvent(int(x), int(self.height - y), int(dx), int(-dy)))

    def on_mouse_drag(self, x: int, y: int, dx: int, dy: int, buttons: int,
                      modifiers: int) -> bool:
        return self.on_mouse_motion(x, y, dx, dy)

    def on_mouse_press(self, x: int, y: int, button: int, modifiers: int) -> bool:
        return self._queue(MouseButtonEvent(True, _BUTTONS.get(button, 0), int(x),
                                            int(self.height - y)))

    def on_mouse_release(self, x: int, y: int, button: int, modifiers: int) -> bool:
        return self._queue(MouseButtonEvent(False, _BUTTONS.get(button, 0), int(x),
                                            int(self.height - y)))

    def on_mouse_scroll(self, x: int, y: int, scroll_x: float, scroll_y: float) -> bool:
        return self._queue(MouseWheelEvent(int(scroll_x), int(scroll_y), float(scroll_x),
                                           float(scroll_y)))

    def on_activate(self) -> bool:
        return self._queue(WindowEvent(WindowEventKind.FOCUS_GAINED))

    def on_deactivate(self) -> bool:
        return self._queue(WindowEvent(WindowEventKind.FOCUS_LOST))

    def on_move(self, x: int, y: int) -> bool:
        return self._queue(WindowEvent(WindowEventKind.MOVED, int(x), int(y)))

    def on_show(self) -> bool:
        return self._queue(WindowEvent(WindowEventKind.SHOWN))

    def on_hide(self) -> bool:
        return self._queue(WindowEvent(WindowEventKind.HIDDEN))

    def on_resize(self, width: int, height: int) -> bool:
        return self._queue(WindowEvent(WindowEventKind.SIZE_CHANGED, int(width), int(height)))

    def on_close(self) -> bool:
        return self._queue(QuitEvent())

    def on_draw(self) -> bool:
        return pyglet.event.EVENT_HANDLED


class Window:
    """A window with its GL context (or, with WindowFlag.VULKAN, without one)."""

    def __init__(self, system: "WindowSystem", native: _NativeWindow, flags: WindowFlag,
                 fullscreen: Fullscreen) -> None:
        self._system = system
        self.native = native
        self.flags = flags
        self._fullscreen = fullscreen  # the kind asked for
        self._saved_gamma: tuple[int, Any, Any, Any] | None = None  # to restore at the end
        self.mouse_exclusive = False

    @property
    def fullscreen(self) -> Fullscreen:
        if not self.native.fullscreen:
            return Fullscreen.WINDOWED
        return self._fullscreen or Fullscreen.EXCLUSIVE

    def display_index(self) -> int:
        screens = self._system.screens()
        for i, screen in enumerate(screens):
            if screen is self.native.screen:
                return i
        # pyglet may hand out new screen objects: match by position
        here = (self.native.screen.x, self.native.screen.y)
        for i, screen in enumerate(screens):
            if (screen.x, screen.y) == here:
                return i
        return 0

    def position(self) -> tuple[int, int]:
        x, y = self.native.get_location()
        return x, y

    def set_size(self, width: int, height: int) -> None:
        if not self.native.fullscreen:
            self.native.set_size(width, height)

    def display_mode(self) -> DisplayMode:
        """The window's size, at its display's refresh rate."""
        mode = self._system.current_display_mode(self.display_index())
        return DisplayMode(self.native.width, self.native.height, mode.refresh_rate)

    def set_display_mode(self, mode: DisplayMode) -> None:
        """The mode the window has in fullscreen."""
        if not self.native.fullscreen:
            return
        try:
            self.native.set_fullscreen(True, width=mode.width, height=mode.height)
        except Exception as err:  # pyglet raises its own types for modes it can't set
            raise WindowError(str(err)) from err

    def set_fullscreen(self, kind: Fullscreen) -> None:
        try:
            if kind == Fullscreen.DESKTOP:
                self.native.set_fullscreen(True)
            elif kind == Fullscreen.EXCLUSIVE:
                self.native.set_fullscreen(True, width=self.native.width,
                                           height=self.native.height)
            else:
                self.native.set_fullscreen(False)
        except Exception as err:  # as set_display_mode
            raise WindowError(str(err)) from err
        self._fullscreen = kind

    def set_title(self, title: str) -> None:
        self.native.set_caption(title)

    def set_icon(self, pixels: bytes, width: int, height: int, bytes_per_pixel: int) -> None:
        """The icon from RGB or RGBA rows, top row first."""
        fmt = "RGBA" if bytes_per_pixel == 4 else "RGB"
        pitch = bytes_per_pixel * width
        # pyglet's images are bottom-up: a negative pitch reads the rows from the top
        self.native.set_icon(pyglet.image.ImageData(width, height, fmt,
                                                    bytes(pixels[:pitch * height]), pitch=-pitch))

    def set_exclusive_mouse(self, exclusive: bool) -> None:
        if self.mouse_exclusive != exclusive:
            self.mouse_exclusive = exclusive
            self.native.set_exclusive_mouse(exclusive)

    # Vulkan

    @property
    def generation(self) -> int:
        """Changes when the native windows are made again (a Vulkan surface on
        the old ones is lost)."""
        return self.native.generation

    def xlib_handles(self) -> tuple[int, int]:
        """The X11 display connection's address and the window to present to,
        for vkCreateXlibSurfaceKHR."""
        display = getattr(self.native, "_x_display", None)
        view = getattr(self.native, "_view", None)
        if display is None or not view:
            raise WindowError("Vulkan presentation needs an X11 window")
        return ctypes.cast(display, ctypes.c_void_p).value or 0, int(view)

    def win32_handles(self) -> tuple[int, int]:
        """The module and client-area window handles for vkCreateWin32SurfaceKHR."""
        view = getattr(self.native, "_view_hwnd", None)
        if not view or not getattr(self.native, "_hwnd", None):
            raise WindowError("Vulkan presentation needs a Win32 window")
        from pyglet.libs.win32 import _kernel32

        module = _kernel32.GetModuleHandleW(None)
        if not module:
            raise WindowError("Could not get the Win32 module handle for Vulkan presentation")
        return int(module), int(view)

    # The GL context

    def make_current(self) -> None:
        self.native.switch_to()
        self._system.current = self

    def swap(self) -> None:
        self.native.flip()

    def drawable_size(self) -> tuple[int, int]:
        width, height = self.native.get_framebuffer_size()
        return width, height

    @property
    def multisample_samples(self) -> int:
        return self.native.config.samples or 0

    @property
    def stencil_size(self) -> int:
        return self.native.config.stencil_size or 0

    def set_swap_interval(self, interval: int) -> None:
        if interval < 0:
            raise WindowError("Negative swap interval unsupported in this GL")
        self.native.set_vsync(interval != 0)

    @property
    def swap_interval(self) -> int:
        return 1 if self.native.vsync else 0

    # The gamma ramp: X11's XF86VidMode, as SDL's X11 driver

    def set_gamma_ramp(self, ramp: list[int]) -> None:
        """The same ramp for red, green and blue."""
        try:
            if self._saved_gamma is None:
                self._saved_gamma = self._get_gamma_ramp()
                if self._saved_gamma is None:
                    raise WindowError("Couldn't get the gamma ramp")
            size = self._saved_gamma[0]
            # the server's ramp may not have 256 entries
            values = (ctypes.c_ushort * size)(*(ramp[i * 256 // size] for i in range(size)))
            if not self._set_gamma_ramp(size, values, values, values):
                raise WindowError("Setting the gamma ramp failed")
        except (OSError, AttributeError, ImportError) as err:  # no XF86VidMode
            raise WindowError(str(err)) from err

    def _get_gamma_ramp(self) -> tuple[int, Any, Any, Any] | None:
        # here: pyglet's X11 bindings load only on X11
        from pyglet.libs.x11 import xf86vmode
        display, screen = self.native._x_display, self.native._x_screen_id
        size = ctypes.c_int()
        if (not xf86vmode.XF86VidModeGetGammaRampSize(display, screen, ctypes.byref(size))
                or size.value <= 0):
            return None
        r, g, b = ((ctypes.c_ushort * size.value)() for _ in range(3))
        if not xf86vmode.XF86VidModeGetGammaRamp(display, screen, size.value, r, g, b):
            return None
        return size.value, r, g, b

    def _set_gamma_ramp(self, size: int, r: Any, g: Any, b: Any) -> bool:
        # here: pyglet's X11 bindings load only on X11
        from pyglet.libs.x11 import xf86vmode
        return bool(xf86vmode.XF86VidModeSetGammaRamp(self.native._x_display,
                                                      self.native._x_screen_id, size, r, g, b))

    def _restore_display_mode(self) -> None:
        """Put back the mode the display had before an exclusive fullscreen
        window changed it, as SDL does when it destroys a fullscreen window.
        pyglet restores the mode only when a window leaves fullscreen, not when
        it is closed. The screen remembers its first mode; a desktop fullscreen
        window never changed it, and restoring it then changes nothing."""
        if self.native.fullscreen:
            self.native.screen.restore_mode()

    def _restore_gamma(self) -> None:
        if self._saved_gamma is not None:
            try:
                self._set_gamma_ramp(*self._saved_gamma)
            except (OSError, AttributeError, ImportError):
                pass
            self._saved_gamma = None


# pyglet's key symbols as (keycode, scancode)
_US_SCANCODES = {
    **{c: Scancode[c.upper()] for c in "abcdefghijklmnopqrstuvwxyz"},
    **{d: Scancode[f"DIGIT_{d}"] for d in "1234567890"},
    " ": Scancode.SPACE, "-": Scancode.MINUS, "=": Scancode.EQUALS,
    "[": Scancode.LEFTBRACKET, "]": Scancode.RIGHTBRACKET, "\\": Scancode.BACKSLASH,
    ";": Scancode.SEMICOLON, "'": Scancode.APOSTROPHE, "`": Scancode.GRAVE,
    ",": Scancode.COMMA, ".": Scancode.PERIOD, "/": Scancode.SLASH,
}


def _same(name: str) -> tuple[Keycode, Scancode]:
    return Keycode[name], Scancode[name]


_SPECIAL_KEYS: dict[int, tuple[Keycode, Scancode]] = {
    pyglet_key.RETURN: _same("RETURN"),
    pyglet_key.ESCAPE: _same("ESCAPE"),
    pyglet_key.BACKSPACE: _same("BACKSPACE"),
    pyglet_key.TAB: _same("TAB"),
    pyglet_key.DELETE: _same("DELETE"),
    pyglet_key.CAPSLOCK: _same("CAPSLOCK"),
    **{getattr(pyglet_key, f"F{n}"): _same(f"F{n}") for n in range(1, 16)},
    pyglet_key.PRINT: _same("PRINTSCREEN"),
    pyglet_key.SCROLLLOCK: _same("SCROLLLOCK"),
    pyglet_key.PAUSE: _same("PAUSE"),
    pyglet_key.BREAK: _same("PAUSE"),
    pyglet_key.INSERT: _same("INSERT"),
    pyglet_key.HOME: _same("HOME"),
    pyglet_key.PAGEUP: _same("PAGEUP"),
    pyglet_key.END: _same("END"),
    pyglet_key.PAGEDOWN: _same("PAGEDOWN"),
    pyglet_key.RIGHT: _same("RIGHT"),
    pyglet_key.LEFT: _same("LEFT"),
    pyglet_key.DOWN: _same("DOWN"),
    pyglet_key.UP: _same("UP"),
    pyglet_key.NUMLOCK: _same("NUMLOCKCLEAR"),
    pyglet_key.NUM_DIVIDE: _same("KP_DIVIDE"),
    pyglet_key.NUM_MULTIPLY: _same("KP_MULTIPLY"),
    pyglet_key.NUM_SUBTRACT: _same("KP_MINUS"),
    pyglet_key.NUM_ADD: _same("KP_PLUS"),
    pyglet_key.NUM_ENTER: _same("KP_ENTER"),
    pyglet_key.NUM_EQUAL: _same("KP_EQUALS"),
    # the keypad with numlock on
    **{getattr(pyglet_key, f"NUM_{n}"): _same(f"KP_{n}") for n in range(10)},
    pyglet_key.NUM_DECIMAL: _same("KP_PERIOD"),
    # and with it off (SDL keeps the keypad's keycodes)
    pyglet_key.NUM_END: _same("KP_1"),
    pyglet_key.NUM_DOWN: _same("KP_2"),
    pyglet_key.NUM_PAGE_DOWN: _same("KP_3"),
    pyglet_key.NUM_LEFT: _same("KP_4"),
    pyglet_key.NUM_BEGIN: _same("KP_5"),
    pyglet_key.NUM_RIGHT: _same("KP_6"),
    pyglet_key.NUM_HOME: _same("KP_7"),
    pyglet_key.NUM_UP: _same("KP_8"),
    pyglet_key.NUM_PAGE_UP: _same("KP_9"),
    pyglet_key.NUM_INSERT: _same("KP_0"),
    pyglet_key.NUM_DELETE: _same("KP_PERIOD"),
    pyglet_key.MENU: _same("APPLICATION"),
    pyglet_key.HELP: _same("HELP"),
    pyglet_key.UNDO: _same("UNDO"),
    pyglet_key.SYSREQ: _same("SYSREQ"),
    pyglet_key.LCTRL: _same("LCTRL"),
    pyglet_key.RCTRL: _same("RCTRL"),
    pyglet_key.LSHIFT: _same("LSHIFT"),
    pyglet_key.RSHIFT: _same("RSHIFT"),
    pyglet_key.LALT: _same("LALT"),
    pyglet_key.RALT: _same("RALT"),
    0xFE03: _same("RALT"),  # ISO_Level3_Shift (AltGr)
    pyglet_key.LWINDOWS: _same("LGUI"),
    pyglet_key.RWINDOWS: _same("RGUI"),
    pyglet_key.LMETA: _same("LGUI"),
    pyglet_key.RMETA: _same("RGUI"),
    pyglet_key.MODESWITCH: _same("MODE"),
}

_PYGLET_MODS = (
    (pyglet_key.MOD_SHIFT, KeyMod.LSHIFT),
    (pyglet_key.MOD_CTRL, KeyMod.LCTRL),
    (pyglet_key.MOD_ALT, KeyMod.LALT),
    (pyglet_key.MOD_WINDOWS, KeyMod.LGUI),
    (pyglet_key.MOD_CAPSLOCK, KeyMod.CAPS),
    (pyglet_key.MOD_NUMLOCK, KeyMod.NUM),
    (pyglet_key.MOD_SCROLLLOCK, KeyMod.SCROLL),
)

# the modifier each modifier key sets
_MOD_KEYS = {Keycode[name]: KeyMod[name] for name in (
    "LSHIFT", "RSHIFT", "LCTRL", "RCTRL", "LALT", "RALT", "LGUI", "RGUI", "MODE")}

_BUTTONS = {
    pyglet_mouse.LEFT: MouseButton.LEFT,
    pyglet_mouse.MIDDLE: MouseButton.MIDDLE,
    pyglet_mouse.RIGHT: MouseButton.RIGHT,
    pyglet_mouse.MOUSE4: MouseButton.X1,
    pyglet_mouse.MOUSE5: MouseButton.X2,
}


def translate_key(symbol: int) -> tuple[int, Scancode]:
    """A pyglet key symbol's keycode and scancode."""
    if symbol in _SPECIAL_KEYS:
        return _SPECIAL_KEYS[symbol]
    if 32 <= symbol < 127:
        char = chr(symbol).lower()
        return ord(char), _US_SCANCODES.get(char, Scancode.UNKNOWN)
    if 0xA0 <= symbol <= 0xFF:
        # Latin-1 key symbols are their code points, as SDL's keycodes
        return symbol, Scancode.UNKNOWN
    return 0, Scancode.UNKNOWN


class WindowSystem:
    """The display, the windows and the event queue.

    There is one for the process (``windowing.system``): pyglet has one
    connection to the display and one event loop.
    """

    def __init__(self) -> None:
        self.started = False
        self._display: Any = None
        self._screens: list[Any] | None = None  # asked for again after a stop
        self.gl_attributes = GLAttributes()  # for the next window
        self.windows: list[Window] = []
        self.current: Window | None = None  # the window whose context is current
        self.events: deque[Event] = deque()
        self.mod_state = KeyMod.NONE
        self._cursor_visible = True

    def start(self) -> None:
        if self._display is None:
            try:
                self._display = pyglet.display.get_display()
            except Exception as err:  # no X display, or pyglet can't talk to it
                raise WindowError(str(err)) from err
        self.started = True

    def stop(self) -> None:
        """Closes the windows; the screens are asked for again at the next start."""
        for window in list(self.windows):
            self.destroy_window(window)
        self.started = False
        self._screens = None

    @staticmethod
    def version() -> tuple[int, ...]:
        return tuple(int(x) for x in pyglet.version.split(".")[:3])

    @property
    def driver(self) -> str | None:
        return None if self._display is None else "x11"  # pyglet's xlib display

    # Displays

    def screens(self) -> list[Any]:
        # each get_screens() is a slow XRandR query and the video setup asks
        # dozens of times, so they are kept until the next stop (vid_restart)
        if self._display is None:
            return []
        if self._screens is None:
            self._screens = self._display.get_screens()
        return self._screens

    def num_displays(self) -> int:
        count = len(self.screens())
        if not count:
            raise WindowError("Video subsystem has not been initialized")
        return count

    def display_modes(self, index: int) -> list[DisplayMode]:
        screens = self.screens()
        if not 0 <= index < len(screens):
            raise WindowError(f"displayIndex must be in the range 0 - {len(screens) - 1}")
        screen = screens[index]
        modes = [DisplayMode(m.width, m.height, int(round(m.rate))) for m in screen.get_modes()]
        # pyglet found no modes (xrandr without mode lines): the desktop is the one
        return modes or [DisplayMode(screen.width, screen.height, 0)]

    def current_display_mode(self, index: int) -> DisplayMode:
        screens = self.screens()
        if not 0 <= index < len(screens):
            raise WindowError(f"displayIndex must be in the range 0 - {len(screens) - 1}")
        screen = screens[index]
        mode = screen.get_mode()
        if mode is None:
            return DisplayMode(screen.width, screen.height, 0)
        return DisplayMode(mode.width, mode.height, int(round(mode.rate)))

    def closest_display_mode(self, index: int, wanted: DisplayMode) -> DisplayMode | None:
        """The smallest mode at least as big as wanted, the nearest refresh rate
        first among those of its size."""
        try:
            modes = self.display_modes(index)
        except WindowError:
            return None
        closest = None
        for mode in modes:
            if mode.width < wanted.width or mode.height < wanted.height:
                continue
            if (closest is None
                    or (mode.width, mode.height) < (closest.width, closest.height)
                    or ((mode.width, mode.height) == (closest.width, closest.height)
                        and abs(mode.refresh_rate - wanted.refresh_rate)
                        < abs(closest.refresh_rate - wanted.refresh_rate))):
                closest = mode
        return closest

    # Windows

    def create_window(self, title: str, display: int, position: tuple[int, int] | None,
                      width: int, height: int, fullscreen: Fullscreen,
                      flags: WindowFlag) -> Window:
        """A window on the display, at the position (None: where the window
        manager puts it), made current."""
        if self._display is None:
            raise WindowError("Video subsystem has not been initialized")
        screens = self.screens()
        screen = screens[display] if 0 <= display < len(screens) and position is None \
            else self._display.get_default_screen()
        kwargs: dict[str, Any] = dict(caption=title, screen=screen,
                                      config=self.gl_attributes.config(), vsync=False,
                                      visible=not _NO_FOCUS,
                                      vulkan=bool(flags & WindowFlag.VULKAN))
        if fullscreen == Fullscreen.DESKTOP:
            kwargs["fullscreen"] = True  # at the desktop's size: the mode isn't changed
        else:
            kwargs.update(width=width, height=height, fullscreen=fullscreen != 0)
        try:
            native = _NativeWindow(self, **kwargs)
        except Exception as err:  # pyglet's own types for configs and contexts it can't make
            raise WindowError(str(err) or type(err).__name__) from err

        if _NO_FOCUS:
            _ask_not_to_focus(native)
            native.set_visible(True)
        window = Window(self, native, flags, fullscreen)
        if not native.fullscreen and position is not None:
            native.set_location(*position)
        native.set_mouse_visible(self._cursor_visible)
        self.windows.append(window)
        self.current = window
        return window

    def destroy_window(self, window: Window) -> None:
        if window not in self.windows:
            return
        window._restore_gamma()
        window._restore_display_mode()
        if window.mouse_exclusive:
            window.native.set_exclusive_mouse(False)
        window.native.close()
        self.windows.remove(window)
        if self.current is window:
            self.current = None
        self.events.clear()  # the closed window's

    def reset_gl_attributes(self) -> None:
        self.gl_attributes = GLAttributes()

    # The mouse

    def show_cursor(self, visible: bool) -> None:
        self._cursor_visible = visible
        for window in self.windows:
            window.native.set_mouse_visible(visible and not window.mouse_exclusive)

    def set_relative_mouse(self, enabled: bool) -> None:
        """Hides the pointer, keeps it in the window and reports only its motion."""
        for window in self.windows:
            window.set_exclusive_mouse(enabled)

    # Events

    def key_event(self, down: bool, symbol: int, modifiers: int) -> KeyEvent:
        keycode, scancode = translate_key(symbol)
        # pyglet's modifiers are those from before this key
        mod = KeyMod.NONE
        for pyglet_mod, key_mod in _PYGLET_MODS:
            if modifiers & pyglet_mod:
                mod |= key_mod
        if keycode in _MOD_KEYS:
            if down:
                mod |= _MOD_KEYS[keycode]
            else:
                mod &= ~_MOD_KEYS[keycode]
        self.mod_state = mod
        return KeyEvent(down, keycode, scancode, mod)

    def pump(self) -> None:
        for window in list(self.windows):
            window.native.dispatch_events()

    def poll(self) -> Iterator[Event]:
        """The waiting events, reading the windows' again when they run out.
        Those not taken stay for the next poll."""
        while True:
            if not self.events:
                self.pump()
                if not self.events:
                    return
            yield self.events.popleft()

    def flush_events(self) -> None:
        self.pump()
        self.events.clear()

    # The clipboard

    def clipboard_text(self) -> str:
        if not self.windows:
            raise WindowError("Video subsystem must be initialized to get clipboard text")
        try:
            return self.windows[-1].native.get_clipboard_text() or ""
        except (NotImplementedError, AttributeError) as err:
            raise WindowError(str(err)) from err

    def set_clipboard_text(self, text: str) -> None:
        if not self.windows:
            raise WindowError("Video subsystem must be initialized to set clipboard text")
        try:
            self.windows[-1].native.set_clipboard_text(text)
        except (NotImplementedError, AttributeError) as err:
            raise WindowError(str(err)) from err


system = WindowSystem()
