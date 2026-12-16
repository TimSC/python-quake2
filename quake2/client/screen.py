"""The 2D screen over the view (Yamagi's cl_screen.c).

``update_screen`` draws each frame: the loading plaque, a cinematic, or
the 3D view with the status bar and layouts (the server's little layout
language, run by ``execute_layout``), the center print, the graphs, the
pause picture, the console and the menu. The screen's state between
frames is a ``Screen`` (the client's ``screen``).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from quake2.client import console
from quake2.client.state import CMD_BACKUP, ConnectionState, KeyDest
from quake2.client.vid import vid
from quake2.engine import printing
from quake2.platform import system
from quake2.shared.game_api import (
    CVAR_ARCHIVE,
    MAX_STATS,
    STAT_AMMO,
    STAT_ARMOR,
    STAT_FLASHES,
    STAT_HEALTH,
)
from quake2.shared.limits import (
    CS_IMAGES,
    CS_STATUSBAR,
    MAX_CLIENTS,
    MAX_CONFIGSTRINGS,
    MAX_IMAGES,
)
from quake2.shared.text import parse_float, parse_int, parse_token

if TYPE_CHECKING:
    from quake2.client.main import Client

STAT_MINUS = 10  # the minus sign's picture in NUMBER_PICS
CHAR_SIZE = 8
CHARACTER_WIDTH = 16  # a status bar digit
STAT_LAYOUTS = 13
# the status bar's digits and minus, in green and in red (the "alt" ones)
NUMBER_PICS = (
    tuple(f"num_{i}" for i in range(10)) + ("num_minus",),
    tuple(f"anum_{i}" for i in range(10)) + ("anum_minus",),
)
GRAPH_SAMPLES = 2024
# the line drawn around a center print echoed to the console
CENTER_PRINT_RULE = "\n\n\35" + "\36" * 35 + "\37\n\n"
CENTER_LINE = 40  # the characters of a center print line


@dataclass(slots=True)
class ScreenCvars:
    """The screen's cvars (made by ``init``)."""

    viewsize: Any
    conspeed: Any
    centertime: Any
    showturtle: Any
    showpause: Any
    netgraph: Any
    timegraph: Any
    debuggraph: Any
    graphheight: Any
    graphscale: Any
    graphshift: Any
    drawall: Any
    hudscale: Any
    consolescale: Any
    menuscale: Any


@dataclass(slots=True)
class Rect:
    """A rectangle of the screen, in pixels."""

    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0


@dataclass(slots=True)
class DirtyRect:
    """The part of the screen drawn on, for the software renderer's tile clearing."""

    x1: float = 0
    y1: float = 0
    x2: float = 0
    y2: float = 0

    def copy(self) -> "DirtyRect":
        return DirtyRect(self.x1, self.y1, self.x2, self.y2)


@dataclass(slots=True)
class CenterPrint:
    text: str = ""
    time_start: float = 0.0
    time_left: float = 0.0  # seconds still to show it
    lines: int = 0


class _Layout:
    """A layout string being run: its tokens, and where drawing is."""

    def __init__(self, text: str, scale: float) -> None:
        self.text = text
        self.cursor: int | None = 0
        self.scale = scale
        self.x = 0
        self.y = 0

    def next(self) -> str:
        token, self.cursor = parse_token(self.text, self.cursor)
        return token

    def number(self) -> int:
        return parse_int(self.next())


