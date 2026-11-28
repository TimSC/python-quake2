"""The options menu and the control menus: key and button bindings, the
gamepad, its sticks and its gyro."""

from collections.abc import Callable
from dataclasses import dataclass

from backends.unix import system
from client import cl_console, cl_input, cl_keyboard, cl_main, cl_screen, cl_view
from client.header import client as client_h
from client.header import keyboard as kb
from client.input import sdl2
from client.input.header import gyro as gyro_h
from client.menu import menu, qmenu
from client.sound import ogg
from client.vid import vid
from common import clientserver, cmdparser, cvar
from common.header import shared

T = qmenu.ItemType
F = qmenu.ItemFlags
Filter = qmenu.KeyFilter

YESNO_NAMES = ["no", "yes"]
ONOFF_NAMES = ["off", "on"]


def slider(name: str, cvar_name: str, low: float, high: float, step: float = 0.0,
           printformat: str | None = None, callback: qmenu.Hook = None,
           absolute: bool = False) -> qmenu.Slider:
    return qmenu.Slider(type=T.SLIDER, name=name, cvar=cvar_name, minvalue=low, maxvalue=high,
                        slidestep=step, printformat=printformat, callback=callback,
                        abs=absolute)


def spin(name: str, names: list[str], callback: qmenu.Hook = None) -> qmenu.ListItem:
    return qmenu.ListItem(type=T.SPINCONTROL, name=name, itemnames=names, callback=callback)


def action(name: str, callback: qmenu.Hook) -> qmenu.Action:
    return qmenu.Action(type=T.ACTION, name=name, callback=callback)


def separator(name: str, x: int) -> qmenu.Separator:
    return qmenu.Separator(type=T.SEPARATOR, name=name, x=x)


def lay_out(framework: qmenu.MenuFramework, rows: list[tuple[int, qmenu.MenuItem]]) -> None:
    """Adds the items, each the given gap below the one before."""
    y = 0
    for gap, item in rows:
        y += gap
        item.y = y
        qmenu.add_item(framework, item)


def push(framework: qmenu.MenuFramework, key: qmenu.KeyHook = None) -> None:
    framework.draw = menu.default_draw
    framework.key = key or menu.default_key
    menu.push_menu(framework)


def reopen(open_menu: Callable[[], None]) -> Callable[[object], None]:
    """A callback that builds the menu again (its items depend on its values)."""
    def callback(_: object) -> None:
        menu.pop_menu(silent=True)
        open_menu()
    return callback


# ------------------------------------------------------------- bindings

# The keys each binding menu looks at
KEY_RANGES = {
    Filter.ALL: (0, kb.K_LAST),
    Filter.KEYBOARD_MOUSE: (0, kb.K_JOY_FIRST_BTN),
    Filter.CONTROLLER: (kb.K_JOY_FIRST_BTN, kb.K_JOY_FIRST_BTN_ALT),
    Filter.CONTROLLER_ALT: (kb.K_JOY_FIRST_BTN_ALT, kb.K_LAST),
}


def keys_for_command(command: str, scope: Filter) -> list[int]:
    """The first two keys in scope bound to command."""
    begin, end = KEY_RANGES[scope]
    bindings = cl_keyboard.keys.bindings
    return [key for key in range(begin, end) if bindings[key] == command][:2]


def unbind_command(command: str, scope: Filter) -> None:
    begin, end = KEY_RANGES[scope]
    for key in range(begin, end):
        if cl_keyboard.keys.bindings[key] == command:
            cl_keyboard.keys.bind(key, "")


# (command, label)
KEY_BINDINGS = [
    ("+attack", "attack"), ("weapnext", "next weapon"), ("weapprev", "previous weapon"),
    ("+forward", "walk forward"), ("+back", "backpedal"), ("+left", "turn left"),
    ("+right", "turn right"), ("+speed", "run"), ("+moveleft", "step left"),
    ("+moveright", "step right"), ("+strafe", "sidestep"), ("+lookup", "look up"),
    ("+lookdown", "look down"), ("centerview", "center view"), ("+mlook", "mouse look"),
    ("+klook", "keyboard look"), ("+moveup", "up / jump"), ("+movedown", "down / crouch"),
    ("inven", "inventory"), ("invuse", "use item"), ("invdrop", "drop item"),
    ("invprev", "prev item"), ("invnext", "next item"), ("cmd help", "help computer"),
]

