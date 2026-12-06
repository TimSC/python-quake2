"""The keys: bindings, the console's command line and the chat line (Yamagi's cl_keyboard.c).

The input backend sends each key press and release to ``key_event`` and
each typed character to ``char_event``. A key runs its binding in the
game, edits the console's ``command_line`` (with its history, kept in
console_history.txt), the ``chat`` being typed, or goes to the menu.
The mouse buttons, wheel and gamepad buttons are keys too.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, TextIO

from quake2.client import console as cl_console
from quake2.client import key_numbers as kb
from quake2.client import state
from quake2.client.input import sdl2
from quake2.engine import filesystem, printing
from quake2.platform import system
from quake2.shared.game_api import CVAR_ARCHIVE, STAT_LAYOUTS
from quake2.shared.text import caseless_equal
from quake2.shared.text import delete as delete_chars
from quake2.shared.text import insert as insert_chars

if TYPE_CHECKING:
    from quake2.client.main import Client
    from quake2.engine.filesystem import EngineFileSystem

_SCANCODE_KEYS = (
    "A B C D E F G H I J K L M N O P Q R S T U V W X Y Z MINUS EQUALS LEFTBRACKET "
    "RIGHTBRACKET BACKSLASH NONUSHASH SEMICOLON APOSTROPHE GRAVE COMMA PERIOD SLASH "
    "NONUSBACKSLASH INTERNATIONAL1 INTERNATIONAL2 INTERNATIONAL3 INTERNATIONAL4 "
    "INTERNATIONAL5 INTERNATIONAL6 INTERNATIONAL7 INTERNATIONAL8 INTERNATIONAL9 "
    "THOUSANDSSEPARATOR DECIMALSEPARATOR CURRENCYUNIT CURRENCYSUBUNIT").split()

# The keys' names in binds and configs, in the C's order (the first name of
# a key is the one written). The other printable characters are themselves.
KEY_NAMES: tuple[tuple[str, int], ...] = (
    ("TAB", kb.K_TAB), ("ENTER", kb.K_ENTER), ("ESCAPE", kb.K_ESCAPE), ("SPACE", kb.K_SPACE),
    # characters with a meaning in configs: ; separates commands, quotes
    # quote, $ expands a cvar
    ("SEMICOLON", ord(";")), ("DOUBLEQUOTE", ord('"')), ("QUOTE", ord("'")),
    ("DOLLAR", ord("$")),
    ("BACKSPACE", kb.K_BACKSPACE), ("COMMAND", kb.K_COMMAND), ("CAPSLOCK", kb.K_CAPSLOCK),
    ("POWER", kb.K_POWER), ("PAUSE", kb.K_PAUSE),
    ("UPARROW", kb.K_UPARROW), ("DOWNARROW", kb.K_DOWNARROW),
    ("LEFTARROW", kb.K_LEFTARROW), ("RIGHTARROW", kb.K_RIGHTARROW),
    ("ALT", kb.K_ALT), ("CTRL", kb.K_CTRL), ("SHIFT", kb.K_SHIFT),
    ("INS", kb.K_INS), ("DEL", kb.K_DEL), ("PGDN", kb.K_PGDN), ("PGUP", kb.K_PGUP),
    ("HOME", kb.K_HOME), ("END", kb.K_END),
    *((f"F{i}", getattr(kb, f"K_F{i}")) for i in range(1, 16)),
    *((f"KP_{name}", getattr(kb, f"K_KP_{name}")) for name in (
        "HOME UPARROW PGUP LEFTARROW 5 RIGHTARROW END DOWNARROW PGDN ENTER INS DEL "
        "SLASH MINUS PLUS NUMLOCK STAR EQUALS").split()),
    *((f"MOUSE{i}", getattr(kb, f"K_MOUSE{i}")) for i in range(1, 6)),
    ("MWHEELUP", kb.K_MWHEELUP), ("MWHEELDOWN", kb.K_MWHEELDOWN),
    *((name, getattr(kb, f"K_{name}")) for name in (
        "SUPER COMPOSE MODE HELP PRINT SYSREQ SCROLLOCK MENU UNDO").split()),
    # the keys by their place on the keyboard (see K_SC_A in keyboard.h)
    *((f"SC_{name}", getattr(kb, f"K_SC_{name}")) for name in _SCANCODE_KEYS),
)
_KEY_NUMBERS = {name.upper(): key for name, key in reversed(KEY_NAMES)}
_FIRST_NAMES = {key: name for name, key in reversed(KEY_NAMES)}

# The gamepad buttons from K_JOY_FIRST_BTN, in the order of keyboard.h
# (SDL's button order), then the same with the alt selector held. Start
# has no name: it's the menu button, never bound.
_BUTTONS = (
    "BTN_SOUTH BTN_EAST BTN_WEST BTN_NORTH BTN_BACK BTN_GUIDE - STICK_LEFT STICK_RIGHT "
    "SHOULDR_LEFT SHOULDR_RIGHT DP_UP DP_DOWN DP_LEFT DP_RIGHT BTN_MISC1 PADDL_RIGHT1 "
    "PADDL_LEFT1 PADDL_RIGHT2 PADDL_LEFT2 TOUCHPAD BTN_MISC2 BTN_MISC3 BTN_MISC4 "
    "BTN_MISC5 BTN_MISC6 TRIG_LEFT TRIG_RIGHT").split()
GAMEPAD_BUTTONS: tuple[str, ...] = tuple(
    "" if name == "-" else name + alt for alt in ("", "_ALT") for name in _BUTTONS)
# What the buttons are labelled on each kind of pad (joy_labels 1, 2, 3)
FACE_LABELS = (
    ("A", "B", "X", "Y", "VIEW", "XBOX", "", "LS", "RS", "LB", "RB"),
    ("CROSS", "CIRCLE", "SQUARE", "TRIANGLE", "CREATE", "PS", "", "L3", "R3", "L1", "R1"),
    ("B", "A", "Y", "X", "-", "HOME", "", "L stick", "R stick", "L btn", "R btn"),
)
PADDLE_LABELS = (
    ("SHARE", "P1", "P3", "P2", "P4"),
    ("MIC", "RB", "LB", "Right Fn", "Left Fn"),
    ("CAPTURE", "Right SR", "Left SL", "Right SL", "Left SR"),
)
TRIGGER_LABELS = (("LT", "RT"), ("L2", "R2"), ("ZL", "ZR"))

# The keys the console takes for itself, rather than run their bindings
CONSOLE_KEYS = frozenset(range(32, 128)) - {ord("`"), ord("~"), ord("^")} | {
    kb.K_DEL, kb.K_ENTER, kb.K_KP_ENTER, kb.K_TAB, kb.K_LEFTARROW, kb.K_KP_LEFTARROW,
    kb.K_RIGHTARROW, kb.K_KP_RIGHTARROW, kb.K_UPARROW, kb.K_KP_UPARROW, kb.K_DOWNARROW,
    kb.K_KP_DOWNARROW, kb.K_BACKSPACE, kb.K_HOME, kb.K_KP_HOME, kb.K_END, kb.K_KP_END,
    kb.K_PGUP, kb.K_KP_PGUP, kb.K_PGDN, kb.K_KP_PGDN, kb.K_SHIFT, kb.K_INS, kb.K_KP_INS,
    kb.K_KP_DEL, kb.K_KP_SLASH, kb.K_KP_STAR, kb.K_KP_PLUS, kb.K_KP_MINUS, kb.K_KP_5,
    kb.K_MWHEELUP, kb.K_MWHEELDOWN, kb.K_MOUSE4, kb.K_MOUSE5}
# The keys that run their bindings in the menu
MENU_KEYS = frozenset({kb.K_ESCAPE, *range(kb.K_F1, kb.K_F12 + 1)})
# The keypad keys the console ignores: they come as characters as well
KEYPAD_KEYS = frozenset({
    kb.K_KP_SLASH, kb.K_KP_MINUS, kb.K_KP_PLUS, kb.K_KP_HOME, kb.K_KP_UPARROW, kb.K_KP_PGUP,
    kb.K_KP_LEFTARROW, kb.K_KP_5, kb.K_KP_RIGHTARROW, kb.K_KP_END, kb.K_KP_DOWNARROW,
    kb.K_KP_PGDN, kb.K_KP_INS, kb.K_KP_DEL})
# The keys that repeat when held; the others act once
REPEATING_KEYS = frozenset({kb.K_BACKSPACE, kb.K_PAUSE, kb.K_PGUP, kb.K_KP_PGUP, kb.K_PGDN,
                            kb.K_KP_PGDN})
# The keys that can't be bound: the menu's and the console's
UNBINDABLE_KEYS = frozenset({kb.K_ESCAPE, ord("^"), ord("`"), ord("~")})
BINDING_SIZE = 1023  # the C's command buffer, less its \0
CLIPBOARD_SIZE = 256


def key_number(name: str) -> int:
    """The key a name in a bind means (a character, a key name or a gamepad button); -1 if none."""
    if not name:
        return -1
    if len(name) == 1:
        return ord(name)
    key = _KEY_NUMBERS.get(name.upper())
    if key is not None:
        return key
    for i, button in enumerate(GAMEPAD_BUTTONS):
        if button and button.upper() == name.upper():
            return kb.K_JOY_FIRST_BTN + i
    return -1


def key_name(key: int) -> str:
    """A key's name in binds: a printable character, or a key or gamepad button name."""
    if key == -1:
        return "<KEY NOT FOUND>"
    if 32 < key < 127 and chr(key) not in ";\"'$":
        return chr(key)
    if key >= kb.K_JOY_FIRST_BTN:
        return GAMEPAD_BUTTONS[key - kb.K_JOY_FIRST_BTN]
    return _FIRST_NAMES.get(key, "<UNKNOWN KEYNUM>")


