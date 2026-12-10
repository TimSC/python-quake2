"""The window system's logic (keys, events, modes, gamma, GL attributes) and
the game window's fallbacks, with fakes for pyglet's windows and screens."""

import sys
from types import SimpleNamespace

import pytest
from pyglet.window import key as pyglet_key

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.platform import windowing
from quake2.platform.keys import Keycode, KeyMod, Scancode
from quake2.platform.windowing import DisplayMode, Fullscreen, WindowError, WindowFlag
from quake2.client.vid import window as game_window_module
from tests.unit.shared_engine import engine
from quake2.engine.cvars import CvarRegistry


def test_gamma_ramps():
    assert windowing.gamma_ramp(0.0) == [0] * 256
    assert windowing.gamma_ramp(1.0)[:3] == [0, 0x0101, 0x0202]
    ramp = windowing.gamma_ramp(2.0)
    assert ramp[128] == 46340  # (128 / 256) ** 0.5 * 65535, rounded
    assert ramp == sorted(ramp) and ramp[255] <= 65535


def test_key_symbols():
    assert windowing.translate_key(pyglet_key.A) == (ord("a"), Scancode.A)
    assert windowing.translate_key(pyglet_key._1) == (ord("1"), Scancode.DIGIT_1)
    assert windowing.translate_key(pyglet_key.F15) == (Keycode.F15, Scancode.F15)
    # the keypad keeps its keycodes with numlock off
    assert windowing.translate_key(pyglet_key.NUM_END) == (Keycode.KP_1, Scancode.KP_1)
    assert windowing.translate_key(0xE9) == (0xE9, Scancode.UNKNOWN)  # Latin-1: é
    assert windowing.translate_key(0x12345) == (0, Scancode.UNKNOWN)


def test_modifier_keys_set_the_state():
    system = windowing.WindowSystem()
    event = system.key_event(True, pyglet_key.LSHIFT, 0)
    assert event.mod == KeyMod.LSHIFT and system.mod_state == KeyMod.LSHIFT
    # pyglet's modifiers are those from before the key
    held = pyglet_key.MOD_SHIFT | pyglet_key.MOD_NUMLOCK
    event = system.key_event(False, pyglet_key.LSHIFT, held)
    assert event.mod == KeyMod.NUM and not event.down


def test_poll_leaves_the_events_not_taken():
    system = windowing.WindowSystem()
    system.events.extend([windowing.TextEvent("a"), windowing.QuitEvent(),
                          windowing.TextEvent("b")])
    for event in system.poll():
        if isinstance(event, windowing.QuitEvent):
            break
    assert list(system.events) == [windowing.TextEvent("b")]
    system.flush_events()
    assert not system.events and list(system.poll()) == []


@pytest.mark.parametrize("fullscreen", [True, False])
def test_closing_a_fullscreen_window_restores_the_desktop_mode(fullscreen):
    # pyglet restores the mode only on leaving fullscreen; SDL does it when a
    # fullscreen window is destroyed too, and so does the window system
    calls = []
    screen = SimpleNamespace(restore_mode=lambda: calls.append("restore"))
    native = SimpleNamespace(fullscreen=fullscreen, screen=screen,
                             close=lambda: calls.append("close"))
    system = windowing.WindowSystem()
    window = windowing.Window(system, native, WindowFlag.VULKAN, Fullscreen.EXCLUSIVE)
    system.windows.append(window)
    system.destroy_window(window)
    assert calls == (["restore", "close"] if fullscreen else ["close"])
    assert system.windows == []


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 cursor messages")
@pytest.mark.parametrize(
    ("vulkan", "fullscreen", "focused", "in_client", "mouse_disabled", "hide"),
    [
        (True, True, True, True, False, True),
        (True, False, True, True, False, False),
        (True, True, False, True, False, False),
        (True, True, True, False, False, False),
        (False, True, True, True, False, False),
        (True, True, True, True, True, False),
    ],
)
def test_win32_fullscreen_vulkan_hides_the_client_cursor(
    monkeypatch: pytest.MonkeyPatch, vulkan: bool, fullscreen: bool, focused: bool,
    in_client: bool, mouse_disabled: bool, hide: bool,
) -> None:
    from pyglet.libs.win32 import _user32, constants
    from pyglet.window.win32 import Win32Window

    cursors = []
    monkeypatch.setattr(_user32, "SetCursor", cursors.append)
    monkeypatch.setattr(Win32Window, "_event_setcursor", lambda *args: None)
    monkeypatch.setattr(Win32Window, "set_mouse_platform_visible", lambda *args: None)
    monkeypatch.delenv("Q2PORT_NOMOUSE", raising=False)
    if mouse_disabled:
        monkeypatch.setenv("Q2PORT_NOMOUSE", "1")

    window = object.__new__(windowing._NativeWindow)
    window._vulkan_win32 = vulkan
    window._fullscreen = fullscreen
    window._has_focus = focused
    window._mouse_in_window = in_client
    hit = constants.HTCLIENT if in_client else constants.HTCAPTION

    window.set_mouse_platform_visible(True)
    assert cursors == ([None] if hide else [])
    cursors.clear()
    assert window._event_setcursor(constants.WM_SETCURSOR, 0, hit) == (1 if hide else None)
    assert cursors == ([None] if hide else [])


