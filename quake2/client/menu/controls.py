"""The options menu and the control menus: key and button bindings, the
gamepad, its sticks and its gyro."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from quake2.client import key_numbers as kb
from quake2.client import keyboard as cl_keyboard
from quake2.client import state
from quake2.client.input import gyro as gyro_settings
from quake2.client.input import sdl2
from quake2.client.input.gyro import GyroSpace, LocalRoll
from quake2.client.menu import menu, qmenu
from quake2.client.vid import vid
from quake2.platform import system
from quake2.shared.limits import CS_CDTRACK

if TYPE_CHECKING:
    from quake2.client.main import Client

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


# ------------------------------------------------------------- bindings

# The keys each binding menu looks at
KEY_RANGES = {
    Filter.ALL: (0, kb.K_LAST),
    Filter.KEYBOARD_MOUSE: (0, kb.K_JOY_FIRST_BTN),
    Filter.CONTROLLER: (kb.K_JOY_FIRST_BTN, kb.K_JOY_FIRST_BTN_ALT),
    Filter.CONTROLLER_ALT: (kb.K_JOY_FIRST_BTN_ALT, kb.K_LAST),
}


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


class BindingMenu:
    """A list of commands, with the keys or buttons bound to each."""

    def __init__(self, client: "Client", bindings: list[tuple[str, str]], scope: Filter,
                 gamepad: bool, prompt: str) -> None:
        self.engine = client.engine
        self.client = client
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
        scale = self.client.screen.menu_scale()
        x, y = item.x + item.parent.x, item.y + item.parent.y
        keys = self.client.menus.controller_menus.keys_for_command(self._command(item), self.scope)
        if not keys:
            self.client.menus.widgets.draw_string(x + qmenu.RCOLUMN_OFFSET * scale, y, "???")
            return
        name = self._key_name(keys[0])
        self.client.menus.widgets.draw_string(x + qmenu.RCOLUMN_OFFSET * scale, y, name)
        if len(keys) > 1:
            width = len(name) * 8
            self.client.menus.widgets.draw_string(x + 24 * scale + width * scale, y, "or")
            self.client.menus.widgets.draw_string(x + 48 * scale + width * scale, y,
                                                  self._key_name(keys[1]))

    def _start_binding(self, item: qmenu.MenuItem) -> None:
        # a third key replaces both
        capture = self.client.menus.capture
        command = self._command(item)
        if len(self.client.menus.controller_menus.keys_for_command(command, self.scope)) > 1:
            self.client.menus.controller_menus.unbind_command(command, self.scope)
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
        return key >= kb.K_JOY_FIRST_BTN and self.client.keys.bindings[key] != "+joyaltselector"

    def _key(self, framework: qmenu.MenuFramework, key: int) -> str | None:
        capture = self.client.menus.capture
        item = qmenu.item_at_cursor(framework)
        if capture.waiting:
            if self.accepts(key):
                if self.scope == Filter.CONTROLLER_ALT:
                    key += kb.K_JOY_FIRST_BTN_ALT - kb.K_JOY_FIRST_BTN  # its alt button
                self.engine.commands.insert_text(
                    f'bind "{cl_keyboard.key_name(key)}" "{self._command(item)}"\n')
            self._set_status()
            capture.waiting = False
            return qmenu.MENU_OUT_SOUND

        key = menu.menu_key(key)
        if key == kb.K_ENTER:
            self._start_binding(item)
            return qmenu.MENU_IN_SOUND
        if key in (kb.K_DEL, kb.K_BACKSPACE):
            self.client.menus.controller_menus.unbind_command(self._command(item), self.scope)
            return qmenu.MENU_OUT_SOUND
        return self.client.menus.stack.default_key(framework, key)

    def open(self) -> None:
        self.menu.x = int(vid.display.width * 0.50)
        self.menu.items.clear()
        self.menu.cursordraw = self.client.menus.controller_menus._draw_key_cursor
        for index, (_, label) in enumerate(self.bindings):
            item = qmenu.Action(type=T.ACTION, flags=F.GRAYED, y=index * 9, name=label,
                                ownerdraw=self._draw_binding)
            item.localdata[0] = index
            qmenu.add_item(self.menu, item)
        self._set_status()
        self.client.menus.widgets.center_menu(self.menu)
        self.client.menus.controller_menus.push(self.menu, self._key)


# --------------------------------------------------------------- sticks

STICK_LAYOUTS = ["default", "southpaw", "legacy", "legacy southpaw"]
# the flick stick layouts need a gyro
FLICK_STICK_LAYOUTS = [*STICK_LAYOUTS, "flick stick", "flick stick spaw"]


# ----------------------------------------------------------------- gyro

GYRO_MODES = ["always off", "off, button enables", "on, button disables", "always on"]
GYRO_SPACES = ["local", "player", "world"]
GYRO_LOCAL_ROLLS = ["off", "on", "on, invert"]


# ------------------------------------------------------------- joystick

# the preset control when the settings match no preset
CUSTOM_PRESET_NAMES = ["", "custom", ""]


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

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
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
        self.customize_gamepad = action("customize gamepad",
                                        lambda _: self.client.menus.controller_menus.open_joy())
        self.customize_controls = action("customize controls",
                                         lambda _: self.client.menus.keys_menu.open())
        self.reset_defaults = action("reset defaults", self._reset_defaults)
        self.go_to_console = action("go to console",
                                    self.client.menus.controller_menus._go_to_console)

    def _setter(self, name: str, item: Callable[[], qmenu.ListItem]) -> qmenu.Hook:
        return lambda _: self.engine.cvars.set_value(name, item().curvalue)

    def read_values(self) -> None:
        """The items' values from the cvars."""
        self.ogg_shuffle.curvalue = int(self.engine.cvars.value("ogg_shuffle"))
        self.ogg_enable.curvalue = int(self.engine.cvars.value("ogg_enable") != 0)
        self.sound_backend.curvalue = int(self.engine.cvars.value("s_openal") == 0)
        self.always_run.curvalue = int(self.client.controls.cvars.run.value != 0)
        self.invert_mouse.curvalue = int(sdl2.backend.cvar("m_pitch").value < 0)
        self.lookstrafe.curvalue = int(sdl2.backend.cvar("lookstrafe").value != 0)
        self.freelook.curvalue = int(sdl2.backend.cvar("freelook").value != 0)
        self.crosshair.curvalue = int(qmenu.clamp_cvar(0, 3,
                                                       self.client.view.cvars.crosshair.value))
        self.crosshair_color.curvalue = nearest_crosshair_color(tuple(  # type: ignore[arg-type]
            self.engine.cvars.value(f"crosshair_color_{c}") for c in "rgb"))

    def _set_crosshair(self, _: object) -> None:
        self.engine.cvars.set_value("crosshair", float(self.crosshair.curvalue))

    def _set_crosshair_color(self, _: object) -> None:
        index = self.crosshair_color.curvalue
        if not 0 <= index < len(CROSSHAIR_COLORS):
            index = 0
        for channel, value in zip("rgb", CROSSHAIR_COLORS[index][1], strict=True):
            self.engine.cvars.set_value(f"crosshair_color_{channel}", value)

    def _invert_mouse(self, _: object) -> None:
        pitch = abs(sdl2.backend.cvar("m_pitch").value)
        self.engine.cvars.set_value("m_pitch", -pitch if self.invert_mouse.curvalue else pitch)

    def _enable_ogg(self, _: object) -> None:
        self.engine.cvars.set_value("ogg_enable", self.ogg_enable.curvalue)
        if not self.ogg_enable.curvalue:
            self.client.music.shutdown()
            return
        self.client.music.init()
        self.client.music.init_track_list()
        client = self.client
        client.music.stop()
        if client.persistent.state == state.ConnectionState.ACTIVE:
            client.music.play_track(client.level.configstrings[CS_CDTRACK], True, True)

    def _set_sound_backend(self, _: object) -> None:
        self.engine.cvars.set("s_openal", "1" if self.sound_backend.curvalue == 0 else "0")
        self.client.menus.widgets.start_popup(
            self.client.menus.popup,
            "Restarting the sound system. This\ncould take up to a minute, so\nplease be patient.",
            2000)
        self.client.menus.widgets.draw_popup(320, 240, self.client.menus.popup)
        vid.end_frame()  # the popup shows only after a buffer swap
        self.client.snd_restart()

    def _reset_defaults(self, _: object) -> None:
        self.engine.commands.add_text("exec default.cfg\n")
        self.engine.commands.add_text("exec yq2.cfg\n")
        self.engine.commands.execute()
        self.read_values()
        self.ogg_shuffle.curvalue = 0

    def open(self) -> None:
        scale = self.client.screen.menu_scale()
        self.menu.x = int(vid.display.width / 2)
        self.menu.y = int(vid.display.height / (2 * scale) - 58)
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
        self.client.menus.controller_menus.push(self.menu)


