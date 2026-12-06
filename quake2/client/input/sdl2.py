"""The input backend (Yamagi's input/sdl2.c): reads the window's events
each frame, passes keys and text to the key system, and turns the mouse's
motion into turning and moving.

The gamepad, haptic and gyro code of the C isn't ported: its cvars are
registered (they are archived in the config) but nothing reads a pad.

Copyright (C) 2010 Yamagi Burmeister; (C) 1997-2001 Id Software, Inc.;
GPL version 2 or later.
"""

import math
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

# isort: off
# in the order the old module had: the client's modules import each other in
# a cycle that only resolves with the common modules loaded first
from quake2.platform import windowing
from quake2.platform.keys import Keycode, KeyMod, MouseButton, Scancode
from quake2.platform.windowing import (KeyEvent, MouseButtonEvent, MouseMotionEvent,
                                       MouseWheelEvent, QuitEvent, TextEvent, WindowError,
                                       WindowEvent, WindowEventKind)
from quake2.platform import system
from quake2.shared.game_api import CVAR_ARCHIVE, CVAR_USERINFO
from quake2.shared.movement import UserCmd
from quake2.shared.vectors import PITCH, YAW
from quake2.engine import printing
from quake2.client.vid import vid
from quake2.client.vid import window
from quake2.client import state
from quake2.client import key_numbers as kb
from quake2.client import move_commands
from quake2.client.sound import music

if TYPE_CHECKING:
    from quake2.client.main import Client
# isort: on

# the exponential speedup's limits
MOUSE_MAX = 3000
MOUSE_MIN = 40

# the C's default for joy_haptic_filter: skipped sounds before the wider
# rules
DEFAULT_HAPTIC_FILTER = (
    "!weapons/*grenlb "  # bouncing grenades don't have feedback
    "!weapons/*hgrenb "
    "!weapons/*open "  # rogue's items don't have feedback
    "!weapons/*warn "
    "weapons/ "  # any other weapon
    "player/*land "  # falling without injury
    "player/*burn player/*pain player/*fall player/*death "
    "players/*burn players/*pain players/*fall players/*death "
    "doors/ plats/ "  # the world
    "world/*dish  world/*drill2a world/*dr_ world/*explod1 world/*rocks "
    "world/*rumble  world/*quake  world/*train2 "
)