def gamepad_key_name(key: int) -> str:
    """A key's name for the menus: a gamepad button as labelled on the pad (joy_labels)."""
    if key < kb.K_JOY_FIRST_BTN:
        return key_name(key)
    if key >= kb.K_JOY_FIRST_BTN_ALT:
        key -= kb.K_JOY_FIRST_BTN_ALT - kb.K_JOY_FIRST_BTN  # the alt buttons show as themselves
    style = sdl2.backend.labels.value - 1  # -1: SDL's names
    if style >= 0:
        if key < kb.K_DPAD_UP:
            return FACE_LABELS[style][key - kb.K_BTN_SOUTH]
        if key >= kb.K_TRIG_LEFT:
            return TRIGGER_LABELS[style][key - kb.K_TRIG_LEFT]
        if kb.K_DPAD_RIGHT < key < kb.K_TOUCHPAD:
            return PADDLE_LABELS[style][key - kb.K_BTN_MISC1]
    return GAMEPAD_BUTTONS[key - kb.K_JOY_FIRST_BTN]


@dataclass(slots=True)
class Keys:
    """The bindings, and the keys held down."""

    client: "Client" = field(repr=False, compare=False)
    bindings: list[str | None] = field(default_factory=lambda: [None] * kb.K_LAST)
    down: list[bool] = field(default_factory=lambda: [False] * kb.K_LAST)
    repeats: list[int] = field(default_factory=lambda: [0] * kb.K_LAST)  # >1: autorepeating
    # the keys held, for the intermission's "press any key" (BUTTON_ANY)
    any_down: int = 0
    unbindall: Any = None  # the cfg_unbindall cvar: config.cfg starts with unbindall

    def bind(self, key: int, command: str) -> None:
        """Binds a key to a command; "" unbinds it."""
        if key != -1:
            self.bindings[key] = command or None

    def mark_all_up(self) -> None:
        self.repeats[:] = [0] * kb.K_LAST
        self.down[:] = [False] * kb.K_LAST

    def in_console(self) -> bool:
        """Whether typing goes to the console: it's down, or full screen while not in a game."""
        cls = self.client.persistent
        return cls.key_dest == state.KeyDest.CONSOLE or (
            cls.key_dest == state.KeyDest.GAME
            and cls.state in (state.ConnectionState.DISCONNECTED,
                              state.ConnectionState.CONNECTING))

    def _complete_command(self) -> None:
        command_line = self.client.command_line
        cmd = self.client.engine.commands.complete(_without_slash(command_line.text))
        if not cmd:
            return
        command_line.lines[command_line.edit] = ("/" + cmd)[:kb.MAXCMDLINE - 1]
        command_line.cursor = len(cmd) + 1
        if self.client.engine.commands.is_complete(cmd):
            command_line.lines[command_line.edit] += " "
            command_line.cursor += 1

    def _complete_map_name(self) -> None:
        command_line = self.client.command_line
        text = _without_slash(command_line.text)
        if not text.startswith("map "):
            return
        name = _complete_map(self.client.engine.filesystem, text[4:])
        if name:
            command_line.set(f"/map {name}"[:kb.MAXCMDLINE - 1])

    def _enter_command(self) -> None:
        """Runs the typed line: a command with or without a slash (no chat from the console)."""
        command_line = self.client.command_line
        self.client.engine.commands.add_text(_without_slash(command_line.text))
        self.client.engine.commands.add_text("\n")
        printing.printf("%c%s\n", cl_console.INPUT_INDICATOR, command_line.text)
        command_line.submit()
        if self.client.persistent.state == state.ConnectionState.DISCONNECTED:
            self.client.screen.update_screen()  # show it now: the command may take a while

    def _scroll(self, lines: int) -> None:
        console = self.client.console
        console.display = min(console.display + lines, console.current)

    def _home(self) -> None:
        command_line = self.client.command_line
        if self.down[kb.K_CTRL]:
            console = self.client.console
            console.display = console.current - console.totallines + 10  # the top
        else:
            command_line.cursor = 0

    def _end(self) -> None:
        command_line = self.client.command_line
        if self.down[kb.K_CTRL]:
            self.client.console.display = self.client.console.current
        else:
            command_line.cursor = len(command_line.text)

    def _console_ctrl_key(self, key: int) -> bool:
        """Ctrl+L clears the console, Ctrl+C and Ctrl+X copy (and cut) and Ctrl+V pastes."""
        command_line = self.client.command_line
        if key == ord("l"):
            self.client.engine.commands.add_text("clear\n")
        elif key in (ord("c"), ord("x")):
            if command_line.text:
                if not sdl2.set_clipboard_text(command_line.text):
                    printing.printf("Copy to clipboard failed.\n")
                elif key == ord("x"):
                    command_line.clear()
        elif key == ord("v"):
            pasted = sdl2.get_clipboard_text(CLIPBOARD_SIZE)
            if pasted:
                command_line.insert(pasted)
        else:
            return False
        return True

    def _console_key(self, key: int) -> None:
        """Line editing and scrollback in the console."""
        command_line = self.client.command_line
        if key in KEYPAD_KEYS:
            return  # they come as characters too
        if self.down[kb.K_CTRL]:
            if self._console_ctrl_key(key):
                return
            key = CTRL_EDIT_KEYS.get(key, key)
        action = CONSOLE_KEY_ACTIONS.get(key)
        if action:
            action(self)
        elif 32 <= key <= 127:
            command_line.insert(chr(key))

    def _chat_key(self, key: int) -> None:
        """Typing a chat message; enter says it, escape drops it."""
        chat = self.client.chat
        cls = self.client.persistent
        if key in (kb.K_ENTER, kb.K_KP_ENTER):
            self.client.engine.commands.add_text('say_team "' if chat.team else 'say "')
            self.client.engine.commands.add_text(chat.text)
            self.client.engine.commands.add_text('"\n')
            cls.key_dest = state.KeyDest.GAME
            chat.clear()
        elif key == kb.K_ESCAPE:
            cls.key_dest = state.KeyDest.GAME
            chat.clear()
        elif key == kb.K_BACKSPACE:
            if chat.cursor:
                chat.text = chat.text[:chat.cursor - 1] + chat.text[chat.cursor:]
                chat.cursor -= 1
        elif key == kb.K_DEL:
            chat.text = chat.text[:chat.cursor] + chat.text[chat.cursor + 1:]
        elif key == kb.K_LEFTARROW:
            chat.cursor = max(chat.cursor - 1, 0)
        elif key == kb.K_HOME:
            chat.cursor = 0
        elif key == kb.K_END:
            chat.cursor = len(chat.text)
        elif key == kb.K_RIGHTARROW:
            chat.cursor = min(chat.cursor + 1, len(chat.text))
        elif 32 <= key <= 127 and len(chat.text) < kb.MAXCMDLINE - 1:
            chat.text = chat.text[:chat.cursor] + chr(key) + chat.text[chat.cursor:]
            chat.cursor += 1

    def _bind(self) -> None:
        argc = self.client.engine.commands.argc()
        if argc < 2:
            printing.printf("bind <key> [command] : attach a command to a key\n")
            return
        name = self.client.engine.commands.arg(1)
        key = key_number(name)
        if key == -1:
            printing.printf('"%s" isn\'t a valid key\n', name)
            return
        if key in UNBINDABLE_KEYS:
            # no warning for default.cfg's binds: it can't be changed
            if self.client.engine.commands.done_with_default_cfg:
                printing.printf('You can\'t bind the special key "%s"!\n', name)
            return
        if argc == 2:
            if self.bindings[key]:
                printing.printf('"%s" = "%s"\n', name, self.bindings[key])
            else:
                printing.printf('"%s" is not bound\n', name)
            return
        command = " ".join(self.client.engine.commands.arg(i) for i in range(2, argc))
        self.bind(key, command[:BINDING_SIZE])

    def _unbind(self) -> None:
        if self.client.engine.commands.argc() != 2:
            printing.printf("unbind <key> : remove commands from a key\n")
            return
        key = key_number(self.client.engine.commands.arg(1))
        if key == -1:
            printing.printf('"%s" isn\'t a valid key\n', self.client.engine.commands.arg(1))
            return
        self.bind(key, "")

    def _unbind_all(self) -> None:
        self.bindings[:] = [None] * kb.K_LAST

    def _bind_list(self) -> None:
        for key, command in enumerate(self.bindings):
            if command:
                printing.printf('%s "%s"\n', key_name(key), command)

    def write_bindings(self, f: TextIO) -> None:
        """The binds, for config.cfg."""
        if self.unbindall.value:
            f.write("unbindall\n")
        for key, command in enumerate(self.bindings):
            if command:
                f.write(f'bind {key_name(key)} "{command}"\n')

    def write_history(self) -> None:
        command_line = self.client.command_line
        path = self._history_path()
        try:
            with open(path, "w", encoding="latin-1", errors="replace") as f:
                f.writelines(line + "\n" for line in command_line.saved_lines())
        except OSError:
            printing.printf("Opening console history %s for writing failed!\n", path)

    def read_history(self) -> None:
        """Loads the console's history (once the game directory is known)."""
        command_line = self.client.command_line
        path = self._history_path()
        try:
            with open(path, encoding="latin-1", errors="replace") as f:
                lines = []
                while len(lines) < kb.NUM_KEY_LINES:
                    line = f.readline(kb.MAXCMDLINE - 1)  # as the C's fgets
                    if not line:
                        break
                    lines.append(line.rstrip("\r\n"))
        except OSError:
            printing.dprintf("Opening console history %s for reading failed!\n", path)
            return
        command_line.load(lines)

    def init(self) -> None:
        command_line = self.client.command_line
        command_line.lines[:] = [""] * kb.NUM_KEY_LINES
        command_line.cursor = 0
        self.unbindall = self.client.engine.cvars.get("cfg_unbindall", "1", CVAR_ARCHIVE)
        commands = {
            "bind": self._bind,
            "unbind": self._unbind,
            "unbindall": self._unbind_all,
            "bindlist": self._bind_list,
        }
        for name, command in commands.items():
            self.client.engine.commands.add_command(name, command)

    def char_event(self, key: int) -> None:
        """A typed character: to the chat, the menu or the console."""
        cls = self.client.persistent
        if cls.key_dest == state.KeyDest.MESSAGE:
            self._chat_key(key)
        elif cls.key_dest == state.KeyDest.MENU:
            self.client.menus.stack.keydown(key)
        elif self.in_console():
            self._console_key(key)

    def _with_alt_selector(self, key: int) -> int:
        """A gamepad button pressed with the alt selector held is its _ALT button.

        Unless the button is the selector, or only the plain button is bound.
        """
        if not (sdl2.backend.joy_alt_selector
                and kb.K_JOY_FIRST_BTN <= key < kb.K_JOY_FIRST_BTN_ALT):
            return key
        if self.bindings[key] == "+joyaltselector":
            return key
        alt = key + (kb.K_JOY_FIRST_BTN_ALT - kb.K_JOY_FIRST_BTN)
        return alt if self.bindings[alt] is not None or self.bindings[key] is None else key

    def _escape(self) -> None:
        """Escape: puts the help computer away, drops the chat, goes up a menu, or opens it."""
        cls = self.client.persistent
        if self.client.level.frame.player_state.stats[STAT_LAYOUTS] and (
                cls.key_dest == state.KeyDest.GAME):
            self.client.engine.commands.add_text("cmd putaway\n")
        elif cls.key_dest == state.KeyDest.MESSAGE:
            self._chat_key(kb.K_ESCAPE)
        elif cls.key_dest == state.KeyDest.MENU:
            self.client.menus.stack.keydown(kb.K_ESCAPE)
        else:
            self.client.menus.main_menus.open_main()  # pausing the game, or leaving the console

    def _runs_binding(self, key: int) -> bool:
        """Whether a key press runs its binding, rather than go to the menu or the console."""
        cls = self.client.persistent
        dest = cls.key_dest
        if dest == state.KeyDest.MENU:
            return key in MENU_KEYS
        if dest == state.KeyDest.CONSOLE:
            return key not in CONSOLE_KEYS
        if dest == state.KeyDest.GAME:
            return cls.state == state.ConnectionState.ACTIVE or key not in CONSOLE_KEYS
        return False

    def key_event(self, key: int, down: bool, special: bool) -> None:
        """A key pressed or released.

        Bindings starting with + are buttons: the press runs "+cmd key time"
        and the release "-cmd key time", even in the console, so an action
        started before it came down stops. ``special`` is a key that isn't
        also sent as a character (to ``char_event``).
        """
        cls = self.client.persistent
        time = system.milliseconds()
        key = self._with_alt_selector(key)
        self.down[key] = down

        # any key but escape (and not with shift, the console's) ends a cinematic,
        # once it has played a moment
        if down and key != kb.K_ESCAPE and not self.down[kb.K_SHIFT]:
            self.client.cinematic.abort_time = cls.realtime

        if down:
            self.repeats[key] += 1
            if key not in REPEATING_KEYS and self.repeats[key] > 1:
                return
        else:
            self.repeats[key] = 0

        if down and self.down[kb.K_ALT] and key == kb.K_ENTER:
            fullscreen = self.client.engine.cvars.get("vid_fullscreen", "0", CVAR_ARCHIVE)
            self.client.engine.cvars.set("vid_fullscreen", "0" if fullscreen.value else "1")
            self.client.engine.commands.add_text("vid_restart\n")
            return

        if key == kb.K_CONSOLE or (self.down[kb.K_SHIFT] and key == kb.K_ESCAPE):
            if down:
                self.client.console.toggle_console()
            return

        if (key >= kb.K_MOUSE1 and not self.bindings[key]
                and cls.key_dest != state.KeyDest.CONSOLE
                and cls.state == state.ConnectionState.ACTIVE):
            printing.printf("%s (%d) is unbound, hit F4 to set.\n", key_name(key), key)

        # in the attract loop every key but F1 to F12 (quick load and the like)
        # is escape
        if (self.client.level.attract_loop and cls.key_dest != state.KeyDest.MENU
                and not kb.K_F1 <= key <= kb.K_F12):
            key = kb.K_ESCAPE

        if key == kb.K_ESCAPE and not cls.disable_screen:
            if down:
                self._escape()
            return

        # the keys held, for the intermission: BUTTON_ANY in the move command
        # ends it (the only use of BUTTON_ANY)
        if down:
            if self.repeats[key] == 1:
                self.any_down += 1
        else:
            self.any_down = max(self.any_down - 1, 0)

        if not down:
            binding = self.bindings[key]
            if binding and binding[0] == "+":
                self.client.engine.commands.add_text(f"-{binding[1:]} {key} {time}\n")
            return

        if self._runs_binding(key):
            binding = self.bindings[key]
            if binding:
                if binding[0] == "+":  # a button: its key and time
                    self.client.engine.commands.add_text(f"{binding} {key} {time}\n")
                else:
                    self.client.engine.commands.add_text(binding)
                    self.client.engine.commands.add_text("\n")
            return

        # Ctrl+letter in the console and the menu isn't sent as a character
        if (self.down[kb.K_CTRL] and (self.in_console() or cls.key_dest == state.KeyDest.MENU)
                and ord("a") <= key <= ord("z")):
            special = True
        if not special:
            return  # char_event has it

        if cls.key_dest == state.KeyDest.MESSAGE:
            self._chat_key(key)
        elif cls.key_dest == state.KeyDest.MENU:
            self.client.menus.stack.keydown(key)
        elif cls.key_dest in (state.KeyDest.GAME, state.KeyDest.CONSOLE):
            self._console_key(key)

    def _history_path(self) -> str:
        portable = self.client.engine.frame_state.is_portable
        folder = filesystem.binary_dir() if portable else system.home_dir()
        return f"{folder}console_history.txt"


