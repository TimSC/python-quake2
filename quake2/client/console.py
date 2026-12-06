"""The console (Yamagi's cl_console.c).

Everything printed goes through ``console_print`` into the scrollback, a
``Console`` (the client's ``console``) of fixed-width lines. The console draws pulled
down over the screen (``draw_console``), and its last few lines draw over
the game for a few seconds (``draw_notify``). ``condump`` writes the
scrollback to a file.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import time
from dataclasses import dataclass, field
from typing import Any

from quake2.client import key_numbers, main, screen, state
from quake2.client.menu import menu
from quake2.client.sound.music import MusicStatus
from quake2.client.vid import vid
from quake2.engine import filesystem, printing, protocol
from quake2.engine.engine import engine

INPUT_INDICATOR = ord("]")  # the prompt in front of the typed line
INPUT_CURSOR = 11
NUM_NOTIFY_TIMES = 4  # the lines that draw over the game
TEXT_SIZE = 32768  # the C's buffer: the scrollback is this many characters
COLORED = 128  # the high bit: the other colour of the font


@dataclass(slots=True)
class Console:
    """The scrollback: a ring of ``totallines`` lines, ``linewidth`` wide.

    Line ``n`` (``current`` is the one being written) is ``lines[n %
    totallines]``; a line is held without its trailing spaces.
    """

    initialized: bool = False
    lines: list[str] = field(default_factory=list)
    current: int = 0  # the line the next text goes on
    x: int = 0  # where on it
    display: int = 0  # the line drawn at the bottom (less than current when scrolled back)
    ormask: int = 0  # COLORED while printing chat
    linewidth: int = -1
    totallines: int = 0
    vislines: int = 0  # the height in pixels it was drawn down to
    # when each of the last lines was printed (cls.realtime), for draw_notify;
    # 0 is no line
    times: list[int] = field(default_factory=lambda: [0] * NUM_NOTIFY_TIMES)
    carriage_return: bool = False  # the next character overwrites the line
    notifytime: Any = None

    def resize(self, width: int) -> None:
        """Rewraps the scrollback to ``width`` characters, keeping its last lines.

        Under 1 (no video yet) it's an empty console of 38.
        """
        if width == self.linewidth:
            return
        if width < 1:
            self.linewidth = 38
            self.totallines = TEXT_SIZE // self.linewidth
            self.lines = [""] * self.totallines
        else:
            old_lines, old_total = self.lines, self.totallines
            kept = min(old_total, TEXT_SIZE // width)
            chars = min(self.linewidth, width)
            self.linewidth = width
            self.totallines = TEXT_SIZE // width
            self.lines = [""] * self.totallines
            for i in range(kept):
                self.lines[self.totallines - 1 - i] = (
                    old_lines[(self.current - i + old_total) % old_total][:chars])
            self.clear_notify()
        self.current = self.totallines - 1
        self.display = self.current

    def line(self, n: int) -> str:
        """Line n, padded to the width."""
        return self.lines[n % self.totallines].ljust(self.linewidth)

    def linefeed(self) -> None:
        self.x = 0
        if self.display == self.current:
            self.display += 1  # follow the text, unless scrolled back
        self.current += 1
        self.lines[self.current % self.totallines] = ""

    def write(self, text: str, now: int) -> None:
        """Adds printed text: wraps words, and stamps each new line with ``now``.

        Text starting with \\1 or \\2 is in the other colour. A \\r goes back
        to the start of the line, for the next text to overwrite.
        """
        if not self.initialized:
            return
        mask = 0
        if text[:1] in ("\x01", "\x02"):
            mask = COLORED
            text = text[1:]
        for i, c in enumerate(text):
            # a word that fits on a line but not on this one starts the next
            word = 0
            while word < self.linewidth and i + word < len(text) and text[i + word] > " ":
                word += 1
            if word != self.linewidth and self.x + word > self.linewidth:
                self.x = 0

            if self.carriage_return:
                self.current -= 1
                self.carriage_return = False
            if not self.x:
                self.linefeed()
                if self.current >= 0:
                    self.times[self.current % NUM_NOTIFY_TIMES] = now

            if c == "\n":
                self.x = 0
            elif c == "\r":
                self.x = 0
                self.carriage_return = True
            else:
                y = self.current % self.totallines
                line = self.lines[y].ljust(self.x)
                char = chr(ord(c) | mask | self.ormask)
                self.lines[y] = line[:self.x] + char + line[self.x + 1:]
                self.x += 1
                if self.x >= self.linewidth:
                    self.x = 0

    def clear(self) -> None:
        self.lines = [""] * self.totallines

    def clear_notify(self) -> None:
        self.times = [0] * NUM_NOTIFY_TIMES

    def notify_lines(self, now: int, seconds: float) -> list[str]:
        """The last lines printed in the last ``seconds``, oldest first."""
        shown = []
        for n in range(self.current - NUM_NOTIFY_TIMES + 1, self.current + 1):
            if n < 0:
                continue
            printed = self.times[n % NUM_NOTIFY_TIMES]
            if printed and now - printed <= seconds * 1000:
                shown.append(self.line(n))
        return shown

    def dump_lines(self) -> list[str]:
        """The scrollback as condump writes it.

        From the first line with text, without trailing spaces, in the plain
        colour. A character that is 0 without its colour ends its line, as
        the C's string does.
        """
        first = self.current - self.totallines + 1
        while first <= self.current and not self.line(first).strip(" "):
            first += 1
        dumped = []
        for n in range(first, self.current + 1):
            plain = "".join(chr(ord(c) & 0x7F) for c in self.line(n).rstrip(" "))
            dumped.append(plain.split("\0", 1)[0])
        return dumped


def console_print(text: str) -> None:
    """Adds printed text to the console (what Com_Printf prints)."""
    console = main.client.console
    console.write(text, main.cls.realtime)


def check_resize() -> None:
    """Fits the console to the screen width, at the console's scale."""
    console = main.client.console
    width = int(vid.display.width / screen.console_scale()) // 8 - 2
    # the typed line has to fit in MAXCMDLINE with its prompt and the C's \0
    console.resize(min(width, key_numbers.MAXCMDLINE - 2))