MULTIPLAYER_KEY_BINDINGS = [
    ("score", "score"), ("messagemode", "chat"), ("messagemode2", "team chat"),
    ("wave 1", "wave 1"), ("wave 2", "wave 2"), ("wave 3", "wave 3"), ("wave 4", "wave 4"),
]

QUICKSWITCH = [
    ("cycleweap weapon_plasmabeam weapon_boomer weapon_chaingun weapon_etf_rifle "
     "weapon_machinegun weapon_blaster", "long range: quickswitch 1"),
    ("cycleweap weapon_supershotgun weapon_shotgun weapon_chainfist",
     "close range: quickswitch 2"),
    ("cycleweap weapon_phalanx weapon_rocketlauncher weapon_proxlauncher "
     "weapon_grenadelauncher ammo_grenades", "explosives: quickswitch 3"),
    ("cycleweap weapon_bfg weapon_disintegrator weapon_railgun weapon_hyperblaster "
     "ammo_tesla ammo_trap", "special: quickswitch 4"),
    ("prefweap weapon_railgun weapon_plasmabeam weapon_boomer weapon_hyperblaster "
     "weapon_chaingun weapon_supershotgun weapon_etf_rifle weapon_machinegun weapon_shotgun "
     "weapon_blaster", "best safe weapon"),
    ("prefweap weapon_bfg weapon_disintegrator weapon_phalanx weapon_railgun "
     "weapon_rocketlauncher weapon_plasmabeam weapon_boomer weapon_hyperblaster "
     "weapon_grenadelauncher weapon_chaingun weapon_proxlauncher ammo_grenades "
     "weapon_supershotgun", "best unsafe weapon"),
]

INVENTORY = [
    ("centerview", "center view"), ("inven", "inventory"), ("invuse", "use item"),
    ("invdrop", "drop item"), ("invprev", "prev item"), ("invnext", "next item"),
]

CONTROLLER_BINDINGS = [
    ("+attack", "attack"), ("+moveup", "up / jump"), ("+movedown", "down / crouch"),
    ("weapnext", "next weapon"), ("weapprev", "previous weapon"), *QUICKSWITCH, *INVENTORY,
    ("cmd help", "help computer"), ("+gyroaction", "gyro off / on"),
    ("+joyaltselector", "alt buttons modifier"),
]

CONTROLLER_ALT_BINDINGS = [
    ("weapnext", "next weapon"), ("weapprev", "previous weapon"), *QUICKSWITCH, *INVENTORY,
    *((f"use {item}", f"use {item}") for item in (
        "invulnerability", "rebreather", "environment suit", "power shield", "quad damage")),
    ("cmd help", "help computer"),
]

KEYS_STATUS = "ENTER to change, BACKSPACE to clear"


@dataclass(slots=True)
class KeyCapture:
    """Whether a binding menu waits for the key to bind (one flag for all
    of them, as the C's)."""

    waiting: bool = False


capture = KeyCapture()


def _draw_key_cursor(framework: qmenu.MenuFramework) -> None:
    if not qmenu.item_at_cursor(framework):
        return
    if capture.waiting:
        char = ord("=")
    else:
        char = 12 + (int(system.Sys_Milliseconds() / 250) & 1)  # blinks
    scale = cl_screen.menu_scale()
    vid.Draw_CharScaled(framework.x, (framework.y + framework.cursor * 9) * scale, char, scale)