@dataclass(slots=True)
class CommandLine:
    """The console's typed line, with the lines typed before.

    The lines are a ring of NUM_KEY_LINES; ``edit`` is the one being typed,
    ``history`` the one up and down have got to.
    """

    client: "Client" = field(repr=False, compare=False)
    lines: list[str] = field(default_factory=lambda: [""] * kb.NUM_KEY_LINES)
    edit: int = 0
    history: int = 0
    cursor: int = 0

    @property
    def text(self) -> str:
        return self.lines[self.edit]

    def clear(self) -> None:
        self.lines[self.edit] = ""
        self.cursor = 0

    def insert(self, text: str) -> None:
        """Inserts at the cursor, if it all fits."""
        self.lines[self.edit], added = insert_chars(self.text, text, self.cursor,
                                                         kb.MAXCMDLINE)
        self.cursor += added

    def left(self) -> None:
        self.cursor = max(self.cursor - 1, 0)

    def right(self) -> None:
        self.cursor = min(self.cursor + 1, len(self.text))

    def backspace(self) -> None:
        if self.cursor > 0:
            self.lines[self.edit] = delete_chars(self.text, self.cursor - 1, 1)
            self.cursor -= 1

    def delete(self) -> None:
        self.lines[self.edit] = delete_chars(self.text, self.cursor, 1)

    def set(self, text: str) -> None:
        """Replaces the line, with the cursor at its end."""
        self.lines[self.edit] = text
        self.cursor = len(text)

    def _step(self, step: int) -> None:
        """Moves through the history to the next line typed (skipping empty ones)."""
        mask = kb.NUM_KEY_LINES - 1
        self.history = (self.history + step) & mask
        while self.history != self.edit and not self.lines[self.history]:
            self.history = (self.history + step) & mask

    def previous(self) -> None:
        self._step(-1)
        if self.history == self.edit:
            self.history = (self.edit + 1) & (kb.NUM_KEY_LINES - 1)
        self.set(self.lines[self.history])

    def next(self) -> None:
        if self.history == self.edit:
            return
        self._step(1)
        if self.history == self.edit:
            self.clear()
        else:
            self.set(self.lines[self.history])

    def submit(self) -> str:
        """Ends the line, keeping it in the history; returns it."""
        text = self.text
        self.edit = (self.edit + 1) & (kb.NUM_KEY_LINES - 1)
        self.history = self.edit
        self.clear()
        return text

    def saved_lines(self) -> list[str]:
        """The history to save, oldest first, without empty lines or repeats."""
        saved: list[str] = []
        for i in range(kb.NUM_KEY_LINES):
            line = self.lines[(self.edit + i) & (kb.NUM_KEY_LINES - 1)]
            if line and (not saved or saved[-1] != line):
                saved.append(line)
        return saved

    def load(self, lines: list[str]) -> None:
        """Starts the history from saved lines (as many as fit), typing after them."""
        for i, line in enumerate(lines[:kb.NUM_KEY_LINES]):
            self.lines[i] = line.removeprefix("]")  # old files kept the prompt
        if len(lines) < kb.NUM_KEY_LINES:
            self.edit = self.history = len(lines)
        self.clear()


