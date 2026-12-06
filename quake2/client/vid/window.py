"""The game's window (Yamagi's glimp_sdl2.c): starting the window system,
making the window for a renderer at a size and fullscreen mode, falling back
to smaller modes when that fails, the mouse grab, the refresh rate and the
desktop's mode.

Copyright (C) 2010 Yamagi Burmeister; (C) 1997-2001 Id Software, Inc.;
GPL version 2 or later.
"""

import os
from typing import TYPE_CHECKING, Any

from quake2.client.vid import vid
from quake2.client.vid.icon import q2icon64
from quake2.engine import printing, protocol
from quake2.platform import windowing
from quake2.platform.windowing import Fullscreen, Window, WindowError, WindowFlag
from quake2.shared.game_api import CVAR_ARCHIVE

if TYPE_CHECKING:
    from quake2.engine.engine import Engine

DEFAULT_REFRESH_RATE = 60


class GameWindow:
    """The window and where it was, so a new one opens there again."""

    def __init__(self) -> None:
        self.engine: Any = None  # the client's, from init
        self.window: Window | None = None
        self.cvars: dict[str, Any] = {}
        self.last_flags = WindowFlag.NONE
        self.last_display = 0
        self.last_position: tuple[int, int] | None = None  # None: the window manager's choice
        self.num_displays = 0
        self.refresh_rate = -1.0  # asked for again when -1
        self.ready = False  # a window with a working renderer

    def _cvar(self, name: str) -> Any:
        return self.cvars[name]

    # Starting and stopping

    def init(self, engine: "Engine") -> bool:
        """Starts the window system, if it isn't, and lists the display's modes."""
        self.engine = engine
        for name, default in (("vid_displayrefreshrate", "-1"), ("vid_displayindex", "0"),
                              ("vid_highdpiaware", "0"), ("vid_rate", "-1")):
            self.cvars[name] = self.engine.cvars.get(name, default, CVAR_ARCHIVE)

        system = windowing.system
        if system.started:
            return True
        try:
            system.start()
        except WindowError as err:
            printing.printf(f"Couldn't init SDL video: {err}.\n")
            return False
        printing.printf("-------- vid initialization --------\n")
        printing.printf("pyglet version is: {}.{}.{}\n".format(*system.version()))
        printing.printf(f'SDL video driver is "{system.driver}".\n')
        try:
            self.num_displays = system.num_displays()
        except WindowError:
            self.num_displays = -1  # SDL's error value
        self._clamp_display_index()
        printing.printf("SDL display modes:\n")
        self.print_display_modes()
        printing.printf("------------------------------------\n\n")
        return True

    def shutdown(self) -> None:
        self._shutdown_window()
        windowing.system.stop()

    def _clamp_display_index(self) -> None:
        index = self.cvars.get("vid_displayindex")
        if index is not None and not 0 <= index.value < self.num_displays:
            self.engine.cvars.set_value("vid_displayindex", 0)

    def print_display_modes(self) -> None:
        display = self.window.display_index() if self.window else 0
        try:
            modes = windowing.system.display_modes(max(display, 0))
        except WindowError as err:
            printing.printf(f"Can't get display modes: {err}\n")
            return
        for i, mode in enumerate(modes):
            printing.printf(f" - Mode {i:2}: {mode.width}x{mode.height}@{mode.refresh_rate}\n")

    # The window

    def init_graphics(self, fullscreen: int, width: int, height: int) -> bool:
        """(Re)makes the window for the renderer: at the size, in the fullscreen
        mode (vid_fullscreen's values). Falls back to less MSAA, then to a 640x480
        window, before failing."""
        kind = Fullscreen(fullscreen) if fullscreen in (1, 2) else Fullscreen.WINDOWED
        requested = (width, height)

        # with a working window at this size, only the fullscreen mode may change
        if self.ready and self._window_size() == (width, height):
            assert self.window is not None
            if self.window.fullscreen:
                try:
                    self.window.set_fullscreen(kind)
                except WindowError:
                    pass
                self.engine.cvars.set_value("vid_fullscreen", fullscreen)
            if self.window.fullscreen:
                return True

        if self.window is not None:
            vid.video.renderer.shutdown_context()
            self._shutdown_window()

        if self.last_flags & WindowFlag.OPENGL:
            windowing.system.reset_gl_attributes()

        # the renderer sets the GL attributes and gives the window's flags
        flags = vid.video.renderer.prepare_for_window()
        if flags == -1:
            return False  # the renderer said why
        flags = self._high_dpi_flags(WindowFlag(flags))

        msaa = self.engine.cvars.get("r_msaa_samples", "0", CVAR_ARCHIVE)
        while (error := self._create_window(flags, kind, width, height)) is not None:
            if flags & WindowFlag.OPENGL and msaa.value:
                samples = int(msaa.value)
                if samples > 0:
                    samples //= 2
                printing.printf(f"SDL SetVideoMode failed: {error}\n")
                printing.printf("Reverting to {} r_mode {} ({}x{}) with {}x MSAA.\n".format(
                    "fullscreen" if kind else "windowed",
                    int(self.engine.cvars.value("r_mode")), width, height, samples))
                self.engine.cvars.set_value("r_msaa_samples", samples)
                attributes = windowing.system.gl_attributes
                attributes.multisample_buffers = 1 if samples > 0 else 0
                attributes.multisample_samples = samples
            elif (width, height) != (640, 480) or kind:
                printing.printf(f"SDL SetVideoMode failed: {error}\n")
                printing.printf("Reverting to windowed r_mode 4 (640x480).\n")
                self.engine.cvars.set_value("r_mode", 4)
                self.engine.cvars.set_value("vid_fullscreen", 0)
                self.engine.cvars.set_value("vid_rate", -1)
                kind = Fullscreen.WINDOWED
                requested = width, height = 640, 480
            else:
                printing.printf(
                    "Failed to revert to r_mode 4. Will try another render backend...\n")
                return False
        window = self.window
        assert window is not None
        self.last_flags = flags

        try:
            mode = windowing.system.current_display_mode(max(window.display_index(), 0))
            printing.printf(
                f"Real display mode: {mode.width}x{mode.height}@{mode.refresh_rate}\n")
        except WindowError as err:
            printing.printf(f"Can't get current display mode: {err}\n")

        if not vid.video.renderer.init_context(window):
            return False  # the renderer said why

        # The menus and the console need the drawable's size, which high dpi
        # can make differ from the window's. A fullscreen desktop window fills
        # the screen only at the desktop's size (r_mode -2); other sizes are
        # left as they are, broken. Without high dpi SDL may report a drawable
        # too small (counting the window's decorations), so the size asked for
        # is used.
        r_mode = self.engine.cvars.get("r_mode", "4", 0)
        if flags & WindowFlag.ALLOW_HIGHDPI and (kind != Fullscreen.DESKTOP
                                                 or r_mode.value == -2):
            vid.display.width, vid.display.height = vid.video.renderer.get_drawable_size()
        else:
            vid.display.width, vid.display.height = requested
        printing.printf(f"Drawable size: {vid.display.width}x{vid.display.height}\n")

        window.set_icon(q2icon64.PIXELS, q2icon64.WIDTH, q2icon64.HEIGHT,
                        q2icon64.BYTES_PER_PIXEL)
        # no pointer; the tests (Q2PORT_NOMOUSE) leave the mouse alone
        if not os.environ.get("Q2PORT_NOMOUSE"):
            windowing.system.show_cursor(False)
        self.ready = True
        return True

    def _create_window(self, flags: WindowFlag, kind: Fullscreen, width: int,
                       height: int) -> str | None:
        """Makes the window; the error if it can't."""
        position = self.last_position
        if position is not None and (position[0] < 0 or position[1] < 24):
            position = None
        try:
            self.window = windowing.system.create_window(
                protocol.APPNAME, int(self._cvar("vid_displayindex").value), position, width,
                height, kind, flags)
        except WindowError as err:
            printing.printf(f"Creating window failed: {err}\n")
            return str(err)
        window = self.window
        self.last_display = window.display_index()
        self.last_position = window.position()

        if kind == Fullscreen.EXCLUSIVE:
            try:
                mode = self._check_display_mode(window, width, height)
                self._set_refresh_rate(window, mode, width, height)
            except WindowError as err:
                windowing.system.destroy_window(window)
                self.window = None
                return str(err)
        return None

    def _check_display_mode(self, window: Window, width: int,
                            height: int) -> windowing.DisplayMode:
        """The window's mode. SDL could switch to another mode than asked without
        an error (https://bugzilla.libsdl.org/show_bug.cgi?id=4700): then the
        mode is set again."""
        mode = self._display_mode(window)
        if (mode.width, mode.height) == (width, height):
            return mode
        printing.printf("Current display mode isn't requested display mode\n")
        printing.printf("Likely SDL bug #4700, trying to work around it\n")
        try:
            window.set_display_mode(windowing.DisplayMode(width, height, 0))
        except WindowError as err:
            printing.printf(f"Can't force resolution to {width}x{height}: {err}\n")
            raise
        # SDL's documentation says not to, but without it the mode reads wrong
        window.set_size(width, height)
        mode = self._display_mode(window)
        if (mode.width, mode.height) != (width, height):
            message = (f"Still in wrong display mode: {mode.width}x{mode.height} instead of "
                       f"{width}x{height}")
            printing.printf(message + "\n")
            raise WindowError(message)
        return mode

    @staticmethod
    def _display_mode(window: Window) -> windowing.DisplayMode:
        try:
            return window.display_mode()
        except WindowError as err:
            printing.printf(f"Can't get display mode: {err}\n")
            raise

    def _set_refresh_rate(self, window: Window, mode: windowing.DisplayMode, width: int,
                          height: int) -> None:
        """vid_rate: the closest refresh rate the display has, for players who
        don't want the desktop's."""
        rate = self._cvar("vid_rate").value
        if rate <= 0:
            return
        wanted = windowing.DisplayMode(mode.width, mode.height, int(rate))
        closest = windowing.system.closest_display_mode(self.last_display, wanted)
        if closest is None:
            printing.printf(f"SDL was unable to find a mode close to "
                                f"{width}x{height}@{wanted.refresh_rate}\n")
            self.engine.cvars.set_value("vid_rate", -1)
            return
        printing.printf(f"User requested {width}x{height}@{wanted.refresh_rate}, setting "
                            f"closest mode {width}x{height}@{closest.refresh_rate}\n")
        try:
            window.set_display_mode(closest)
        except WindowError:
            printing.printf(f"Couldn't switch to mode {width}x{height}@"
                                f"{closest.refresh_rate}, staying at current mode\n")
            self.engine.cvars.set_value("vid_rate", -1)
        else:
            self.engine.cvars.set_value("vid_rate", closest.refresh_rate)

    def _window_size(self) -> tuple[int, int] | None:
        if self.window is None:
            return None
        try:
            mode = self.window.display_mode()
        except WindowError as err:
            printing.printf(f"Can't get Displaymode: {err}\n")
            return None
        return mode.width, mode.height

    def _high_dpi_flags(self, flags: WindowFlag) -> WindowFlag:
        """High dpi awareness, only where SDL does it well (Wayland): there the
        renderer scales itself, elsewhere the compositor may."""
        flags &= ~WindowFlag.ALLOW_HIGHDPI
        if self._cvar("vid_highdpiaware").value != 0 and windowing.system.driver == "wayland":
            flags |= WindowFlag.ALLOW_HIGHDPI
        return flags

    def shutdown_graphics(self) -> None:
        """Closes the window (the renderer is going)."""
        windowing.system.reset_gl_attributes()
        self._shutdown_window()

    def _shutdown_window(self) -> None:
        self._clamp_display_index()
        window = self.window
        if window is not None:
            self.last_display = window.display_index()
            display_index = int(self._cvar("vid_displayindex").value)
            if self.last_display != display_index:
                # another display was asked for: open there, where it likes
                self.last_position = None
                self.last_display = display_index
            else:
                self.last_position = window.position()
            self.grab_input(False)
            windowing.system.destroy_window(window)
            self.window = None
        self.refresh_rate = -1.0  # asked for again after vid_restart
        self.ready = False

    # The mouse and the display

    def grab_input(self, grab: bool) -> None:
        windowing.system.set_relative_mouse(grab)

    def get_refresh_rate(self) -> float:
        """vid_displayrefreshrate if set, else the display's (60 if unknown)."""
        rate = self._cvar("vid_displayrefreshrate")
        if rate.value > -1 or rate.modified:
            self.refresh_rate = rate.value
            rate.modified = False
        elif self.refresh_rate == -1:
            if self.window is not None:
                try:
                    mode = windowing.system.current_display_mode(self.window.display_index())
                    self.refresh_rate = mode.refresh_rate
                except WindowError:
                    pass
            if self.refresh_rate <= 0:
                self.refresh_rate = DEFAULT_REFRESH_RATE
        return self.refresh_rate

    def desktop_mode(self) -> tuple[bool, int, int]:
        """The desktop's size on the window's display (the first if there's none
        yet), as (found, width, height)."""
        if self.window is not None:
            self.last_display = self.window.display_index()
            self.last_position = self.window.position()
        if self.last_display < 0:
            printing.printf("Can't detect current desktop.\n")
            self.last_display = 0
        try:
            mode = windowing.system.current_display_mode(self.last_display)
        except WindowError as err:
            printing.printf(f"Can't detect default desktop mode: {err}\n")
            return False, 0, 0
        return True, mode.width, mode.height


# the process's, as there is one window
game_window = GameWindow()