ARCHIVE = CVAR_ARCHIVE
# The cvars, in the C's order of registration (the config lists them in it)
CVARS: tuple[tuple[str, str, int], ...] = (
    # id's: with the Q2PORT_NOMOUSE environment variable (the tests set it)
    # it leaves the mouse alone, no grab and no motion
    ("in_mouse", "1", ARCHIVE),
    ("exponential_speedup", "0", ARCHIVE),
    ("freelook", "1", ARCHIVE),
    ("in_grab", "2", ARCHIVE),
    ("lookstrafe", "0", ARCHIVE),
    ("m_filter", "0", ARCHIVE),
    ("m_up", "1", ARCHIVE),
    ("m_forward", "1", ARCHIVE),
    ("m_pitch", "0.022", ARCHIVE),
    ("m_side", "0.8", ARCHIVE),
    ("m_yaw", "0.022", ARCHIVE),
    ("sensitivity", "3", ARCHIVE),
    ("joy_haptic_magnitude", "0.0", ARCHIVE),
    ("joy_haptic_distance", "100.0", ARCHIVE),
    ("joy_haptic_filter", DEFAULT_HAPTIC_FILTER, ARCHIVE),
    ("joy_sensitivity", "3", ARCHIVE),
    ("joy_advanced", "0", ARCHIVE),
    ("joy_yawspeed", "160", ARCHIVE),
    ("joy_pitchspeed", "120", ARCHIVE),
    ("joy_extra_yawspeed", "220", ARCHIVE),
    ("joy_extra_pitchspeed", "0", ARCHIVE),
    ("joy_ramp_time", "0.35", ARCHIVE),
    ("joy_outer_threshold", "0.02", ARCHIVE),
    ("joy_forwardsensitivity", "1.0", ARCHIVE),
    ("joy_sidesensitivity", "1.0", ARCHIVE),
    ("joy_labels", "-1", ARCHIVE),
    ("joy_confirm", "-1", ARCHIVE),
    ("joy_layout", "0", ARCHIVE),
    ("joy_left_expo", "2.0", ARCHIVE),
    ("joy_left_snapaxis", "0.15", ARCHIVE),
    ("joy_left_deadzone", "0.16", ARCHIVE),
    ("joy_right_expo", "2.0", ARCHIVE),
    ("joy_right_snapaxis", "0.15", ARCHIVE),
    ("joy_right_deadzone", "0.16", ARCHIVE),
    ("joy_trigger", "0.2", ARCHIVE),
    ("joy_flick_threshold", "0.65", ARCHIVE),
    ("joy_flick_smoothed", "16", ARCHIVE),
    ("gyro_mode", "2", ARCHIVE),
    ("gyro_space", "1", ARCHIVE),
    ("gyro_local_roll", "1", ARCHIVE),
    ("gyro_yawsensitivity", "2.5", ARCHIVE),
    ("gyro_pitchsensitivity", "2.5", ARCHIVE),
    ("gyro_tightening", "3.5", ARCHIVE),
    ("gyro_smoothing", "2.5", ARCHIVE),
    ("gyro_smoothing_window", "0.125", ARCHIVE),
    ("gyro_acceleration", "0", ARCHIVE),
    ("gyro_accel_multiplier", "2.0", ARCHIVE),
    ("gyro_accel_lower_thresh", "0.0", ARCHIVE),
    ("gyro_accel_upper_thresh", "75.0", ARCHIVE),
    ("gyro_calibration_a", "0.0", ARCHIVE),
    ("gyro_calibration_x", "0.0", ARCHIVE),
    ("gyro_calibration_y", "0.0", ARCHIVE),
    ("gyro_calibration_z", "0.0", ARCHIVE),
    ("vid_pauseonfocuslost", "0", CVAR_USERINFO | ARCHIVE),
    ("windowed_mouse", "1", CVAR_USERINFO | ARCHIVE),
    ("s_muteonfocusloss", "1", ARCHIVE),
)

# SDL's keycodes that aren't the key's character, as Quake II's keys
KEYCODES: dict[int, int] = {
    Keycode.TAB: kb.K_TAB, Keycode.RETURN: kb.K_ENTER, Keycode.ESCAPE: kb.K_ESCAPE,
    Keycode.BACKSPACE: kb.K_BACKSPACE, Keycode.RGUI: kb.K_SUPER, Keycode.LGUI: kb.K_SUPER,
    Keycode.CAPSLOCK: kb.K_CAPSLOCK, Keycode.POWER: kb.K_POWER, Keycode.PAUSE: kb.K_PAUSE,
    Keycode.UP: kb.K_UPARROW, Keycode.DOWN: kb.K_DOWNARROW, Keycode.LEFT: kb.K_LEFTARROW,
    Keycode.RIGHT: kb.K_RIGHTARROW, Keycode.RALT: kb.K_ALT, Keycode.LALT: kb.K_ALT,
    Keycode.LCTRL: kb.K_CTRL, Keycode.RCTRL: kb.K_CTRL,
    Keycode.LSHIFT: kb.K_SHIFT, Keycode.RSHIFT: kb.K_SHIFT,
    Keycode.INSERT: kb.K_INS, Keycode.DELETE: kb.K_DEL, Keycode.PAGEDOWN: kb.K_PGDN,
    Keycode.PAGEUP: kb.K_PGUP, Keycode.HOME: kb.K_HOME, Keycode.END: kb.K_END,
    **{Keycode[f"F{n}"]: getattr(kb, f"K_F{n}") for n in range(1, 16)},
    Keycode.KP_7: kb.K_KP_HOME, Keycode.KP_8: kb.K_KP_UPARROW, Keycode.KP_9: kb.K_KP_PGUP,
    Keycode.KP_4: kb.K_KP_LEFTARROW, Keycode.KP_5: kb.K_KP_5,
    Keycode.KP_6: kb.K_KP_RIGHTARROW, Keycode.KP_1: kb.K_KP_END,
    Keycode.KP_2: kb.K_KP_DOWNARROW, Keycode.KP_3: kb.K_KP_PGDN,
    Keycode.KP_ENTER: kb.K_KP_ENTER, Keycode.KP_0: kb.K_KP_INS,
    Keycode.KP_PERIOD: kb.K_KP_DEL, Keycode.KP_DIVIDE: kb.K_KP_SLASH,
    Keycode.KP_MINUS: kb.K_KP_MINUS, Keycode.KP_PLUS: kb.K_KP_PLUS,
    Keycode.NUMLOCKCLEAR: kb.K_KP_NUMLOCK, Keycode.KP_MULTIPLY: kb.K_KP_STAR,
    Keycode.KP_EQUALS: kb.K_KP_EQUALS, Keycode.APPLICATION: kb.K_COMPOSE,
    Keycode.MODE: kb.K_MODE, Keycode.HELP: kb.K_HELP, Keycode.PRINTSCREEN: kb.K_PRINT,
    Keycode.SYSREQ: kb.K_SYSREQ, Keycode.SCROLLLOCK: kb.K_SCROLLOCK,
    Keycode.MENU: kb.K_MENU, Keycode.UNDO: kb.K_UNDO,
}