@dataclass(slots=True)
class Chat:
    """The chat line being typed (messagemode)."""

    client: "Client" = field(repr=False, compare=False)
    text: str = ""
    cursor: int = 0
    team: bool = False  # say_team, not say

    def clear(self) -> None:
        self.text = ""
        self.cursor = 0


def _without_slash(text: str) -> str:
    return text[1:] if text[:1] in ("\\", "/") else text


def _complete_map(fs: "EngineFileSystem", partial: str) -> str:
    """A map name completed; with several matches, print them and return
    their common prefix (ignoring case)."""
    names = fs.list_files("maps/*.bsp", 0, 0)
    result = ""
    if not names:
        return result
    matches = []
    for path in names:
        name = path.rsplit("/", 1)[-1].split(".")[0]
        if caseless_equal(partial, name):
            result = partial[:255]
        elif partial.lower() == name[:len(partial)].lower():
            matches.append(name)
    if len(matches) == 1:
        return matches[0][:255]
    if len(matches) > 1:
        printing.printf("\n=================\n\n")
        matches.sort()
        for name in matches:
            printing.printf(f"{name}\n")
        for j, c in enumerate(matches[0]):
            if any(j >= len(m) or m[j].lower() != c.lower() for m in matches[1:]):
                break
            result = result[:j] + c
    return result