class BindingMenu:
    """A list of commands, with the keys or buttons bound to each."""

    def __init__(self, bindings: list[tuple[str, str]], scope: Filter, gamepad: bool,
                 prompt: str) -> None:
        self.menu = qmenu.MenuFramework()
        self.bindings = bindings
        self.scope = scope
        self.gamepad = gamepad  # shows the buttons' names and the gamepad's prompt
        self.prompt = prompt  # while waiting for the key

    def _key_name(self, key: int) -> str:
        return cl_keyboard.gamepad_key_name(key) if self.gamepad else cl_keyboard.key_name(key)

    def _command(self, item: qmenu.MenuItem) -> str:
        return self.bindings[item.localdata[0]][0]

    def _set_status(self) -> None:
        if not self.gamepad:
            qmenu.set_status_bar(self.menu, KEYS_STATUS)
            return
        confirm, cancel = kb.K_BTN_SOUTH, kb.K_BTN_EAST
        if sdl2.backend.japanese_confirm:
            confirm, cancel = cancel, confirm
        assign, clear, leave = (cl_keyboard.gamepad_key_name(key)
                                for key in (confirm, kb.K_BTN_NORTH, cancel))
        status = f"{assign} assigns, {clear} clears, {leave} exits"
        qmenu.set_status_bar(self.menu, status[:63])

    def _draw_binding(self, item: qmenu.MenuItem) -> None:
        assert item.parent is not None
        scale = cl_screen.menu_scale()
        x, y = item.x + item.parent.x, item.y + item.parent.y
        keys = keys_for_command(self._command(item), self.scope)
        if not keys:
            qmenu.draw_string(x + qmenu.RCOLUMN_OFFSET * scale, y, "???")
            return
        name = self._key_name(keys[0])
        qmenu.draw_string(x + qmenu.RCOLUMN_OFFSET * scale, y, name)
        if len(keys) > 1:
            width = len(name) * 8
            qmenu.draw_string(x + 24 * scale + width * scale, y, "or")
            qmenu.draw_string(x + 48 * scale + width * scale, y, self._key_name(keys[1]))

    def _start_binding(self, item: qmenu.MenuItem) -> None:
        # a third key replaces both
        command = self._command(item)
        if len(keys_for_command(command, self.scope)) > 1:
            unbind_command(command, self.scope)
        capture.waiting = True
        qmenu.set_status_bar(self.menu, self.prompt)

    def accepts(self, key: int) -> bool:
        """Whether key can be bound here."""
        if self.scope == Filter.KEYBOARD_MOUSE:
            return key not in (kb.K_ESCAPE, ord("`")) and key < kb.K_JOY_FIRST_BTN
        if self.scope == Filter.ALL:
            return key not in (kb.K_ESCAPE, ord("`"))
        if self.scope == Filter.CONTROLLER:
            return key >= kb.K_JOY_FIRST_BTN
        # not the button that selects the alt buttons
        return key >= kb.K_JOY_FIRST_BTN and cl_keyboard.keys.bindings[key] != "+joyaltselector"

    def _key(self, framework: qmenu.MenuFramework, key: int) -> str | None:
        item = qmenu.item_at_cursor(framework)
        if capture.waiting:
            if self.accepts(key):
                if self.scope == Filter.CONTROLLER_ALT:
                    key += kb.K_JOY_FIRST_BTN_ALT - kb.K_JOY_FIRST_BTN  # its alt button
                cmdparser.Cbuf_InsertText(
                    f'bind "{cl_keyboard.key_name(key)}" "{self._command(item)}"\n')
            self._set_status()
            capture.waiting = False
            return qmenu.MENU_OUT_SOUND

        key = menu.menu_key(key)
        if key == kb.K_ENTER:
            self._start_binding(item)
            return qmenu.MENU_IN_SOUND
        if key in (kb.K_DEL, kb.K_BACKSPACE):
            unbind_command(self._command(item), self.scope)
            return qmenu.MENU_OUT_SOUND
        return menu.default_key(framework, key)

    def open(self) -> None:
        self.menu.x = int(vid.viddef.width * 0.50)
        self.menu.items.clear()
        self.menu.cursordraw = _draw_key_cursor
        for index, (_, label) in enumerate(self.bindings):
            item = qmenu.Action(type=T.ACTION, flags=F.GRAYED, y=index * 9, name=label,
                                ownerdraw=self._draw_binding)
            item.localdata[0] = index
            qmenu.add_item(self.menu, item)
        self._set_status()
        qmenu.center_menu(self.menu)
        push(self.menu, self._key)