def draw_string(x: float, y: float, text: str, scale: float) -> None:
    for c in text:
        vid.draw_char_scaled(x, y, ord(c), scale)
        x += 8 * scale


def draw_alt_string(x: float, y: float, text: str, scale: float) -> None:
    """A string in the font's other colour."""
    for c in text:
        vid.draw_char_scaled(x, y, ord(c) ^ COLORED, scale)
        x += 8 * scale


def _toggle_music(playing: int) -> None:
    """Pauses or resumes the music with the game, if ogg_pausewithgame."""
    if engine.cvars.value("ogg_pausewithgame") == 1 and main.client.music.status == playing:
        engine.commands.add_text("ogg toggle\n")


def toggle_console() -> None:
    """The toggleconsole command: a single player game pauses while it's down."""
    console = main.client.console
    screen.end_loading_plaque()
    cls = main.cls
    if main.cl.attract_loop:
        engine.commands.add_text("killserver\n")
        return
    if cls.state == state.ConnectionState.DISCONNECTED:
        engine.commands.add_text("d1\n")  # start the demo loop again
        return

    main.client.command_line.clear()
    console.clear_notify()
    was_down = cls.key_dest == state.KeyDest.CONSOLE
    menu.force_menu_off()  # (sets key_dest)
    if was_down:
        engine.cvars.set("paused", "0")
        _toggle_music(MusicStatus.PAUSE)
    else:
        cls.key_dest = state.KeyDest.CONSOLE
        if engine.cvars.value("maxclients") == 1 and printing.server_state():
            engine.cvars.set("paused", "1")
            _toggle_music(MusicStatus.PLAY)


def toggle_chat() -> None:
    console = main.client.console
    cls = main.cls
    main.client.command_line.clear()
    if cls.key_dest == state.KeyDest.CONSOLE:
        if cls.state == state.ConnectionState.ACTIVE:
            menu.force_menu_off()
            cls.key_dest = state.KeyDest.GAME
    else:
        cls.key_dest = state.KeyDest.CONSOLE
    console.clear_notify()


def _message_mode(team: bool) -> None:
    main.client.chat.team = team
    main.cls.key_dest = state.KeyDest.MESSAGE


def dump() -> None:
    """The condump command: writes the scrollback to <gamedir>/<name>.txt."""
    console = main.client.console
    if engine.commands.argc() != 2:
        printing.printf("usage: condump <filename>\n")
        return
    if console.linewidth >= 1024:
        printing.printf("con.linewidth too large!\n")
        return
    # a server can stuff this command: keep the file in the game directory
    if ".." in engine.commands.arg(1):
        printing.printf("Refusing to dump to a path with ..\n")
        return

    name = f"{filesystem.gamedir()}/{engine.commands.arg(1)}.txt"
    printing.printf("Dumped console text to %s.\n", name)
    filesystem.create_path(name)
    try:
        with open(name, "w", encoding="latin-1", errors="replace") as f:
            f.writelines(line + "\n" for line in console.dump_lines())
    except OSError:
        printing.printf("ERROR: couldn't open.\n")


COMMANDS = {
    "toggleconsole": toggle_console,
    "togglechat": toggle_chat,
    "messagemode": lambda: _message_mode(False),
    "messagemode2": lambda: _message_mode(True),
    "clear": lambda: main.client.console.clear(),
    "condump": dump,
}


def init() -> None:
    console = main.client.console
    console.linewidth = -1
    check_resize()
    printing.printf("Console initialized.\n")
    console.notifytime = engine.cvars.get("con_notifytime", "3", 0)
    for name, command in COMMANDS.items():
        engine.commands.add_command(name, command)
    console.initialized = True


def _blink() -> int:
    """1 or 0, changing every 256 ms: the cursors' blink."""
    return (int(main.cls.realtime) >> 8) & 1