# the console's editing keys, each given the keys
CONSOLE_KEY_ACTIONS: dict[int, Callable[[Keys], object]] = {
    kb.K_ENTER: Keys._enter_command,
    kb.K_KP_ENTER: Keys._enter_command,
    kb.K_TAB: lambda keys: (keys._complete_command(), keys._complete_map_name()),
    kb.K_LEFTARROW: lambda keys: keys.client.command_line.left(),
    kb.K_RIGHTARROW: lambda keys: keys.client.command_line.right(),
    kb.K_BACKSPACE: lambda keys: keys.client.command_line.backspace(),
    kb.K_DEL: lambda keys: keys.client.command_line.delete(),
    kb.K_UPARROW: lambda keys: keys.client.command_line.previous(),
    kb.K_DOWNARROW: lambda keys: keys.client.command_line.next(),
    **dict.fromkeys((kb.K_PGUP, kb.K_MWHEELUP, kb.K_MOUSE4), lambda keys: keys._scroll(-2)),
    **dict.fromkeys((kb.K_PGDN, kb.K_MWHEELDOWN, kb.K_MOUSE5),
                    lambda keys: keys._scroll(2)),
    kb.K_HOME: Keys._home,
    kb.K_END: Keys._end,
}
# Ctrl+H, P and N are backspace, up and down
CTRL_EDIT_KEYS = {ord("h"): kb.K_BACKSPACE, ord("p"): kb.K_UPARROW, ord("n"): kb.K_DOWNARROW}