keys_menu = BindingMenu(KEY_BINDINGS, Filter.KEYBOARD_MOUSE, False,
                        "press a key or button for this action")
multiplayer_keys_menu = BindingMenu(MULTIPLAYER_KEY_BINDINGS, Filter.ALL, False,
                                    "press a key or button for this action")
buttons_menu = BindingMenu(CONTROLLER_BINDINGS, Filter.CONTROLLER, True,
                           "press a button for this action")
alt_buttons_menu = BindingMenu(CONTROLLER_ALT_BINDINGS, Filter.CONTROLLER_ALT, True,
                               "press a button for this action")


# --------------------------------------------------------------- sticks

STICK_LAYOUTS = ["default", "southpaw", "legacy", "legacy southpaw"]
# the flick stick layouts need a gyro
FLICK_STICK_LAYOUTS = [*STICK_LAYOUTS, "flick stick", "flick stick spaw"]

sticks = qmenu.MenuFramework()


def open_sticks() -> None:
    """The menu_sticks command."""
    scale = cl_screen.menu_scale()
    sticks.x = int(vid.viddef.width * 0.50)
    sticks.items.clear()
    joy_layout = sdl2.backend.cvar("joy_layout").value
    layouts = FLICK_STICK_LAYOUTS if sdl2.backend.show_gyro or joy_layout > 3 else STICK_LAYOUTS
    layout = spin("layout", layouts,
                  lambda item: cvar.Cvar_SetValue("joy_layout", int(item.curvalue)))
    layout.curvalue = int(qmenu.clamp_cvar(0, len(layouts) - 1, joy_layout))
    rows: list[tuple[int, qmenu.MenuItem]] = [(0, layout)]
    title_x = int(48 * scale)
    for side in ("left", "right"):
        rows += [
            (22, separator(f"{side} stick", title_x)),
            (14, slider("expo", f"joy_{side}_expo", 1, 5)),
            (10, slider("snap to axis", f"joy_{side}_snapaxis", 0.0, 0.50, 0.01, "%.2f")),
            (10, slider("deadzone", f"joy_{side}_deadzone", 0.0, 0.50, 0.01, "%.2f")),
        ]
    rows += [
        (22, separator("both sticks", title_x)),
        (14, slider("outer thresh", "joy_outer_threshold", 0.0, 0.30, 0.01, "%.2f")),
    ]
    lay_out(sticks, rows)
    qmenu.center_menu(sticks)
    push(sticks)


# ----------------------------------------------------------------- gyro

GYRO_MODES = ["always off", "off, button enables", "on, button disables", "always on"]
GYRO_SPACES = ["local", "player", "world"]
GYRO_LOCAL_ROLLS = ["off", "on", "on, invert"]

gyro = qmenu.MenuFramework()


def _calibrate(_: object) -> None:
    if not sdl2.backend.show_gyro:
        return
    qmenu.start_popup(menu.popup, "Calibrating, please wait...", 4650)
    qmenu.draw_popup(320, 240, menu.popup)
    vid.R_EndFrame()
    sdl2.backend.start_calibration()


def calibration_finished() -> None:
    """The gyro's calibration is done (the input layer calls it)."""
    qmenu.set_status_bar(gyro, None)
    qmenu.start_popup(menu.popup, "Calibration complete!", 1900)
    qmenu.draw_popup(320, 240, menu.popup)
    vid.R_EndFrame()


def _set_and_reopen_gyro(name: str) -> qmenu.Hook:
    def callback(item: qmenu.ListItem) -> None:
        cvar.Cvar_SetValue(name, item.curvalue)
        reopen(open_gyro)(None)
    return callback