class ControllerMenus:
    """The controller menus (sticks, gyro, joystick) and the binding helpers."""

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client

    def push(self, framework: qmenu.MenuFramework, key: qmenu.KeyHook = None) -> None:
        framework.draw = self.client.menus.stack.default_draw
        framework.key = key or self.client.menus.stack.default_key
        self.client.menus.stack.push_menu(framework)

    def reopen(self, open_menu: Callable[[], None]) -> Callable[[object], None]:
        """A callback that builds the menu again (its items depend on its values)."""
        def callback(_: object) -> None:
            self.client.menus.stack.pop_menu(silent=True)
            open_menu()
        return callback

    def keys_for_command(self, command: str, scope: Filter) -> list[int]:
        """The first two keys in scope bound to command."""
        begin, end = KEY_RANGES[scope]
        bindings = self.client.keys.bindings
        return [key for key in range(begin, end) if bindings[key] == command][:2]

    def unbind_command(self, command: str, scope: Filter) -> None:
        begin, end = KEY_RANGES[scope]
        for key in range(begin, end):
            if self.client.keys.bindings[key] == command:
                self.client.keys.bind(key, "")

    def _draw_key_cursor(self, framework: qmenu.MenuFramework) -> None:
        capture = self.client.menus.capture
        if not qmenu.item_at_cursor(framework):
            return
        if capture.waiting:
            char = ord("=")
        else:
            char = 12 + (int(system.milliseconds() / 250) & 1)  # blinks
        scale = self.client.screen.menu_scale()
        vid.draw_char_scaled(framework.x, (framework.y + framework.cursor * 9) * scale, char,
                             scale)

    def open_sticks(self) -> None:
        """The menu_sticks command."""
        sticks = self.client.menus.sticks
        scale = self.client.screen.menu_scale()
        sticks.x = int(vid.display.width * 0.50)
        sticks.items.clear()
        joy_layout = sdl2.backend.cvar("joy_layout").value
        flick = sdl2.backend.show_gyro or joy_layout > 3
        layouts = FLICK_STICK_LAYOUTS if flick else STICK_LAYOUTS
        layout = spin("layout", layouts,
                      lambda item: self.engine.cvars.set_value("joy_layout", int(item.curvalue)))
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
        self.client.menus.widgets.center_menu(sticks)
        self.push(sticks)

    def _calibrate(self, _: object) -> None:
        if not sdl2.backend.show_gyro:
            return
        self.client.menus.widgets.start_popup(self.client.menus.popup,
                                              "Calibrating, please wait...",
                                              4650)
        self.client.menus.widgets.draw_popup(320, 240, self.client.menus.popup)
        vid.end_frame()
        sdl2.backend.start_calibration()

    def calibration_finished(self) -> None:
        """The gyro's calibration is done (the input layer calls it)."""
        gyro = self.client.menus.gyro
        qmenu.set_status_bar(gyro, None)
        self.client.menus.widgets.start_popup(self.client.menus.popup, "Calibration complete!",
                                              1900)
        self.client.menus.widgets.draw_popup(320, 240, self.client.menus.popup)
        vid.end_frame()

    def _set_and_reopen_gyro(self, name: str) -> qmenu.Hook:
        def callback(item: qmenu.ListItem) -> None:
            self.engine.cvars.set_value(name, item.curvalue)
            self.reopen(self.open_gyro)(None)
        return callback

    def open_gyro(self) -> None:
        """The menu_gyro command."""
        gyro = self.client.menus.gyro
        scale = self.client.screen.menu_scale()
        gyro.x = int(vid.display.width * 0.50)
        gyro.items.clear()
        mode = spin("gyro mode", GYRO_MODES,
                    lambda item: self.engine.cvars.set_value("gyro_mode", int(item.curvalue)))
        mode.curvalue = int(qmenu.clamp_cvar(0, 3, sdl2.backend.cvar("gyro_mode").value))
        space = spin("gyro space", GYRO_SPACES, self._set_and_reopen_gyro("gyro_space"))
        space.curvalue = int(qmenu.clamp_cvar(GyroSpace.LOCAL, GyroSpace.WORLD,
                                              self.engine.cvars.value("gyro_space")))
        rows: list[tuple[int, qmenu.MenuItem]] = [(0, mode), (10, space)]
        if space.curvalue == GyroSpace.LOCAL:
            roll = spin("local roll", GYRO_LOCAL_ROLLS,
                        lambda item: self.engine.cvars.set_value("gyro_local_roll", item.curvalue))
            roll.curvalue = int(qmenu.clamp_cvar(LocalRoll.OFF, LocalRoll.INVERT,
                                                 self.engine.cvars.value("gyro_local_roll")))
            rows.append((10, roll))
        sensitivity = gyro_settings.SENSITIVITY
        tighten = gyro_settings.TIGHTEN_THRESHOLD
        smooth = gyro_settings.SMOOTH_THRESHOLD
        acceleration = spin("acceleration", ONOFF_NAMES,
                            self._set_and_reopen_gyro("gyro_acceleration"))
        acceleration.curvalue = int(self.engine.cvars.value("gyro_acceleration") > 0)
        rows += [
            (20, slider("yaw sensitivity", "gyro_yawsensitivity", *sensitivity, absolute=True)),
            (10, slider("pitch sensitivity", "gyro_pitchsensitivity", *sensitivity,
                        absolute=True)),
            (20, slider("tightening", "gyro_tightening", *tighten)),
            (10, slider("smoothing", "gyro_smoothing", *smooth)),
            (20, acceleration),
        ]
        if acceleration.curvalue:
            threshold = (*gyro_settings.ACCEL_THRESHOLD, "%.0f", self._clamp_upper_threshold)
            rows += [
                (10, slider("multiplier", "gyro_accel_multiplier",
                            *gyro_settings.ACCEL_MULTIPLIER)),
                (10, slider("lower thresh", "gyro_accel_lower_thresh", *threshold)),
                (10, slider("upper thresh", "gyro_accel_upper_thresh", *threshold)),
            ]
        text_x = int(48 * scale + 32)
        rows += [
            (20, separator("place the gamepad on a flat,", text_x)),
            (10, separator("stable surface to...", text_x)),
            (15, action("calibrate", self._calibrate)),
        ]
        lay_out(gyro, rows)
        # the status bar stays as it was otherwise, as the C's
        if sdl2.backend.calibration_is_zero():
            qmenu.set_status_bar(gyro, "Calibration required")
        self.client.menus.widgets.center_menu(gyro)
        self.push(gyro)

    def _apply_joy_preset(self, _: object) -> None:
        sdl2.backend.apply_joy_preset()
        self.reopen(self.open_joy)(None)

    def _set_joy_advanced(self, item: qmenu.ListItem) -> None:
        self.engine.cvars.set_value("joy_advanced", item.curvalue)
        self.reopen(self.open_joy)(None)

    def open_joy(self) -> None:
        """The menu_joy command."""
        joy = self.client.menus.joy
        joy.x = int(vid.display.width * 0.50)
        joy.items.clear()
        preset: qmenu.MenuItem
        if sdl2.backend.match_joy_preset():
            preset = slider("look sensitivity", "joy_sensitivity", 0.0, 8.0, 1.0, "%.0f",
                            self._apply_joy_preset)
        else:
            preset = spin("look sensitivity", CUSTOM_PRESET_NAMES, self._apply_joy_preset)
            preset.curvalue = 1
        advanced = spin("show advanced", YESNO_NAMES, self._set_joy_advanced)
        advanced.curvalue = int(self.engine.cvars.value("joy_advanced") > 0)
        rows: list[tuple[int, qmenu.MenuItem]] = [(0, preset), (10, advanced)]
        if advanced.curvalue:
            # the speeds can make the settings match a preset, or stop matching
            refresh = self.reopen(self.open_joy)
            speeds = (0.0, 720.0, 10.0, "%.0f", refresh)
            rows += [
                (10, slider("yaw speed", "joy_yawspeed", *speeds)),
                (10, slider("pitch speed", "joy_pitchspeed", *speeds, absolute=True)),
                (10, slider("extra yaw speed", "joy_extra_yawspeed", *speeds)),
                (10, slider("extra pitch speed", "joy_extra_pitchspeed", *speeds)),
                (10, slider("ramp time", "joy_ramp_time", 0.0, 1.0, 0.05, "%.2f", refresh)),
            ]
        invert = spin("invert pitch", YESNO_NAMES, self._invert_joy_pitch)
        invert.curvalue = int(self.engine.cvars.value("joy_pitchspeed") < 0)
        rows.append((10, invert))
        if sdl2.backend.show_haptic:
            rows.append((20, slider("rumble intensity", "joy_haptic_magnitude", 0.0, 2.0)))
        rows.append((20, action("sticks config", lambda _: self.open_sticks())))
        if sdl2.backend.show_gyro:
            rows.append((10, action("gyro options", lambda _: self.open_gyro())))
        rows += [
            (20, action("customize buttons", lambda _: self.client.menus.buttons_menu.open())),
            (10, action("custom. alt buttons",
                        lambda _: self.client.menus.alt_buttons_menu.open())),
        ]
        lay_out(joy, rows)
        self.client.menus.widgets.center_menu(joy)
        self.push(joy)

    def _go_to_console(self, _: object) -> None:
        self.client.screen.end_loading_plaque()
        if self.client.level.attract_loop:
            self.engine.commands.add_text("killserver\n")
            return
        self.client.command_line.clear()
        self.client.console.clear_notify()
        self.client.menus.stack.force_menu_off()
        self.client.persistent.key_dest = state.KeyDest.CONSOLE
        if self.engine.cvars.value("maxclients") == 1 and self.engine.frame_state.server_state:
            self.engine.cvars.set("paused", "1")

    def _clamp_upper_threshold(self, _: object) -> None:
        # the upper threshold stays at or above the lower one
        low = self.engine.cvars.value("gyro_accel_lower_thresh")
        value = self.engine.cvars.value("gyro_accel_upper_thresh")
        self.engine.cvars.set_value("gyro_accel_upper_thresh",
                           qmenu.clamp_cvar(low, gyro_settings.ACCEL_THRESHOLD[1], value))

    def _invert_joy_pitch(self, item: qmenu.ListItem) -> None:
        speed = abs(self.engine.cvars.value("joy_pitchspeed"))
        self.engine.cvars.set_value("joy_pitchspeed", -speed if item.curvalue else speed)