def _draw_input() -> None:
    """The line being typed, with its prompt and cursor, at the console's foot."""
    console = main.client.console
    cls = main.cls
    if cls.key_dest == state.KeyDest.MENU:
        return
    # the console draws it while down, and always when not in a game
    in_game = cls.state == state.ConnectionState.ACTIVE
    if cls.key_dest != state.KeyDest.CONSOLE and in_game:
        return

    scale = screen.console_scale()
    text = main.client.command_line.text
    cursor = main.client.command_line.cursor
    y = console.vislines - 22 * scale
    if cursor >= console.linewidth - 1:
        # scrolled sideways, over the prompt
        offset = 1 + cursor - console.linewidth
        text = text[offset:]
        cursor -= offset
        prompt = 0
    else:
        vid.draw_char_scaled(8 * scale, y, INPUT_INDICATOR, scale)
        prompt = 1

    for i in range(console.linewidth - prompt):
        if i == cursor and _blink():
            ch = INPUT_CURSOR
        elif i < len(text):
            ch = ord(text[i])
        else:
            ch = 10 if i == cursor else ord(" ")
        vid.draw_char_scaled(((i + 1 + prompt) << 3) * scale, y, ch, scale)


def _draw_line(text: str, y: float, scale: float) -> None:
    console = main.client.console
    for x in range(console.linewidth):
        vid.draw_char_scaled(((x + 1) << 3) * scale, y, ord(text[x]), scale)


def draw_notify() -> None:
    """The last lines printed, over the top of the game, and the chat being typed."""
    console = main.client.console
    scale = screen.console_scale()
    v = 0
    for text in console.notify_lines(main.cls.realtime, console.notifytime.value):
        _draw_line(text, v * scale, scale)
        v += 8

    if main.cls.key_dest == state.KeyDest.MESSAGE:
        if main.client.chat.team:
            draw_string(8 * scale, v * scale, "say_team:", scale)
            skip = 11
        else:
            draw_string(8 * scale, v * scale, "say:", scale)
            skip = 5
        # the end of the chat, as much as fits
        room = (vid.display.width >> 3) - (skip + 1)
        text = main.client.chat.text
        if len(text) > room:
            text = text[len(text) - room:]
        for x, c in enumerate(text):
            vid.draw_char_scaled(((x + skip) << 3) * scale, v * scale, ord(c), scale)
        vid.draw_char_scaled(((len(text) + skip) << 3) * scale, v * scale, 10 + _blink(), scale)
        v += 8

    if v:
        screen.add_dirty_point(0, 0)
        screen.add_dirty_point(vid.display.width - 1, v)


def download_bar(name: str, percent: int, linewidth: int) -> str:
    """The download's file name and progress bar, as the console's last line."""
    name = name.rsplit("/", 1)[-1]
    end = linewidth - (linewidth * 7) // 40
    longest = linewidth // 3
    if len(name) > longest:
        width = end - longest - 11
        name = name[:longest] + "..."
    else:
        width = end - len(name) - 8
    dot = width * percent // 100 if percent else 0
    bar = "".join("\x83" if j == dot else "\x81" for j in range(width))
    return f"{name}: \x80{bar}\x82 {percent:02d}%"


def draw_console(frac: float) -> None:
    """The console pulled down over ``frac`` of the screen."""
    console = main.client.console
    width, height = vid.display.width, vid.display.height
    scale = screen.console_scale()
    lines = min(int(height * frac), height)
    if lines <= 0:
        return

    vid.draw_stretch_pic(0, -height + lines, width, height, "conback")
    screen.add_dirty_point(0, 0)
    screen.add_dirty_point(width - 1, lines - 1)

    # the version and the clock, bottom right
    version = f"{protocol.APPNAME} v{protocol.YQ2VERSION}"[:47]
    for x, c in enumerate(version):
        vid.draw_char_scaled(width - ((len(version) * 8 + 5) * scale) + x * 8 * scale,
                            lines - 35 * scale, COLORED + ord(c), scale)
    clock = time.strftime("%H:%M:%S - %m/%d/%Y", time.localtime())[:47]
    for x in range(21):
        vid.draw_char_scaled(width - (173 * scale) + x * 8 * scale, lines - 25 * scale,
                            COLORED + (ord(clock[x]) if x < len(clock) else 0), scale)

    # the text, from the bottom up
    console.vislines = lines
    rows = (lines - 22) >> 3
    y = int((lines - 30 * scale) / scale)
    if console.display != console.current:
        # arrows to show it's scrolled back
        for x in range(0, console.linewidth, 4):
            vid.draw_char_scaled(((x + 1) << 3) * scale, y * scale, ord("^"), scale)
        y -= 8
        rows -= 1
    row = console.display
    for _ in range(rows):
        if row < 0 or console.current - row >= console.totallines:
            break  # the start of the scrollback
        _draw_line(console.line(row), y * scale, scale)
        y -= 8
        row -= 1

    cls = main.cls
    if cls.download_name and (cls.download or cls.download_position):
        bar = download_bar(cls.download_name, cls.download_percent, console.linewidth)
        y = int((lines - 12 * scale) / scale)
        for i, c in enumerate(bar):
            vid.draw_char_scaled(((i + 1) << 3) * scale, y * scale, ord(c), scale)

    _draw_input()