def _clamp_upper_threshold(_: object) -> None:
    # the upper threshold stays at or above the lower one
    low = cvar.Cvar_VariableValue("gyro_accel_lower_thresh")
    value = cvar.Cvar_VariableValue("gyro_accel_upper_thresh")
    cvar.Cvar_SetValue("gyro_accel_upper_thresh",
                       qmenu.clamp_cvar(low, gyro_h.GYRO_MAX_ACCEL_THRESH, value))


def open_gyro() -> None:
    """The menu_gyro command."""
    scale = cl_screen.menu_scale()
    gyro.x = int(vid.viddef.width * 0.50)
    gyro.items.clear()
    mode = spin("gyro mode", GYRO_MODES,
                lambda item: cvar.Cvar_SetValue("gyro_mode", int(item.curvalue)))
    mode.curvalue = int(qmenu.clamp_cvar(0, 3, sdl2.backend.cvar("gyro_mode").value))
    space = spin("gyro space", GYRO_SPACES, _set_and_reopen_gyro("gyro_space"))
    space.curvalue = int(qmenu.clamp_cvar(gyro_h.GYRO_SPACE_LOCAL, gyro_h.GYRO_SPACE_WORLD,
                                          cvar.Cvar_VariableValue("gyro_space")))
    rows: list[tuple[int, qmenu.MenuItem]] = [(0, mode), (10, space)]
    if space.curvalue == gyro_h.GYRO_SPACE_LOCAL:
        roll = spin("local roll", GYRO_LOCAL_ROLLS,
                    lambda item: cvar.Cvar_SetValue("gyro_local_roll", item.curvalue))
        roll.curvalue = int(qmenu.clamp_cvar(gyro_h.GYRO_LOCAL_ROLL_OFF,
                                             gyro_h.GYRO_LOCAL_ROLL_INVERT,
                                             cvar.Cvar_VariableValue("gyro_local_roll")))
        rows.append((10, roll))
    sensitivity = (gyro_h.GYRO_MIN_SENS, gyro_h.GYRO_MAX_SENS, gyro_h.GYRO_STEP_SENS)
    tighten = (gyro_h.GYRO_MIN_TIGHT_THRESH, gyro_h.GYRO_MAX_TIGHT_THRESH,
               gyro_h.GYRO_STEP_TIGHT_THRESH)
    smooth = (gyro_h.GYRO_MIN_SMOOTH_THRESH, gyro_h.GYRO_MAX_SMOOTH_THRESH,
              gyro_h.GYRO_STEP_SMOOTH_THRESH)
    acceleration = spin("acceleration", ONOFF_NAMES, _set_and_reopen_gyro("gyro_acceleration"))
    acceleration.curvalue = int(cvar.Cvar_VariableValue("gyro_acceleration") > 0)
    rows += [
        (20, slider("yaw sensitivity", "gyro_yawsensitivity", *sensitivity, absolute=True)),
        (10, slider("pitch sensitivity", "gyro_pitchsensitivity", *sensitivity, absolute=True)),
        (20, slider("tightening", "gyro_tightening", *tighten)),
        (10, slider("smoothing", "gyro_smoothing", *smooth)),
        (20, acceleration),
    ]
    if acceleration.curvalue:
        threshold = (gyro_h.GYRO_MIN_ACCEL_THRESH, gyro_h.GYRO_MAX_ACCEL_THRESH,
                     gyro_h.GYRO_STEP_ACCEL_THRESH, "%.0f", _clamp_upper_threshold)
        rows += [
            (10, slider("multiplier", "gyro_accel_multiplier", gyro_h.GYRO_MIN_ACCEL_MULT,
                        gyro_h.GYRO_MAX_ACCEL_MULT, gyro_h.GYRO_STEP_ACCEL_MULT)),
            (10, slider("lower thresh", "gyro_accel_lower_thresh", *threshold)),
            (10, slider("upper thresh", "gyro_accel_upper_thresh", *threshold)),
        ]
    text_x = int(48 * scale + 32)
    rows += [
        (20, separator("place the gamepad on a flat,", text_x)),
        (10, separator("stable surface to...", text_x)),
        (15, action("calibrate", _calibrate)),
    ]
    lay_out(gyro, rows)
    # the status bar stays as it was otherwise, as the C's
    if sdl2.backend.calibration_is_zero():
        qmenu.set_status_bar(gyro, "Calibration required")
    qmenu.center_menu(gyro)
    push(gyro)


