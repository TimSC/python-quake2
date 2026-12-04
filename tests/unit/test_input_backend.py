"""The input backend: SDL's keys as Quake II's, the window's events and the mouse."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the client (through the platform layer)
import backends.unix.system  # noqa: F401
from backends import sdl
from client.header import keyboard as kb
from client.input import sdl2
from common.header import shared


def value(v):
    return SimpleNamespace(value=v, modified=False)


@pytest.fixture
def backend(monkeypatch):
    backend = sdl2.InputBackend()
    backend.cvars = {name: value(float(default) if name != "joy_haptic_filter" else 0)
                     for name, default, _ in sdl2.CVARS}
    backend.mouse_avail = True
    monkeypatch.setattr(sdl2, "backend", backend)
    return backend


@pytest.fixture
def events(monkeypatch, backend):
    """The queue update reads, and the keys and characters it passes on."""
    queue = []
    monkeypatch.setattr(sdl, "_events", queue)
    monkeypatch.setattr(sdl, "_windows", [])
    got = []
    monkeypatch.setattr(sdl2.cl_keyboard, "key_event",
                        lambda key, down, special: got.append((key, down)))
    monkeypatch.setattr(sdl2.cl_keyboard, "char_event", lambda c: got.append(chr(c)))
    monkeypatch.setattr(sdl2.cl_main, "cls", SimpleNamespace(
        key_dest=sdl2.client_h.KeyDest.GAME))
    monkeypatch.setattr(sdl2.cl_main.client, "cvars", SimpleNamespace(paused=value(0)))
    monkeypatch.setattr(sdl2.vid.video, "cvars",
                        sdl2.vid.VideoCvars(gamma=value(1), fullscreen=value(0), renderer=None))
    monkeypatch.setattr(sdl2.vid.glimp_sdl2, "GLimp_GrabInput", lambda grab: None)
    monkeypatch.setattr(sdl2.system, "milliseconds", lambda: 1234)
    return SimpleNamespace(queue=queue, got=got)


def key_event(scancode, keycode, down=True, mod=0):
    event = sdl.SDL_Event()
    event.type = sdl.SDL_KEYDOWN if down else sdl.SDL_KEYUP
    event.key.keysym.scancode, event.key.keysym.sym, event.key.keysym.mod = scancode, keycode, mod
    return event


def test_translations():
    assert sdl2.translate_keycode(sdl.SDLK_F15) == kb.K_F15
    assert sdl2.translate_keycode(sdl.SDLK_RSHIFT) == kb.K_SHIFT
    assert sdl2.translate_keycode(ord("a")) == 0
    assert sdl2.translate_scancode(sdl.SDL_SCANCODE_Q) == kb.K_SC_Q
    assert sdl2.translate_scancode(sdl.SDL_SCANCODE_INTERNATIONAL9) == kb.K_SC_INTERNATIONAL9
    assert [sdl2.number_row_key(sdl.SDL_SCANCODE_1 + i) for i in range(10)] == [
        ord(c) for c in "1234567890"]
    assert sdl2.number_row_key(sdl.SDL_SCANCODE_A) is None


def test_keys_and_text(events, backend):
    events.queue += [
        key_event(sdl.SDL_SCANCODE_1, ord("&")),  # AZERTY's 1 key is still 1
        key_event(sdl.SDL_SCANCODE_A, ord("q"), down=False),
        key_event(sdl.SDL_SCANCODE_KP_ENTER, sdl.SDLK_KP_ENTER),
        key_event(sdl.SDL_SCANCODE_GRAVE, ord("`")),  # the console key
        key_event(sdl.SDL_SCANCODE_GRAVE, ord("`"), mod=sdl.KMOD_SHIFT),  # not with shift
        key_event(sdl.SDL_SCANCODE_GRAVE, ord("'")),  # a quote on its own key: typed
    ]
    for text in ("`", "x", "\x7f"):
        event = sdl.SDL_Event()
        event.type, event.text.text = sdl.SDL_TEXTINPUT, text
        events.queue.append(event)
    backend.update()
    assert events.got == [(ord("1"), True), (ord("q"), False), (kb.K_KP_ENTER, True),
                          (kb.K_CONSOLE, True), (ord("'"), True), "x"]
    assert backend.frame_time == 1234


def test_unknown_mouse_button_stops_the_frame(events, backend):
    # as the C: the events after it wait for the next frame
    for button in (sdl.SDL_BUTTON_X2, 99, sdl.SDL_BUTTON_LEFT):
        event = sdl.SDL_Event()
        event.type, event.button.button = sdl.SDL_MOUSEBUTTONDOWN, button
        events.queue.append(event)
    backend.update()
    assert events.got == [(kb.K_MOUSE5, True)] and backend.frame_time == 0
    backend.update()
    assert events.got[-1] == (kb.K_MOUSE1, True) and backend.frame_time == 1234


def test_wheel_presses_and_releases(events, backend):
    event = sdl.SDL_Event()
    event.type, event.wheel.y = sdl.SDL_MOUSEWHEEL, -1
    events.queue.append(event)
    backend.update()
    assert events.got == [(kb.K_MWHEELDOWN, True), (kb.K_MWHEELDOWN, False)]


@pytest.fixture
def view(monkeypatch):
    cl = SimpleNamespace(viewangles=[0.0, 0.0, 0.0])
    monkeypatch.setattr(sdl2.cl_main, "cl", cl)
    held = set()
    monkeypatch.setattr(sdl2.cl_input, "controls", SimpleNamespace(held=held.__contains__))
    return SimpleNamespace(angles=cl.viewangles, held=held)


def test_mouse_turns_and_looks(backend, view):
    backend.mouse_x, backend.mouse_y = 10, -5
    cmd = shared.usercmd_t()
    backend.move(cmd)
    # sensitivity 3, m_yaw and m_pitch 0.022, freelook on
    assert view.angles[shared.YAW] == pytest.approx(-0.66)
    assert view.angles[shared.PITCH] == pytest.approx(-0.33)
    assert (backend.mouse_x, backend.mouse_y) == (0, 0)


def test_mouse_strafes_and_moves(backend, view):
    view.held.add("strafe")
    backend.mouse_x, backend.mouse_y = 10.9, 10
    cmd = shared.usercmd_t()
    backend.move(cmd)
    assert (cmd.sidemove, cmd.forwardmove) == (26, -30)  # cut toward zero
    assert view.angles == [0, 0, 0]


def test_mouse_filter_and_exponential_speedup(backend, view):
    backend.cvars["m_filter"].value = 1
    backend.cvars["exponential_speedup"].value = 1
    backend.old_mouse_x = 4
    backend.mouse_x = 40  # filtered to 22: under the threshold, so not scaled
    backend.move(shared.usercmd_t())
    assert view.angles[shared.YAW] == pytest.approx(-22 * 0.022)
    backend.mouse_x = 100  # (100 + 22) / 2 = 61: cubed and cut to 3000
    backend.move(shared.usercmd_t())
    assert view.angles[shared.YAW] == pytest.approx(-(22 + 3000) * 0.022)


def test_no_mouse(backend, view):
    backend.mouse_avail = False
    backend.mouse_x = 10
    backend.move(shared.usercmd_t())
    assert view.angles == [0, 0, 0]


def test_joy_presets(backend, monkeypatch):
    set_values = {}
    monkeypatch.setattr(sdl2.cvar, "Cvar_SetValue", set_values.__setitem__)
    for name, number in (("joy_yawspeed", 240), ("joy_pitchspeed", -200),
                         ("joy_extra_yawspeed", 220), ("joy_extra_pitchspeed", 0),
                         ("joy_ramp_time", 0.3)):
        backend.cvars[name].value = number
    assert backend.match_joy_preset() and set_values == {"joy_sensitivity": 4}
    backend.cvars["joy_ramp_time"].value = 0.31
    assert not backend.match_joy_preset()
    # without the C's controller init nothing is applied
    set_values.clear()
    backend.apply_joy_preset()
    assert set_values == {}
    backend.first_init = False
    backend.cvars["joy_sensitivity"].value = 1.6
    backend.apply_joy_preset()
    assert set_values["joy_yawspeed"] == 80 and set_values["joy_pitchspeed"] == -50


def test_calibration_is_zero(backend):
    assert backend.calibration_is_zero()
    backend.cvars["gyro_calibration_y"].value = 0.1
    assert not backend.calibration_is_zero()