def fake_screen(modes, current=None):
    return SimpleNamespace(
        width=1920, height=1080, x=0, y=0,
        get_modes=lambda: [SimpleNamespace(width=w, height=h, rate=r) for w, h, r in modes],
        get_mode=lambda: current and SimpleNamespace(width=current[0], height=current[1],
                                                     rate=current[2]))


@pytest.fixture
def screens(monkeypatch):
    system = windowing.WindowSystem()
    system._display = object()
    system._screens = [fake_screen([(640, 480, 60), (800, 600, 60), (800, 600, 75),
                                    (1920, 1080, 59.94)], current=(1920, 1080, 59.94)),
                       fake_screen([])]
    return system


def test_display_modes(screens):
    assert screens.num_displays() == 2
    assert screens.display_modes(0)[-1] == DisplayMode(1920, 1080, 60)
    # a screen with no mode lines has the desktop's
    assert screens.display_modes(1) == [DisplayMode(1920, 1080, 0)]
    assert screens.current_display_mode(0) == DisplayMode(1920, 1080, 60)
    assert screens.current_display_mode(1) == DisplayMode(1920, 1080, 0)
    with pytest.raises(WindowError, match="range 0 - 1"):
        screens.display_modes(2)


def test_closest_display_mode(screens):
    # the smallest mode that fits, the nearest rate among its size
    assert screens.closest_display_mode(0, DisplayMode(700, 500, 70)) == DisplayMode(800, 600, 75)
    assert screens.closest_display_mode(0, DisplayMode(640, 480, 0)) == DisplayMode(640, 480, 60)
    assert screens.closest_display_mode(0, DisplayMode(4000, 3000, 60)) is None
    assert screens.closest_display_mode(5, DisplayMode(640, 480, 60)) is None


def test_gl_attributes_as_a_config():
    attributes = windowing.GLAttributes()
    config = attributes.config()
    assert config.opengl_api == "compatibility" and config.major_version is None
    attributes.profile = windowing.GLProfile.CORE
    attributes.major_version, attributes.minor_version = 3, 2
    attributes.forward_compatible = True
    config = attributes.config()
    assert (config.opengl_api, config.major_version, config.minor_version) == ("gl", 3, 2)
    assert config.forward_compatible


class FakeWindow:
    def __init__(self, width, height, fullscreen, flags):
        self.size = (width, height)
        self.fullscreen = fullscreen
        self.flags = flags
        self.icon = None

    def display_index(self):
        return 0

    def position(self):
        return (100, 100)

    def display_mode(self):
        return DisplayMode(*self.size, 60)

    def set_icon(self, *args):
        self.icon = args