# ------------------------------------------------------------- joystick

# the preset control when the settings match no preset
CUSTOM_PRESET_NAMES = ["", "custom", ""]

joy = qmenu.MenuFramework()


def _apply_joy_preset(_: object) -> None:
    sdl2.backend.apply_joy_preset()
    reopen(open_joy)(None)


def _set_joy_advanced(item: qmenu.ListItem) -> None:
    cvar.Cvar_SetValue("joy_advanced", item.curvalue)
    reopen(open_joy)(None)


def _invert_joy_pitch(item: qmenu.ListItem) -> None:
    speed = abs(cvar.Cvar_VariableValue("joy_pitchspeed"))
    cvar.Cvar_SetValue("joy_pitchspeed", -speed if item.curvalue else speed)


def open_joy() -> None:
    """The menu_joy command."""
    joy.x = int(vid.viddef.width * 0.50)
    joy.items.clear()
    preset: qmenu.MenuItem
    if sdl2.backend.match_joy_preset():
        preset = slider("look sensitivity", "joy_sensitivity", 0.0, 8.0, 1.0, "%.0f",
                        _apply_joy_preset)
    else:
        preset = spin("look sensitivity", CUSTOM_PRESET_NAMES, _apply_joy_preset)
        preset.curvalue = 1
    advanced = spin("show advanced", YESNO_NAMES, _set_joy_advanced)
    advanced.curvalue = int(cvar.Cvar_VariableValue("joy_advanced") > 0)
    rows: list[tuple[int, qmenu.MenuItem]] = [(0, preset), (10, advanced)]
    if advanced.curvalue:
        # the speeds can make the settings match a preset, or stop matching
        refresh = reopen(open_joy)
        speeds = (0.0, 720.0, 10.0, "%.0f", refresh)
        rows += [
            (10, slider("yaw speed", "joy_yawspeed", *speeds)),
            (10, slider("pitch speed", "joy_pitchspeed", *speeds, absolute=True)),
            (10, slider("extra yaw speed", "joy_extra_yawspeed", *speeds)),
            (10, slider("extra pitch speed", "joy_extra_pitchspeed", *speeds)),
            (10, slider("ramp time", "joy_ramp_time", 0.0, 1.0, 0.05, "%.2f", refresh)),
        ]
    invert = spin("invert pitch", YESNO_NAMES, _invert_joy_pitch)
    invert.curvalue = int(cvar.Cvar_VariableValue("joy_pitchspeed") < 0)
    rows.append((10, invert))
    if sdl2.backend.show_haptic:
        rows.append((20, slider("rumble intensity", "joy_haptic_magnitude", 0.0, 2.0)))
    rows.append((20, action("sticks config", lambda _: open_sticks())))
    if sdl2.backend.show_gyro:
        rows.append((10, action("gyro options", lambda _: open_gyro())))
    rows += [
        (20, action("customize buttons", lambda _: buttons_menu.open())),
        (10, action("custom. alt buttons", lambda _: alt_buttons_menu.open())),
    ]
    lay_out(joy, rows)
    qmenu.center_menu(joy)
    push(joy)


# -------------------------------------------------------------- options

OGG_SHUFFLE_NAMES = ["default", "play once", "sequential", "random"]
ABLE_NAMES = ["disabled", "enabled"]
# the port has no "sdl" backend: the C's software mixer isn't ported
SOUND_BACKENDS = ["openal"]
CROSSHAIR_NAMES = ["none", "cross", "dot", "angle"]
CROSSHAIR_COLORS = [
    ("white", (1.0, 1.0, 1.0)), ("red", (1.0, 0.0, 0.0)), ("green", (0.0, 1.0, 0.0)),
    ("blue", (0.0, 0.0, 1.0)), ("yellow", (1.0, 1.0, 0.0)), ("cyan", (0.0, 1.0, 1.0)),
    ("magenta", (1.0, 0.0, 1.0)), ("orange", (1.0, 0.5, 0.0)),
]