# The scancodes of keys with no keycode Quake II knows (a layout's own
# keys): the key in that place on a US keyboard
SCANCODE_NAMES = (
    *"ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "MINUS", "EQUALS", "LEFTBRACKET", "RIGHTBRACKET", "BACKSLASH", "NONUSHASH",
    "SEMICOLON", "APOSTROPHE", "GRAVE", "COMMA", "PERIOD", "SLASH", "NONUSBACKSLASH",
    *(f"INTERNATIONAL{n}" for n in range(1, 10)),
    "THOUSANDSSEPARATOR", "DECIMALSEPARATOR", "CURRENCYUNIT", "CURRENCYSUBUNIT",
)
SCANCODES: dict[int, int] = {
    Scancode[name]: getattr(kb, f"K_SC_{name}") for name in SCANCODE_NAMES
}

MOUSE_BUTTONS: dict[int, int] = {
    MouseButton.LEFT: kb.K_MOUSE1, MouseButton.MIDDLE: kb.K_MOUSE3,
    MouseButton.RIGHT: kb.K_MOUSE2, MouseButton.X1: kb.K_MOUSE4,
    MouseButton.X2: kb.K_MOUSE5,
}

# modifiers that stop the console key opening the console
CONSOLE_KEY_MODIFIERS = KeyMod.CAPS | KeyMod.SHIFT | KeyMod.ALT | KeyMod.CTRL | KeyMod.GUI


def translate_keycode(keycode: int) -> int:
    """Quake II's key for a keycode; 0 if it has none."""
    return KEYCODES.get(keycode, 0)


def translate_scancode(scancode: int) -> int:
    return SCANCODES.get(scancode, 0)


def number_row_key(scancode: int) -> int | None:
    """The number row's keys as their digits, whatever the layout says (AZERTY
    keyboards have no digits there: https://bugzilla.libsdl.org/show_bug.cgi?id=3188)."""
    if not Scancode.DIGIT_1 <= scancode <= Scancode.DIGIT_0:
        return None
    # the scancodes go 1 to 9, then 0
    return ord("0") if scancode == Scancode.DIGIT_0 else ord("1") + scancode - Scancode.DIGIT_1


def numpad_is_on() -> bool:
    return bool(windowing.system.mod_state & KeyMod.NUM)


def get_clipboard_text(size: int) -> str:
    """The clipboard's text, cut to fit the C's buffer of size."""
    try:
        text = windowing.system.clipboard_text()
    except WindowError:
        return ""
    if not text or text[0] == "\0":
        return ""
    return text[:size - 2]  # the C copies size - 1 with its terminator


def set_clipboard_text(text: str) -> bool:
    """Whether the text went on the clipboard."""
    try:
        windowing.system.set_clipboard_text(text)
    except WindowError:
        return False
    return True


@dataclass(slots=True, frozen=True)
class JoyPreset:
    """The joystick speeds the joy_sensitivity setting picks."""

    yawspeed: float
    pitchspeed: float
    extra_yawspeed: float
    extra_pitchspeed: float
    ramp_time: float