class FakeSystem:
    """Fails the first windows it is asked for."""

    def __init__(self, failures):
        self.failures = failures
        self.asked = []
        self.gl_attributes = windowing.GLAttributes()
        self.driver = "x11"
        self.started = True
        self.cursor = True

    def create_window(self, title, display, position, width, height, fullscreen, flags):
        self.asked.append((width, height, fullscreen, self.gl_attributes.multisample_samples))
        if len(self.asked) <= self.failures:
            raise WindowError("no such mode")
        return FakeWindow(width, height, fullscreen, flags)

    def current_display_mode(self, index):
        return DisplayMode(1920, 1080, 60)

    def reset_gl_attributes(self):
        self.gl_attributes = windowing.GLAttributes()

    def show_cursor(self, visible):
        self.cursor = visible

    def destroy_window(self, window):
        pass

    def set_relative_mouse(self, enabled):
        pass


@pytest.fixture
def game(monkeypatch):
    registry = CvarRegistry()
    monkeypatch.setattr(engine, "cvars", registry)
    printed = []
    monkeypatch.setattr(game_window_module.printing, "printf", printed.append)
    renderer = SimpleNamespace(prepare_for_window=lambda: WindowFlag.OPENGL,
                               init_context=lambda window: True,
                               get_drawable_size=lambda: (1, 1),
                               shutdown_context=lambda: None)
    monkeypatch.setattr(game_window_module.vid.video, "renderer", renderer)
    display = SimpleNamespace(width=0, height=0)
    monkeypatch.setattr(game_window_module.vid, "display", display)
    monkeypatch.delenv("Q2PORT_NOMOUSE", raising=False)

    def start(failures):
        system = FakeSystem(failures)
        monkeypatch.setattr(windowing, "system", system)
        window = game_window_module.GameWindow()
        window.engine = SimpleNamespace(cvars=registry)
        for name, default in (("vid_displayrefreshrate", "-1"), ("vid_displayindex", "0"),
                              ("vid_highdpiaware", "0"), ("vid_rate", "-1")):
            window.cvars[name] = registry.get(name, default, 0)
        return window, system

    return SimpleNamespace(start=start, registry=registry, printed=printed, display=display)


def test_a_window_at_the_size_asked(game):
    window, system = game.start(failures=0)
    assert window.init_graphics(0, 800, 600)
    assert (game.display.width, game.display.height) == (800, 600)
    assert "Drawable size: 800x600\n" in game.printed
    assert window.ready and window.window.icon[1:] == (64, 64, 4) and not system.cursor
    assert window.last_position == (100, 100)


def test_msaa_halved_before_the_mode_is_given_up(game):
    window, system = game.start(failures=3)
    engine.cvars.set("r_msaa_samples", "4")
    engine.cvars.set("r_mode", "8")
    assert window.init_graphics(1, 1024, 768)
    # 4x fails, then 2x, then 1x (0 samples), then 0 works
    assert [asked[3] for asked in system.asked] == [0, 2, 1, 0]
    assert "Reverting to fullscreen r_mode 8 (1024x768) with 2x MSAA.\n" in game.printed
    assert engine.cvars.value("r_msaa_samples") == 0


def test_falls_back_to_a_640x480_window(game):
    window, system = game.start(failures=1)
    assert window.init_graphics(2, 1024, 768)
    assert system.asked == [(1024, 768, Fullscreen.DESKTOP, 0), (640, 480, Fullscreen.WINDOWED, 0)]
    assert engine.cvars.value("r_mode") == 4
    assert engine.cvars.value("vid_fullscreen") == 0
    assert (game.display.width, game.display.height) == (640, 480)


def test_gives_up_when_640x480_fails(game):
    window, _ = game.start(failures=2)
    assert not window.init_graphics(0, 800, 600)
    assert game.printed[-1] == "Failed to revert to r_mode 4. Will try another render backend...\n"
    assert not window.ready


def test_refresh_rate(game):
    window, _ = game.start(failures=0)
    # a new cvar counts as changed: its -1 is taken once
    assert window.get_refresh_rate() == -1
    assert window.get_refresh_rate() == 60  # no window: the default
    window.refresh_rate = -1.0
    assert window.init_graphics(0, 640, 480)
    window.refresh_rate = -1.0
    assert window.get_refresh_rate() == 60
    engine.cvars.set("vid_displayrefreshrate", "144")
    assert window.get_refresh_rate() == 144