class Screen:
    """The screen's state between frames."""

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        # the layout commands, with this screen's
        self.layout_commands: dict[str, Callable[[_Layout], None]] = LAYOUT_COMMANDS | {
            "pic": self._layout_pic,
            "client": self._layout_client,
            "ctf": self._layout_ctf,
            "picn": self._layout_picn,
            "num": self._layout_num,
            "hnum": self._layout_health,
            "anum": self._layout_ammo,
            "rnum": self._layout_armor,
            "stat_string": self._layout_stat_string,
            "if": self._layout_if,
        }
        self.initialized = False  # ready to draw
        self.cvars: ScreenCvars | None = None
        # 0 none, 1 the loading plaque, 2 the plaque over black
        self.draw_loading = 0
        self.con_current = 0.0  # how far down the console is, moving to conlines
        self.conlines = 0.0  # 0 to 1: how far down it should be
        self.vrect = Rect()  # where the 3D view goes
        self.center = CenterPrint()
        self.crosshair_pic = ""
        # the HUD's opacity this frame, which the renderer may lower while
        # it draws the view (Q2RTX's scr.hud_alpha: vkpt's photo mode)
        self.hud_alpha = 1.0
        self.crosshair_width = 0
        self.crosshair_height = 0
        # the debug graph's samples: value and color
        self.graph_values = [0.0] * GRAPH_SAMPLES
        self.graph_colors = [0] * GRAPH_SAMPLES
        self.graph_current = 0
        self.dirty = DirtyRect()
        self.old_dirty = [DirtyRect(), DirtyRect()]
        # the frame counter (cl_showfps): the last 60 frame times (us)
        self.frame_times = [0] * 60
        self.frame_index = 0
        self.frame_time = 0

    def _scale(self, value: float) -> float:
        if not self.initialized:
            return 1
        if value < 0:
            return default_scale()
        return clamp_scale(value)

    def hud_scale(self) -> float:
        if self.initialized and self.cvars.hudscale.value == 0:
            return 0  # a scale of 0 hides the HUD
        return self._scale(self.cvars.hudscale.value if self.initialized else 0)

    def console_scale(self) -> float:
        return self._scale(self.cvars.consolescale.value if self.initialized else 0)

    def menu_scale(self) -> float:
        return self._scale(self.cvars.menuscale.value if self.initialized else 0)

    def debug_graph(self, value: float, color: int) -> None:
        """Adds a sample to the graph (netgraph, timegraph, debuggraph)."""
        index = self.graph_current & (GRAPH_SAMPLES - 1)
        self.graph_values[index] = value
        self.graph_colors[index] = color
        self.graph_current += 1

    def add_netgraph(self) -> None:
        """A packet was just read: its drops, suppressions and ping on the graph."""
        cl = self.client.level
        cvars = self.cvars
        if cvars.debuggraph.value or cvars.timegraph.value:
            return  # the graph is in use
        cls = self.client.persistent
        for _ in range(cls.netchan.dropped):
            self.debug_graph(30, 0x40)
        for _ in range(cl.suppress_count):
            self.debug_graph(30, 0xDF)
        # this packet's latency
        acknowledged = cls.netchan.incoming_acknowledged & (CMD_BACKUP - 1)
        ping = int((cls.realtime - cl.cmd_time[acknowledged]) / 30)
        self.debug_graph(min(ping, 30), 0xD0)

    def _draw_debug_graph(self) -> None:
        cvars = self.cvars
        vrect = self.vrect
        width = vrect.width
        x = vrect.x
        y = vrect.y + vrect.height
        height = cvars.graphheight.value
        vid.draw_fill(x, y - height, width, height, 8)
        for a in range(width):
            # the C reads a 1024 sample ring of its 2024 samples
            i = (self.graph_current - 1 - a + 1024) & 1023
            v = self.graph_values[i] * cvars.graphscale.value + cvars.graphshift.value
            if v < 0:
                v += height * (1 + int(-v / height))
            h = int(math.fmod(int(v), int(height)))
            vid.draw_fill(x + width - 1 - a, y - h, 1, h, self.graph_colors[i])

    def center_print(self, text: str) -> None:
        """Shows ``text`` in the middle of the screen for scr_centertime, and on the console."""
        center = self.center
        center.text = text[:1024 - 1]
        center.time_left = self.cvars.centertime.value
        center.time_start = self.client.level.time
        center.lines = 1 + text.count("\n")

        printing.printf(CENTER_PRINT_RULE)
        start: int | None = 0
        while start is not None:
            width = _line_width(text, start)
            line = " " * ((CENTER_LINE - width) // 2) + text[start:start + width] + "\n"
            printing.printf("%s", line)
            start = _next_line(text, start)
        printing.printf(CENTER_PRINT_RULE)
        self.client.console.clear_notify()

    def _draw_center_string(self) -> None:
        text = self.center.text
        scale = self.console_scale()
        char_width = char_height = 8
        if self.center.lines <= 4:
            y = int((vid.display.height * 0.35) / scale)
        else:
            y = int(48 / scale)
        start: int | None = 0
        while start is not None:
            width = _line_width(text, start)
            x = int(((vid.display.width / scale) - (width * char_width)) / 2)
            self.add_dirty_point(x, y)
            for j in range(width):
                vid.draw_char_scaled(x * scale, y * scale, ord(text[start + j]), scale)
                x += char_width
            self.add_dirty_point(x, y + char_height)
            y += char_height
            start = _next_line(text, start)

    def _check_draw_center_string(self) -> None:
        self.center.time_left -= self.client.persistent.render_frame_time
        if self.center.time_left > 0:
            self._draw_center_string()

    def _calc_vrect(self) -> None:
        vrect = self.vrect
        if vid.path_traced():
            # Q2RTX's viewsize is vkpt's render scale (25 to 200, which
            # vkpt keeps it to): the view fills the screen
            vrect.x, vrect.y = 0, 0
            vrect.width, vrect.height = vid.display.width, vid.display.height
            return
        viewsize = self.cvars.viewsize
        if viewsize.value < 40:
            self.engine.cvars.set("viewsize", "40")
        if viewsize.value > 100:
            self.engine.cvars.set("viewsize", "100")
        vrect.x, vrect.y, vrect.width, vrect.height = calc_vrect(
            vid.display.width, vid.display.height, viewsize.value)

    def _draw_net(self) -> None:
        """The "net" picture when the connection is behind."""
        cls = self.client.persistent
        netchan = cls.netchan
        if netchan.outgoing_sequence - netchan.incoming_acknowledged < CMD_BACKUP - 1:
            return
        scale = self.menu_scale()
        vid.draw_pic_scaled(self.vrect.x + 64 * scale, self.vrect.y, "net", scale)

    def _draw_pause(self) -> None:
        # scr_showpause 0: off, for screenshots
        if not self.cvars.showpause.value or not self.client.cvars.paused.value:
            return
        scale = self.menu_scale()
        w, _ = vid.pic_size("pause")
        vid.draw_pic_scaled((vid.display.width - w * scale) / 2,
                            vid.display.height / 2 + 8 * scale,
                           "pause", scale)

    def _draw_loading_plaque(self) -> None:
        scale = self.menu_scale()
        w, h = vid.pic_size("loading")
        vid.draw_pic_scaled((vid.display.width - w * scale) / 2,
                            (vid.display.height - h * scale) / 2,
                           "loading", scale)

    def run_console(self) -> None:
        """Slides the console up or down."""
        conspeed = self.cvars.conspeed
        # it must be positive
        if conspeed.value < 0.1:
            self.engine.cvars.set("scr_conspeed", "0.1")
        # half the screen when it's open
        self.conlines = 0.5 if self.client.persistent.key_dest == KeyDest.CONSOLE else 0
        step = conspeed.value * self.client.persistent.render_frame_time
        if self.conlines < self.con_current:
            self.con_current = max(self.con_current - step, self.conlines)
        elif self.conlines > self.con_current:
            self.con_current = min(self.con_current + step, self.conlines)

    def _draw_console(self) -> None:
        self.client.console.check_resize()
        state = self.client.persistent.state
        if state in (ConnectionState.DISCONNECTED, ConnectionState.CONNECTING):
            # the console fills the screen
            self.client.console.draw_console(1.0)
            return
        if state != ConnectionState.ACTIVE or not self.client.level.refresh_prepped:
            # connected, but nothing to draw yet
            self.client.console.draw_console(0.5)
            vid.draw_fill(0, vid.display.height / 2, vid.display.width, vid.display.height / 2, 0)
            return
        if self.con_current:
            self.client.console.draw_console(self.con_current)
        elif self.client.persistent.key_dest in (KeyDest.GAME, KeyDest.MESSAGE):
            # only the notify lines in the game
            self.client.console.draw_notify()

    def begin_loading_plaque(self) -> None:
        """Shows the loading plaque, and stops drawing until the level is in."""
        cls = self.client.persistent
        cl = self.client.level
        self.client.sound.stop_all_sounds()
        cl.sound_prepped = False  # no ambient sounds
        self.client.music.stop()
        if cls.disable_screen:
            return
        if self.engine.frame_cvars.developer.value:
            # No plaque, so the palette isn't reset later on: make sure the
            # cinematic's isn't left on the world.
            if cl.cinematic_time > 0:
                vid.set_palette(None)
            return
        # not at the console
        if cls.state == ConnectionState.DISCONNECTED:
            return
        if cls.key_dest == KeyDest.CONSOLE:
            return
        # over black after a cinematic
        self.draw_loading = 2 if cl.cinematic_time > 0 else 1
        self.update_screen()
        self.draw_loading = 0
        self.client.cinematic.stop()
        cls.disable_screen = system.milliseconds()
        cls.disable_server_count = cl.server_count

    def end_loading_plaque(self) -> None:
        self.client.persistent.disable_screen = 0
        self.client.console.clear_notify()

    def _timerefresh(self) -> None:
        """timerefresh [anything]: renders the view turning a full circle, and times it."""
        cl = self.client.level
        if self.client.persistent.state != ConnectionState.ACTIVE:
            return
        start = system.milliseconds()
        if self.engine.commands.argc() == 2:
            # without page flipping
            for _ in range(1000):
                vid.begin_frame(0)
                for i in range(128):
                    cl.refdef.viewangles[1] = i / 128.0 * 360.0
                    vid.render_frame(cl.refdef)
                vid.end_frame()
        else:
            for i in range(128):
                cl.refdef.viewangles[1] = i / 128.0 * 360.0
                vid.begin_frame(0)
                vid.render_frame(cl.refdef)
                vid.end_frame()
        time = (system.milliseconds() - start) / 1000.0
        printing.printf("%f seconds (%f fps)\n", time, 128 / time)

    def add_dirty_point(self, x: float, y: float) -> None:
        dirty = self.dirty
        dirty.x1 = min(dirty.x1, x)
        dirty.x2 = max(dirty.x2, x)
        dirty.y1 = min(dirty.y1, y)
        dirty.y2 = max(dirty.y2, y)

    def dirty_screen(self) -> None:
        self.add_dirty_point(0, 0)
        self.add_dirty_point(vid.display.width - 1, vid.display.height - 1)

    def _tile_clear(self) -> None:
        """Redraws the tiled background around a smaller view."""
        vrect = self.vrect
        if self.con_current == 1.0:
            return  # a full screen console
        if self.cvars.viewsize.value == 100 or vid.path_traced():
            return  # a full screen view
        if self.client.level.cinematic_time > 0:
            return  # a full screen cinematic
        width, height = vid.display.width, vid.display.height
        # The damage tracking below saves the software renderer about 10%;
        # OpenGL has to redraw the borders after each glClear, so the other
        # renderers draw them every frame.
        if vid.video.cvars.renderer.string != "soft":
            vid.draw_tile_clear(vrect.x, 0, vrect.width, vrect.y, "backtile")  # top
            vid.draw_tile_clear(vrect.x, vrect.y + vrect.height, vrect.width, height,
                               "backtile")  # bottom
            vid.draw_tile_clear(0, 0, vrect.x, height, "backtile")  # left
            vid.draw_tile_clear(vrect.x + vrect.width, 0, width, height, "backtile")  # right
            return

        # what to clear: the last three frames' drawing, for triple buffering
        clear = self.dirty.copy()
        for old in self.old_dirty:
            clear.x1 = min(clear.x1, old.x1)
            clear.x2 = max(clear.x2, old.x2)
            clear.y1 = min(clear.y1, old.y1)
            clear.y2 = max(clear.y2, old.y2)
        self.old_dirty = [self.dirty.copy(), self.old_dirty[0]]
        self.dirty = DirtyRect(9999, 9999, -9999, -9999)
        # nothing under the console
        clear.y1 = max(clear.y1, self.con_current * height)
        if clear.y2 <= clear.y1:
            return  # nothing disturbed
        top = vrect.y
        bottom = top + vrect.height - 1
        left = vrect.x
        right = left + vrect.width - 1
        if clear.y1 < top:
            # above the view
            i = min(clear.y2, top - 1)
            vid.draw_tile_clear(clear.x1, clear.y1, clear.x2 - clear.x1 + 1, i - clear.y1 + 1,
                               "backtile")
            clear.y1 = top
        if clear.y2 > bottom:
            # below
            i = max(clear.y1, bottom + 1)
            vid.draw_tile_clear(clear.x1, i, clear.x2 - clear.x1 + 1, clear.y2 - i + 1, "backtile")
            clear.y2 = bottom
        if clear.x1 < left:
            # left
            i = min(clear.x2, left - 1)
            vid.draw_tile_clear(clear.x1, clear.y1, i - clear.x1 + 1, clear.y2 - clear.y1 + 1,
                               "backtile")
            clear.x1 = left
        if clear.x2 > right:
            # right
            i = max(clear.x1, right + 1)
            vid.draw_tile_clear(i, clear.y1, clear.x2 - i + 1, clear.y2 - clear.y1 + 1, "backtile")
            clear.x2 = right

    def draw_field(self, x: float, y: float, color: int, width: int, value: int,
                   scale: float) -> None:
        """A number in the status bar's big digits, right-aligned in ``width`` (up to 5)."""
        if width < 1:
            return
        width = min(width, 5)
        self.add_dirty_point(x, y)
        self.add_dirty_point(x + (width * CHARACTER_WIDTH + 2) * scale, y + scale * 24)
        digits = str(int(value))[:15]
        shown = min(len(digits), width)
        x += (2 + CHARACTER_WIDTH * (width - shown)) * scale
        for ch in digits[:shown]:
            pic = STAT_MINUS if ch == "-" else ord(ch) - ord("0")
            vid.draw_pic_scaled(x, y, NUMBER_PICS[color][pic], scale)
            x += CHARACTER_WIDTH * scale

    def touch_pics(self) -> None:
        """Loads the status bar's digits and the crosshair."""
        for pics in NUMBER_PICS:
            for pic in pics:
                vid.find_pic(pic)
        crosshair = self.client.view.cvars.crosshair
        if not crosshair.value:
            return
        if crosshair.value > 3 or crosshair.value < 0:
            crosshair.value = 3
        self.crosshair_pic = f"ch{int(crosshair.value)}"
        self.crosshair_width, self.crosshair_height = vid.pic_size(self.crosshair_pic)
        if not self.crosshair_width:
            self.crosshair_pic = ""

    def _stat(self, layout: _Layout, what: str) -> int | None:
        """The stat whose index is the next token, or None (and a message) for a bad index."""
        index = layout.number()
        if index < 0 or index >= MAX_STATS:
            printing.dprintf("%s: bad stats index %d (0x%x) in %s\n",
                                     "SCR_ExecuteLayoutString", index, index, what)
            return None
        return self.client.level.frame.player_state.stats[index]

    def _draw_pic(self, layout: _Layout, name: str, w: int, h: int) -> None:
        self.add_dirty_point(layout.x, layout.y)
        self.add_dirty_point(layout.x + (w - 1) * layout.scale, layout.y + (h - 1) * layout.scale)
        vid.draw_pic_scaled(layout.x, layout.y, name, layout.scale)

    def _layout_pic(self, layout: _Layout) -> None:
        """pic <stat>: the image whose index is in the stat."""
        value = self._stat(layout, "pic")
        if value is None:
            return
        if value >= MAX_IMAGES:
            printing.dprintf("%s: Pic %d >= MAX_IMAGES in pic\n",
                                     "SCR_ExecuteLayoutString", value)
            return
        name = self.client.level.configstrings[CS_IMAGES + value]
        if name:
            self._draw_pic(layout, name, *vid.pic_size(name))

    def _client_block(self, layout: _Layout) -> Any:
        """The position and client of a scoreboard block; None for a bad client."""
        scale = layout.scale
        layout.x = int(vid.display.width / 2 - scale * 160 + scale * layout.number())
        layout.y = int(vid.display.height / 2 - scale * 120 + scale * layout.number())
        self.add_dirty_point(layout.x, layout.y)
        self.add_dirty_point(layout.x + scale * 159, layout.y + scale * 31)
        value = layout.number()
        if value >= MAX_CLIENTS or value < 0:
            printing.dprintf("%s: client >= MAX_CLIENTS in client\n",
                                     "SCR_ExecuteLayoutString")
            return None
        return value

    def _layout_client(self, layout: _Layout) -> None:
        """client <x> <y> <client> <score> <ping> <time>: a deathmatch scoreboard block."""
        value = self._client_block(layout)
        if value is None:
            return
        cl = self.client.level
        ci = cl.client_info[value]
        score, ping, time = layout.number(), layout.number(), layout.number()
        x, y, scale = layout.x, layout.y, layout.scale
        console.draw_alt_string(x + scale * 32, y, ci.name, scale)
        console.draw_alt_string(x + scale * 32, y + scale * CHAR_SIZE, "Score: ", scale)
        console.draw_alt_string(x + scale * (32 + 7 * CHAR_SIZE), y + scale * CHAR_SIZE,
                                       str(score), scale)
        console.draw_string(x + scale * 32, y + scale * 16, f"Ping:  {ping}", scale)
        console.draw_string(x + scale * 32, y + scale * 24, f"Time:  {time}", scale)
        if not ci.icon:
            ci = cl.base_client_info
        vid.draw_pic_scaled(x, y, ci.icon_name, scale)

    def _layout_ctf(self, layout: _Layout) -> None:
        """ctf <x> <y> <client> <score> <ping>: a CTF scoreboard line."""
        value = self._client_block(layout)
        if value is None:
            return
        cl = self.client.level
        score, ping = layout.number(), layout.number()
        block = f"{score:3d} {min(ping, 999):3d} {cl.client_info[value].name[:12]:<12}"
        draw = console.draw_alt_string if value == cl.player_number else console.draw_string
        draw(layout.x, layout.y, block, layout.scale)

    def _layout_picn(self, layout: _Layout) -> None:
        """picn <name>: an image by name."""
        name = layout.next()
        self._draw_pic(layout, name, *vid.pic_size(name))

    def _layout_num(self, layout: _Layout) -> None:
        """num <width> <stat>: a stat in big digits."""
        width = layout.number()
        value = self.client.level.frame.player_state.stats[layout.number()]
        self.draw_field(layout.x, layout.y, 0, width, value, layout.scale)

    def _layout_health(self, layout: _Layout) -> None:
        """hnum: the health, red and flashing when low."""
        cl = self.client.level
        stats = cl.frame.player_state.stats
        value = stats[STAT_HEALTH]
        if value > 25:
            color = 0
        elif value > 0:
            color = _flashing(cl.frame.server_frame)
        else:
            color = 1
        if stats[STAT_FLASHES] & 1:
            vid.draw_pic_scaled(layout.x, layout.y, "field_3", layout.scale)
        self.draw_field(layout.x, layout.y, color, 3, value, layout.scale)

    def _layout_ammo(self, layout: _Layout) -> None:
        """anum: the ammo, flashing when low; hidden when negative."""
        cl = self.client.level
        stats = cl.frame.player_state.stats
        value = stats[STAT_AMMO]
        if value > 5:
            color = 0
        elif value >= 0:
            color = _flashing(cl.frame.server_frame)
        else:
            return
        if stats[STAT_FLASHES] & 4:
            vid.draw_pic_scaled(layout.x, layout.y, "field_3", layout.scale)
        self.draw_field(layout.x, layout.y, color, 3, value, layout.scale)

    def _layout_armor(self, layout: _Layout) -> None:
        """rnum: the armor, if any."""
        stats = self.client.level.frame.player_state.stats
        value = stats[STAT_ARMOR]
        if value < 1:
            return
        if stats[STAT_FLASHES] & 2:
            vid.draw_pic_scaled(layout.x, layout.y, "field_3", layout.scale)
        self.draw_field(layout.x, layout.y, 0, 3, value, layout.scale)

    def _layout_stat_string(self, layout: _Layout) -> None:
        """stat_string <stat>: the configstring whose index is in the stat."""
        index = self._stat(layout, "stat_string")
        if index is None:
            return
        if index < 0 or index >= MAX_CONFIGSTRINGS:
            printing.dprintf("%s: bad stats index %d (0x%x) in stat_string\n",
                                     "SCR_ExecuteLayoutString", index, index)
            return
        console.draw_string(layout.x, layout.y, self.client.level.configstrings[index],
                                    layout.scale)

    def _layout_if(self, layout: _Layout) -> None:
        """if <stat> ... endif: what's between, only when the stat isn't 0."""
        value = self._stat(layout, "if") or 0
        if not value:
            token = ""
            while layout.cursor is not None and token != "endif":
                token = layout.next()

    def execute_layout(self, text: str) -> None:
        """Runs a layout string: the status bar, or a layout the server sent."""
        if (self.client.persistent.state != ConnectionState.ACTIVE
            or not self.client.level.refresh_prepped):
            return
        if not text:
            return
        layout = _Layout(text, self.hud_scale())
        while layout.cursor is not None:
            token = layout.next()
            command = self.layout_commands.get(token)
            if command is not None:
                command(layout)
            elif token and token != "endif":
                printing.dprintf("%s: Unknown token: %s\n", "SCR_ExecuteLayoutString", token)

    def _draw_speed(self) -> None:
        """cl_showspeed: the player's speed, top right (1), or under the crosshair (2)."""
        showspeed = self.client.cvars.showspeed.value
        if showspeed < 1:
            return
        scale = self.console_scale()
        speed, speedxy = self.engine.movement.player_speed()
        if showspeed == 1:
            text = f"{speed:6.2f} ({speedxy:6.2f}) QU/s"
            x = vid.display.width - int(scale * (len(text) * CHAR_SIZE + 2))
            y = 0
            showfps = self.client.cvars.showfps.value
            if showfps == 1 or showfps == 2:
                # under the frame rate
                y = int(scale * 10)
            elif showfps > 2:
                y = int(scale * 20)
            console.draw_string(x, y, text, scale)
            self.add_dirty_point(x, y)
            self.add_dirty_point(vid.display.width, y)
            return
        if scale != 1:
            scale -= 1  # smaller, at low resolutions
        text = f"{speedxy:6.2f}"
        length = int(scale * (len(text) * CHAR_SIZE + 2))
        vrect = self.vrect
        y = int(vrect.y + (vrect.height / 2) + (scale * 10))
        x = int(vrect.x + (vrect.width / 2) - (length / 2))
        console.draw_string(x, y, text, scale)
        self.add_dirty_point(x, y)
        self.add_dirty_point(x + length, y)

    def _draw_right(self, text: str, y: float, scale: float) -> None:
        x = vid.display.width - scale * (len(text) * CHAR_SIZE + 2)
        console.draw_string(x, y, text, scale)
        self.add_dirty_point(x, y)

    def _frame_counter(self) -> None:
        """cl_showfps: the frame rate (1), with the lowest and highest (2), and times (3)."""
        showfps = self.client.cvars.showfps.value
        if showfps < 1:
            return
        now = system.microseconds()
        times = self.frame_times
        times[self.frame_index] = int(now - self.frame_time)
        self.frame_time = now
        self.frame_index = (self.frame_index + 1) % 60
        scale = self.console_scale()
        counted = [t for t in times if t != 0]
        average = sum(counted) // len(counted)
        if showfps == 1:
            self._draw_right(f"{1e6 / average:3.2f}fps"[:9], 0, scale)
            self.add_dirty_point(vid.display.width, 0)
            return
        # the C's names: "lowest" is the longest frame time
        lowest, highest = times[0], times[1]
        for t in times[1:]:
            if t > 0 and lowest < t:
                lowest = t
            if t > 0 and highest > t:
                highest = t
        self._draw_right(f"Min: {1e6 / lowest:7.2f}fps, Max: {1e6 / highest:7.2f}fps, "
                         f"Avg: {1e6 / average:7.2f}fps"[:63], 0, scale)
        self.add_dirty_point(vid.display.width, 0)
        if showfps > 2:
            mean = sum(counted) / len(counted)
            self._draw_right(f"Max: {0.001 * lowest:5.2f}ms, Min: {0.001 * highest:5.2f}ms, "
                             f"Avg: {0.001 * mean:5.2f}ms"[:63], scale * 10, scale)
            self.add_dirty_point(vid.display.width, scale + 10)  # the C's slip: scale + 10

    def set_hud_alpha(self, alpha: float) -> None:
        """The HUD's opacity this frame (Q2RTX's SCR_SetHudAlpha)."""
        self.hud_alpha = alpha

    def draw_crosshair(self) -> None:
        # the HUD's first piece: from here on, its opacity (Q2RTX's
        # SCR_Draw2D)
        vid.set_alpha_scale(self.hud_alpha)
        cvars = self.client.view.cvars
        if not cvars.crosshair.value:
            return
        if cvars.crosshair.modified:
            cvars.crosshair.modified = False
            self.touch_pics()
        if not self.crosshair_pic:
            return
        if cvars.crosshair_scale.value < 0:
            scale = default_scale()
        else:
            scale = clamp_scale(cvars.crosshair_scale.value)
        color = np.array([cvars.crosshair_color_r.value, cvars.crosshair_color_g.value,
                          cvars.crosshair_color_b.value], dtype=np.float32)
        vrect = self.vrect
        vid.draw_pic_scaled_col(vrect.x + (vrect.width - self.crosshair_width * scale) / 2,
                                vrect.y + (vrect.height - self.crosshair_height * scale) / 2,
                                self.crosshair_pic, scale, color)

    def _reset_palette(self) -> None:
        """Back to the game's palette, if a cinematic's is on."""
        cl = self.client.level
        if cl.cinematic_palette_active:
            vid.set_palette(None)
            cl.cinematic_palette_active = False

    def _draw_view(self, separation: float) -> None:
        """The 3D view and everything over it."""
        cl = self.client.level
        cvars = self.cvars
        self._reset_palette()
        self._calc_vrect()
        self._tile_clear()
        self.hud_alpha = 1.0
        self.client.view.render_view(separation)
        vid.set_alpha_scale(self.hud_alpha)
        self.execute_layout(cl.configstrings[CS_STATUSBAR])
        self._draw_speed()
        layouts = cl.frame.player_state.stats[STAT_LAYOUTS]
        if layouts & 1:
            self.execute_layout(cl.layout)
        if layouts & 2:
            self.client.inventory.draw_inventory()
        self._draw_net()
        self._check_draw_center_string()
        if cvars.timegraph.value:
            self.debug_graph(self.client.persistent.render_frame_time * 300, 0)
        if cvars.debuggraph.value or cvars.timegraph.value or cvars.netgraph.value:
            self._draw_debug_graph()
        self._draw_pause()
        vid.set_alpha_scale(1.0)
        self._draw_console()
        self.client.menus.stack.draw()
        if self.draw_loading:
            self._draw_loading_plaque()

    def update_screen(self) -> None:
        """Draws the frame; also called to show text at once (while loading)."""
        cls = self.client.persistent
        cl = self.client.level
        # nothing while the loading plaque is up or the video mode changes
        if cls.disable_screen:
            if system.milliseconds() - cls.disable_screen > 120000:
                cls.disable_screen = 0
                printing.printf("Loading plaque timed out.\n")
            return
        if not self.initialized or not self.client.console.initialized:
            return
        if self.client.cvars.gl1_stereo.value:
            separations = [-self.client.cvars.gl1_stereo_separation.value / 2,
                           +self.client.cvars.gl1_stereo_separation.value / 2]
        else:
            separations = [0.0]

        for i, separation in enumerate(separations):
            vid.begin_frame(separation)
            if self.draw_loading == 2:
                # the loading plaque over black
                vid.end_world_renderpass()
                if i == 0:
                    vid.set_palette(None)
                if i == len(separations) - 1:
                    self.draw_loading = 0
                self._draw_loading_plaque()
            elif cl.cinematic_time > 0:
                if cls.key_dest == KeyDest.MENU:
                    self._reset_palette()
                    vid.end_world_renderpass()
                    self.client.menus.stack.draw()
                elif cls.key_dest == KeyDest.CONSOLE:
                    self._reset_palette()
                    vid.end_world_renderpass()
                    self._draw_console()
                else:
                    vid.end_world_renderpass()
                    self.client.cinematic.draw()
            else:
                self._draw_view(separation)
        self._frame_counter()
        vid.end_frame()

    def _resize_view(self, step: int) -> None:
        """sizeup, sizedown: the view 10% bigger or smaller. Under vkpt,
        where viewsize is the render scale, Q2RTX's steps: 5 below 100
        (up) or to 100 (down), 10 beyond."""
        viewsize = self.cvars.viewsize.value
        if vid.path_traced() and (viewsize < 100 if step > 0 else viewsize <= 100):
            step //= 2
        self.engine.cvars.set_value("viewsize", viewsize + step)

    def init(self) -> None:
        def get(name: str, default: str, flags: int = 0) -> Any:
            return self.engine.cvars.get(name, default, flags)

        self.cvars = ScreenCvars(
            viewsize=get("viewsize", "100", CVAR_ARCHIVE),
            conspeed=get("scr_conspeed", "3"),
            centertime=get("scr_centertime", "2.5"),
            showturtle=get("scr_showturtle", "0"),
            showpause=get("scr_showpause", "1"),
            netgraph=get("netgraph", "0"),
            timegraph=get("timegraph", "0"),
            debuggraph=get("debuggraph", "0"),
            graphheight=get("graphheight", "32"),
            graphscale=get("graphscale", "1"),
            graphshift=get("graphshift", "0"),
            drawall=get("scr_drawall", "0"),
            hudscale=get("r_hudscale", "-1", CVAR_ARCHIVE),
            consolescale=get("r_consolescale", "-1", CVAR_ARCHIVE),
            menuscale=get("r_menuscale", "-1", CVAR_ARCHIVE),
        )
        commands = {
            "timerefresh": self._timerefresh,
            "loading": self.begin_loading_plaque,
            "sizeup": lambda: self._resize_view(10),
            "sizedown": lambda: self._resize_view(-10),
            "sky": self._sky,
        }
        for name, command in commands.items():
            self.engine.commands.add_command(name, command)
        self.initialized = True

    def _sky(self) -> None:
        """sky <name> [rotate [axis x y z]]: changes the sky."""
        argc = self.engine.commands.argc()
        if argc < 2:
            printing.printf("Usage: sky <basename> <rotate> <axis x y z>\n")
            return
        rotate = float(parse_float(self.engine.commands.arg(2))) if argc > 2 else 0
        axis = np.array([0, 0, 1], dtype=np.float32)
        if argc == 6:
            for i in range(3):
                axis[i] = float(parse_float(self.engine.commands.arg(3 + i)))
        vid.set_sky(self.engine.commands.arg(1), rotate, axis)


# --- scales


def clamp_scale(scale: float) -> float:
    """A 2D scale, kept between 1 and what still fits 320x240 on the screen."""
    scale = min(scale, vid.display.width / 320.0, vid.display.height / 240.0)
    return max(scale, 1)


def default_scale() -> int:
    """The scale for a scale cvar of -1: whole numbers, 1 per 640x240."""
    return max(min(int(vid.display.width / 640), int(vid.display.height / 240)), 1)


# --- graphs


# --- the center print


def _line_width(text: str, start: int) -> int:
    """The length of the line at ``start``, up to CENTER_LINE characters."""
    end = text.find("\n", start)
    end = len(text) if end == -1 else end
    return min(end - start, CENTER_LINE)


def _next_line(text: str, start: int) -> int | None:
    """Where the line after the one at ``start`` begins, or None."""
    end = text.find("\n", start)
    return None if end == -1 else end + 1


# --- the view's size, the console and the plaques


def calc_vrect(width: int, height: int, viewsize: float) -> tuple[int, int, int, int]:
    """The 3D view's rectangle for a viewsize percentage: x, y, width, height.

    In whole pixels, as the C's ints.
    """
    size = int(viewsize)
    view_width = width * size // 100
    view_height = height * size // 100
    return (width - view_width) // 2, (height - view_height) // 2, view_width, view_height


# --- the software renderer's tile clearing


# --- the status bar and layouts


def draw_hud_string(text: str, x: float, y: float, centerwidth: int, xor: int,
                    scale: float) -> None:
    """Text with embedded newlines, each line centred in ``centerwidth`` if given."""
    margin = x
    for line in text.split("\n"):
        x = int(margin + (centerwidth - len(line) * 8) * scale / 2) if centerwidth else margin
        for ch in line:
            vid.draw_char_scaled(x, y, ord(ch) ^ xor, scale)
            x += 8 * scale
        y += CHAR_SIZE * scale


def _layout_position(axis: str,
                     base: Callable[[_Layout], float]) -> Callable[[_Layout], None]:
    """xl, xr, xv, yt, yb, yv: a position from a screen edge or the 320x240 middle."""
    def handler(layout: _Layout) -> None:
        setattr(layout, axis, int(base(layout) + layout.scale * layout.number()))
    return handler


def _flashing(serverframe: int) -> int:
    """Green or red, alternating every 4 frames."""
    return (serverframe >> 2) & 1


def _layout_string(draw: Callable[..., None]) -> Callable[[_Layout], None]:
    def handler(layout: _Layout) -> None:
        draw(layout.x, layout.y, layout.next(), layout.scale)
    return handler


def _layout_centered(xor: int) -> Callable[[_Layout], None]:
    """cstring, cstring2: text centred in 320 (cstring2 in the other color)."""
    def handler(layout: _Layout) -> None:
        draw_hud_string(layout.next(), layout.x, layout.y, 320, xor, layout.scale)
    return handler


LAYOUT_COMMANDS: dict[str, Callable[[_Layout], None]] = {
    "xl": _layout_position("x", lambda layout: 0),
    "xr": _layout_position("x", lambda layout: vid.display.width),
    "xv": _layout_position("x", lambda layout: vid.display.width / 2 - layout.scale * 160),
    "yt": _layout_position("y", lambda layout: 0),
    "yb": _layout_position("y", lambda layout: vid.display.height),
    "yv": _layout_position("y", lambda layout: vid.display.height / 2 - layout.scale * 120),
    "cstring": _layout_centered(0),
    "string": _layout_string(lambda x, y, text, scale:
                             console.draw_string(x, y, text, scale)),
    "cstring2": _layout_centered(0x80),
    "string2": _layout_string(lambda x, y, text, scale:
                              console.draw_alt_string(x, y, text, scale)),
}