JOY_PRESETS = (
    JoyPreset(0.0, 0.0, 0.0, 0.0, 0.00),
    JoyPreset(50.0, 50.0, 60.0, 0.0, 0.50),
    JoyPreset(80.0, 50.0, 150.0, 120.0, 0.30),
    JoyPreset(160.0, 120.0, 220.0, 0.0, 0.35),  # the default
    JoyPreset(240.0, 200.0, 220.0, 0.0, 0.30),
    JoyPreset(380.0, 240.0, 0.0, 0.0, 0.00),
    JoyPreset(450.0, 300.0, 0.0, 0.0, 0.00),
    JoyPreset(500.0, 500.0, 0.0, 0.0, 0.00),
    JoyPreset(720.0, 720.0, 0.0, 0.0, 0.00),
)


def _close(a: float, b: float) -> bool:
    return abs(a - b) < 1.0e-6


class InputBackend:
    """The window's input: the mouse's motion and the frame time of the last events.

    The client is given at init: it gets the keys and the mouse's moves.
    """

    client: "Client"

    def __init__(self) -> None:
        self.cvars: dict[str, Any] = {}
        self.mouse_avail = False  # id's: in_mouse and not Q2PORT_NOMOUSE
        # the mouse's motion since the last command, in pixels
        self.mouse_x = 0.0
        self.mouse_y = 0.0
        self.old_mouse_x = 0.0  # for m_filter
        self.old_mouse_y = 0.0
        self.mlooking = False
        self.joy_alt_selector = False  # held: the gamepad's buttons are their _ALT keys
        # when the last events were read (ms), so the buttons know when
        # their keys went down
        self.frame_time = 0
        # the keycode the console key last gave, not to type it as text
        self.console_keycode = 0
        # the gamepad's labels and confirm button (no pads: as SDL's)
        self.labels = state.GamepadLabels.SDL
        self.japanese_confirm = False
        # the menus' gamepad, haptic and gyro items: shown with a pad
        self.show_gamepad = False
        self.show_haptic = False
        self.show_gyro = False
        # the C's controller init clears it; without pads it stays set
        self.first_init = True

    def cvar(self, name: str) -> Any:
        return self.cvars[name]

    def init(self, client: "Client") -> None:
        """Start the input for the client, which gets the keys."""
        self.client = client
        printing.printf("------- input initialization -------\n")
        self.mouse_x = self.mouse_y = 0.0
        for name, default, flags in CVARS:
            self.cvars[name] = self.client.engine.cvars.get(name, default, flags)
        self.mouse_avail = bool(self.cvars["in_mouse"].value) and not os.environ.get(
            "Q2PORT_NOMOUSE")
        self.client.engine.commands.add_command("+mlook", self._mlook_down)
        self.client.engine.commands.add_command("-mlook", self._mlook_up)
        commands = self.client.engine.commands
        commands.add_command("+joyaltselector", lambda: self._set_joy_alt_selector(True))
        commands.add_command("-joyaltselector", lambda: self._set_joy_alt_selector(False))
        printing.printf("------------------------------------\n\n")

    def shutdown(self, client: "Client") -> None:
        # the client's, not self.client: it shuts the input down even when
        # init never ran (a dedicated server), and the commands' removal
        # prints "not added" then, as Yamagi's IN_Shutdown
        for name in ("+mlook", "-mlook", "+joyaltselector", "-joyaltselector"):
            client.engine.commands.remove_command(name)
        printing.printf("Shutting down input.\n")

    def flush_queue(self) -> None:
        """Drops the pending events and lets every key up."""
        windowing.system.flush_events()
        self.client.keys.mark_all_up()
        self.joy_alt_selector = False

    def _music_pauses_with_game(self, status: music.MusicStatus) -> bool:
        """The music is in this status, and pauses with the game
        (ogg_pausewithgame, not in the attract loop)."""
        return (self.client.engine.cvars.value("ogg_pausewithgame") == 1
                and not self.client.level.attract_loop
                and self.client.music.status == status)

    def _set_joy_alt_selector(self, down: bool) -> None:
        self.joy_alt_selector = down

    def _mlook_down(self) -> None:
        self.mlooking = True

    def _mlook_up(self) -> None:
        self.mlooking = False
        self.client.controls.center_view()

    def update(self) -> None:
        """Reads the window's events; called every frame."""
        for event in windowing.system.poll():
            match event:
                case MouseWheelEvent():
                    key = kb.K_MWHEELUP if event.y > 0 else kb.K_MWHEELDOWN
                    self.client.keys.key_event(key, True, True)
                    self.client.keys.key_event(key, False, True)
                case MouseButtonEvent():
                    key = MOUSE_BUTTONS.get(event.button)
                    if key is None:
                        # as the C: the rest of the frame's events wait, and
                        # the grab and frame time aren't updated
                        return
                    self.client.keys.key_event(key, event.down, True)
                case MouseMotionEvent():
                    if (self.client.persistent.key_dest == state.KeyDest.GAME
                        and int(self.client.cvars.paused.value) == 0):
                        self.mouse_x += event.dx
                        self.mouse_y += event.dy
                case TextEvent():
                    char = ord(event.text[0]) if event.text else 0
                    # not the console key's character ("^" or "`")
                    if ord(" ") <= char <= ord("~") and char != self.console_keycode:
                        self.client.keys.char_event(char)
                case KeyEvent():
                    self._key(event)
                case WindowEvent():
                    self._window_event(event.kind)
                case QuitEvent():
                    printing.quit_game()

        # grab the mouse, or let it go when the console or a menu opens;
        # SDL returns at once when there's nothing to do
        grab, windowed = self.cvars["in_grab"].value, self.cvars["windowed_mouse"].value
        if grab == 3:
            want_grab = windowed
        else:
            want_grab = vid.video.cvars.fullscreen.value or grab == 1 or (grab == 2 and windowed)
        if self.mouse_avail:
            window.game_window.grab_input(bool(want_grab))
        self.frame_time = system.milliseconds()

    def _key(self, event: KeyEvent) -> None:
        scancode, keycode, down = event.scancode, event.keycode, event.down
        digit = number_row_key(scancode)
        if digit is not None:
            self.client.keys.key_event(digit, down, False)
        elif scancode == Scancode.GRAVE and keycode not in (ord("'"), ord('"')):
            # the key under Escape opens the console, unless it types a
            # quote (Brazilian keyboards) or a modifier is down (numlock is
            # a modifier too, so not just mod == 0)
            if not event.mod & CONSOLE_KEY_MODIFIERS:
                self.client.keys.key_event(kb.K_CONSOLE, down, True)
                self.console_keycode = keycode
        elif Keycode.SPACE <= keycode < Keycode.DELETE:
            self.client.keys.key_event(keycode, down, False)
        else:
            key = translate_keycode(keycode) or translate_scancode(scancode)
            if key:
                self.client.keys.key_event(key, down, True)
            else:
                printing.dprintf(f"Pressed unknown key with SDL_Keycode {int(keycode)}, "
                                     f"SDL_Scancode {int(scancode)}.\n")

    def _window_event(self, kind: WindowEventKind) -> None:
        paused = self.client.cvars.paused
        if kind == WindowEventKind.FOCUS_LOST:
            self.client.keys.mark_all_up()
            if self.cvars["vid_pauseonfocuslost"].value != 1:
                self.client.engine.cvars.set_value("paused", 1)
            if self._music_pauses_with_game(music.MusicStatus.PLAY):
                self.client.engine.commands.add_text("ogg toggle\n")
            if self.cvars["s_muteonfocusloss"].value == 1:
                self.client.sound.activate(False)
        elif kind == WindowEventKind.FOCUS_GAINED:
            if self.cvars["vid_pauseonfocuslost"].value == 2:
                self.client.engine.cvars.set_value("paused", 0)
            if self._music_pauses_with_game(music.MusicStatus.PAUSE) and paused.value == 0:
                self.client.engine.commands.add_text("ogg toggle\n")
            if self.cvars["s_muteonfocusloss"].value == 1:
                self.client.sound.activate(True)
        elif kind == WindowEventKind.MOVED:
            # the window may be on another display: ask for its refresh rate again
            window.game_window.refresh_rate = -1.0
        elif kind == WindowEventKind.SHOWN:
            if self.client.cvars.unpaused_scvis.value > 0:
                self.client.engine.cvars.set_value("paused", 0)
            if self._music_pauses_with_game(music.MusicStatus.PAUSE) and paused.value == 0:
                self.client.engine.commands.add_text("ogg toggle\n")

    def move(self, cmd: UserCmd) -> None:
        """Adds the mouse's motion to the command: turning, and moving with
        strafe or without mouse look."""
        if not self.mouse_avail:
            return
        cvars = self.cvars
        x, y = self.mouse_x, self.mouse_y
        if cvars["m_filter"].value:
            if abs(x) > 1:
                x = (x + self.old_mouse_x) * 0.5
            if abs(y) > 1:
                y = (y + self.old_mouse_y) * 0.5
            self.old_mouse_x, self.old_mouse_y = x, y
        self.mouse_x = self.mouse_y = 0.0
        if not (x or y):
            return

        if not cvars["exponential_speedup"].value:
            x *= cvars["sensitivity"].value
            y *= cvars["sensitivity"].value
        elif max(abs(x), abs(y)) > MOUSE_MIN:
            # as the C: below the threshold it isn't scaled at all
            x = min(max(x * x * x / 4, -MOUSE_MAX), MOUSE_MAX)
            y = min(max(y * y * y / 4, -MOUSE_MAX), MOUSE_MAX)

        strafing = self.client.controls.held("strafe")
        viewangles = self.client.level.viewangles
        if strafing or (cvars["lookstrafe"].value and self.mlooking):
            cmd.sidemove = move_commands.to_short(cmd.sidemove + cvars["m_side"].value * x)
        else:
            viewangles[YAW] -= cvars["m_yaw"].value * x
        if (self.mlooking or cvars["freelook"].value) and not strafing:
            viewangles[PITCH] += cvars["m_pitch"].value * y
        else:
            forward = cmd.forwardmove - cvars["m_forward"].value * y
            cmd.forwardmove = move_commands.to_short(forward)

    # the gyro and joystick settings the menus use

    def start_calibration(self) -> None:
        """No gyros: nothing to calibrate."""

    def calibration_is_zero(self) -> bool:
        return not any(self.cvars[f"gyro_calibration_{axis}"].value for axis in "xyz")

    def apply_joy_preset(self) -> None:
        """Sets the joystick speeds from joy_sensitivity."""
        sensitivity = self.cvars["joy_sensitivity"]
        index = math.floor(min(max(sensitivity.value, 0), len(JOY_PRESETS) - 1) + 0.5)
        sensitivity.modified = False
        if self.first_init:
            return
        preset = JOY_PRESETS[index]
        pitch_sign = math.copysign(1.0, self.cvars["joy_pitchspeed"].value)
        self.client.engine.cvars.set_value("joy_yawspeed", preset.yawspeed)
        self.client.engine.cvars.set_value("joy_pitchspeed", preset.pitchspeed * pitch_sign)
        self.client.engine.cvars.set_value("joy_extra_yawspeed", preset.extra_yawspeed)
        self.client.engine.cvars.set_value("joy_extra_pitchspeed", preset.extra_pitchspeed)
        self.client.engine.cvars.set_value("joy_ramp_time", preset.ramp_time)

    def match_joy_preset(self) -> bool:
        """Sets joy_sensitivity to the preset the speeds are, if any."""
        value = {name: self.cvars[name].value for name in (
            "joy_yawspeed", "joy_pitchspeed", "joy_extra_yawspeed", "joy_extra_pitchspeed",
            "joy_ramp_time")}
        for index, preset in enumerate(JOY_PRESETS):
            if (_close(preset.yawspeed, value["joy_yawspeed"])
                    and _close(preset.pitchspeed, abs(value["joy_pitchspeed"]))
                    and _close(preset.extra_yawspeed, value["joy_extra_yawspeed"])
                    and _close(preset.extra_pitchspeed, value["joy_extra_pitchspeed"])
                    and _close(preset.ramp_time, value["joy_ramp_time"])):
                self.client.engine.cvars.set_value("joy_sensitivity", index)
                self.cvars["joy_sensitivity"].modified = False
                return True
        return False


# Module state until the client object holds it
backend = InputBackend()