def nearest_crosshair_color(rgb: tuple[float, float, float]) -> int:
    """The preset nearest the crosshair_color cvars (the first, if a tie;
    white if none is within the C's starting distance)."""
    distances = [sum((a - b) ** 2 for a, b in zip(rgb, color, strict=True))
                 for _, color in CROSSHAIR_COLORS]
    nearest = min(range(len(distances)), key=distances.__getitem__)
    return nearest if distances[nearest] < 999.0 else 0


class OptionsMenu:
    """The options menu; its items are kept, as reset defaults reads them back."""

    def __init__(self) -> None:
        self.menu = qmenu.MenuFramework()
        self.sfx_volume = slider("effects volume", "s_volume", 0.0, 1.0)
        self.ogg_volume = slider("OGG volume", "ogg_volume", 0.0, 1.0)
        self.ogg_enable = spin("OGG music", ABLE_NAMES, self._enable_ogg)
        self.ogg_shuffle = spin("OGG playback mode", OGG_SHUFFLE_NAMES,
                                self._setter("ogg_shuffle", lambda: self.ogg_shuffle))
        self.sound_backend = spin("sound backend", SOUND_BACKENDS, self._set_sound_backend)
        self.sensitivity = slider("mouse speed", "sensitivity", 0, 11, 0.5)
        self.always_run = spin("always run", YESNO_NAMES,
                               self._setter("cl_run", lambda: self.always_run))
        self.invert_mouse = spin("invert mouse", YESNO_NAMES, self._invert_mouse)
        self.lookstrafe = spin("lookstrafe", YESNO_NAMES,
                               self._setter("lookstrafe", lambda: self.lookstrafe))
        self.freelook = spin("free look", YESNO_NAMES,
                             self._setter("freelook", lambda: self.freelook))
        self.crosshair = spin("crosshair", CROSSHAIR_NAMES, self._set_crosshair)
        self.crosshair_color = spin("crosshair color", [name for name, _ in CROSSHAIR_COLORS],
                                    self._set_crosshair_color)
        self.customize_gamepad = action("customize gamepad", lambda _: open_joy())
        self.customize_controls = action("customize controls", lambda _: keys_menu.open())
        self.reset_defaults = action("reset defaults", self._reset_defaults)
        self.go_to_console = action("go to console", _go_to_console)

    @staticmethod
    def _setter(name: str, item: Callable[[], qmenu.ListItem]) -> qmenu.Hook:
        return lambda _: cvar.Cvar_SetValue(name, item().curvalue)

    def read_values(self) -> None:
        """The items' values from the cvars."""
        self.ogg_shuffle.curvalue = int(cvar.Cvar_VariableValue("ogg_shuffle"))
        self.ogg_enable.curvalue = int(cvar.Cvar_VariableValue("ogg_enable") != 0)
        self.sound_backend.curvalue = int(cvar.Cvar_VariableValue("s_openal") == 0)
        self.always_run.curvalue = int(cl_input.controls.cvars.run.value != 0)
        self.invert_mouse.curvalue = int(sdl2.backend.cvar("m_pitch").value < 0)
        self.lookstrafe.curvalue = int(sdl2.backend.cvar("lookstrafe").value != 0)
        self.freelook.curvalue = int(sdl2.backend.cvar("freelook").value != 0)
        self.crosshair.curvalue = int(qmenu.clamp_cvar(0, 3, cl_view.view.cvars.crosshair.value))
        self.crosshair_color.curvalue = nearest_crosshair_color(tuple(  # type: ignore[arg-type]
            cvar.Cvar_VariableValue(f"crosshair_color_{c}") for c in "rgb"))

    def _set_crosshair(self, _: object) -> None:
        cvar.Cvar_SetValue("crosshair", float(self.crosshair.curvalue))

    def _set_crosshair_color(self, _: object) -> None:
        index = self.crosshair_color.curvalue
        if not 0 <= index < len(CROSSHAIR_COLORS):
            index = 0
        for channel, value in zip("rgb", CROSSHAIR_COLORS[index][1], strict=True):
            cvar.Cvar_SetValue(f"crosshair_color_{channel}", value)

    def _invert_mouse(self, _: object) -> None:
        pitch = abs(sdl2.backend.cvar("m_pitch").value)
        cvar.Cvar_SetValue("m_pitch", -pitch if self.invert_mouse.curvalue else pitch)

    def _enable_ogg(self, _: object) -> None:
        cvar.Cvar_SetValue("ogg_enable", self.ogg_enable.curvalue)
        if not self.ogg_enable.curvalue:
            ogg.OGG_Shutdown()
            return
        ogg.OGG_Init()
        ogg.OGG_InitTrackList()
        ogg.OGG_Stop()
        if cl_main.cls.state == client_h.connstate_t.ca_active:
            ogg.OGG_PlayTrack(cl_main.cl.configstrings[shared.CS_CDTRACK], True, True)

    def _set_sound_backend(self, _: object) -> None:
        cvar.Cvar_Set("s_openal", "1" if self.sound_backend.curvalue == 0 else "0")
        qmenu.start_popup(menu.popup, "Restarting the sound system. This\n"
                          "could take up to a minute, so\nplease be patient.", 2000)
        qmenu.draw_popup(320, 240, menu.popup)
        vid.R_EndFrame()  # the popup shows only after a buffer swap
        cl_main.snd_restart()

    def _reset_defaults(self, _: object) -> None:
        cmdparser.Cbuf_AddText("exec default.cfg\n")
        cmdparser.Cbuf_AddText("exec yq2.cfg\n")
        cmdparser.Cbuf_Execute()
        self.read_values()
        self.ogg_shuffle.curvalue = 0

    def open(self) -> None:
        scale = cl_screen.menu_scale()
        self.menu.x = int(vid.viddef.width / 2)
        self.menu.y = int(vid.viddef.height / (2 * scale) - 58)
        self.menu.banner = "m_banner_options"
        self.menu.items.clear()
        self.read_values()
        rows: list[tuple[int, qmenu.MenuItem]] = [
            (0, self.sfx_volume), (10, self.ogg_volume), (10, self.ogg_enable),
            (10, self.ogg_shuffle), (10, self.sound_backend), (20, self.sensitivity),
            (10, self.always_run), (10, self.invert_mouse), (10, self.lookstrafe),
            (10, self.freelook), (10, self.crosshair), (10, self.crosshair_color),
        ]
        gap = 20
        if sdl2.backend.show_gamepad:
            rows.append((gap, self.customize_gamepad))
            gap = 10
        rows += [(gap, self.customize_controls), (10, self.reset_defaults),
                 (10, self.go_to_console)]
        lay_out(self.menu, rows)  # not centred, as the C's
        push(self.menu)


def _go_to_console(_: object) -> None:
    cl_screen.end_loading_plaque()
    if cl_main.cl.attractloop:
        cmdparser.Cbuf_AddText("killserver\n")
        return
    cl_keyboard.command_line.clear()
    cl_console.console.clear_notify()
    menu.force_menu_off()
    cl_main.cls.key_dest = client_h.keydest_t.key_console
    if cvar.Cvar_VariableValue("maxclients") == 1 and clientserver.Com_ServerState():
        cvar.Cvar_Set("paused", "1")


options = OptionsMenu()


COMMANDS = {
    "menu_options": options.open,
    "menu_keys": keys_menu.open,
    "menu_multiplayer_keys": multiplayer_keys_menu.open,
    "menu_buttons": buttons_menu.open,
    "menu_altbuttons": alt_buttons_menu.open,
    "menu_sticks": open_sticks,
    "menu_gyro": open_gyro,
    "menu_joy": open_joy,
}
