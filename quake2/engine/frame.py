"""The engine's start-up and main loop (Yamagi's common/frame.c): the version
banner and --help, the subsystems' initialization, and each frame's timing,
server frame and client frame.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TextIO

from quake2.engine import errors, frame_timing, printing, protocol
from quake2.platform import system
from quake2.shared import build, rand
from quake2.shared.game_api import CVAR_ARCHIVE, CVAR_LATCH, CVAR_NOSET, CVAR_SERVERINFO
from quake2.shared.limits import MAX_QPATH
from quake2.shared.text import caseless_equal

if TYPE_CHECKING:
    from quake2.engine.engine import Engine

HELP_ARGS = ("--help", "-h", "-help", "-?", "/?")

HELP_TEXT = """Most interesting commandline arguments:
-h or --help: Show this help
-cfgdir <path>
  set the name of your config directory
-datadir <path>
  set path to your Quake2 game data (the directory baseq2/ is in)
-portable
  Write (savegames, configs, ...) in the binary directory
+exec <config>
  execute the given config (mainly relevant for dedicated servers)
+set <cvarname> <value>
  Set the given cvar to the given value, e.g. +set vid_fullscreen 0

Some interesting cvars:
+set game <gamename>
  start the given addon/mod, e.g. +set game xatrix
+set vid_fullscreen <0 or 1>
  start game in windowed (0) or desktop fullscreen (1)
  or classic fullscreen (2) mode
+set r_mode <modenumber>
  start game in resolution belonging to <modenumber>,
  use -1 for custom resolutions:
+set r_customwidth <size in pixels>
+set r_customheight <size in pixels>
  if r_mode is set to -1, these cvars allow you to specify the
  width/height of your custom resolution
+set vid_renderer <renderer>
  Selects the render backend. Currently available:
    'gl1'  (the OpenGL 1.x renderer),
    'gl3'  (the OpenGL 3.2 renderer),
    'soft' (the software renderer)

See https://github.com/yquake2/yquake2/blob/master/doc/04_cvarlist.md
for some more cvars
"""


@dataclass(slots=True)
class FrameCvars:
    """The loop's cvars: None until init makes them."""

    developer: Any = None
    modder: Any = None
    timescale: Any = None
    fixedtime: Any = None
    cl_maxfps: Any = None
    dedicated: Any = None
    busywait: Any = None
    cl_async: Any = None
    timedemo: Any = None
    vid_maxfps: Any = None
    host_speeds: Any = None
    log_stats: Any = None
    showtrace: Any = None


@dataclass(slots=True)
class FrameState:
    curtime: int = 0  # milliseconds, for the network and the input
    is_portable: bool = False  # -portable: everything written next to the program
    user_given_game: str = ""  # the game the command line asked for
    quit_next_frame: bool = False  # for the signal handlers
    server_state: int = 0  # the server's state, as the server last set it
    log_stats_file: TextIO | None = None
    # host_speeds' times, in milliseconds
    time_before_game: int = 0
    time_after_game: int = 0
    time_before_ref: int = 0
    time_after_ref: int = 0


def build_string() -> None:
    """The version and the build's options, before the console exists."""
    version = f"{protocol.APPNAME} v{protocol.YQ2VERSION}"
    sys.stdout.write(f"\n{version}\n{'=' * len(version)}\n")
    sys.stdout.write("Client build options:\n + cURL HTTP downloads\n - OpenAL audio\n")
    sys.stdout.write(" - XDG directory support\n")
    sys.stdout.write(f"Platform: {build.YQ2OSTYPE}\nArchitecture: {build.YQ2ARCH}\n")


def check_for_help(argv: list[str]) -> bool:
    """--help (or -h, -?, ...): the help printed, True to exit."""
    if not any(caseless_equal(arg, h) for arg in argv[1:] for h in HELP_ARGS):
        return False
    sys.stdout.write(f"{protocol.APPNAME} v{protocol.YQ2VERSION}\n{HELP_TEXT}")
    return True


class MainLoop:
    """The engine's start-up and frames: the subsystems started early to
    late, then each frame's timing, server frame and client frame."""

    def __init__(self, engine: "Engine") -> None:
        self.engine = engine

    def add_early_commands(self, clear: bool) -> None:
        """Queues the command line's "+set name value" (before the client and
        server start), removing them from the arguments if clear."""
        line = self.engine.command_line
        i = 0
        while i < line.count:
            if line.get(i) != "+set":
                i += 1
                continue
            self.engine.commands.add_text(f"set {line.get(i + 1)} {line.get(i + 2)}\n")
            if clear:
                for j in range(i, i + 3):
                    line.clear(j)
            i += 3

    def add_late_commands(self) -> bool:
        """Queues the command line's other + commands (e.g. +map base1); each runs
        to the next + or " -". Returns whether there were any."""
        line = self.engine.command_line
        text = " ".join(line.get(i) for i in range(1, line.count))
        if not text:
            return False
        found = False
        i = 0
        while i < len(text) - 1:
            if text[i] == "+":
                i += 1
                j = i
                while (j < len(text) and text[j] != "+"
                       and not (text[j] == "-" and text[j - 1] == " ")):
                    j += 1
                self.engine.commands.add_text(text[i:j] + "\n")
                found = True
                i = j - 1
            i += 1
        return found

    def exec_configs(self, game_start_up: bool) -> None:
        for name in ("default.cfg", "yq2.cfg", "config.cfg", "autoexec.cfg"):
            self.engine.commands.add_text(f"exec {name}\n")
        if game_start_up:
            # the command line's +set only at the start
            self.add_early_commands(True)
        self.engine.commands.execute()

    def init(self) -> None:
        """The subsystems, early to late; then the command line's + commands, or
        the demo loop (or the dedicated server). A Com_Error here ends the
        program."""
        cvars = self.engine.frame_cvars
        state = self.engine.frame_state
        if check_for_help(sys.argv):
            sys.exit(1)
        build_string()
        rand.randk_seed()
        self.engine.memory.clear()

        # the early subsystems
        self.engine.command_line.load(sys.argv)
        printing.print_byte_order()
        self.engine.commands.text = ""
        self.engine.commands.register_builtins()
        self.engine.register_cvar_commands()
        self.engine.client.keys.init()

        # the early commands twice: a basedir or cddir before the configs, and
        # the other settings after them
        self.add_early_commands(False)
        self.engine.commands.execute()

        # the game the command line asked for
        game_cvar = self.engine.cvars.get("game", "", CVAR_LATCH | CVAR_SERVERINFO)
        state.user_given_game = (game_cvar.string or "")[:MAX_QPATH - 1]

        self.engine.filesystem.init()  # after the cvars
        self.exec_configs(True)
        self.engine.commands.add_command("z_stats", self.engine.memory.print_stats)

        get = self.engine.cvars.get
        cvars.cl_maxfps = get("cl_maxfps", "-1", CVAR_ARCHIVE)
        cvars.developer = get("developer", "0", 0)
        cvars.fixedtime = get("fixedtime", "0", 0)
        self.engine.output.color_terminal = get("colorterminal", "1", CVAR_ARCHIVE)
        self.engine.output.logfile_active = get("logfile", "1", CVAR_ARCHIVE)
        cvars.modder = get("modder", "0", 0)
        cvars.timescale = get("timescale", "1", 0)
        version = (f"{protocol.YQ2VERSION} {build.YQ2ARCH} {build.BUILD_DATE} "
                   f"{build.YQ2OSTYPE}")
        get("version", version, CVAR_SERVERINFO | CVAR_NOSET)
        cvars.busywait = get("busywait", "1", CVAR_ARCHIVE)
        cvars.cl_async = get("cl_async", "1", CVAR_ARCHIVE)
        cvars.timedemo = get("timedemo", "0", 0)
        cvars.dedicated = get("dedicated", "0", CVAR_NOSET)
        cvars.vid_maxfps = get("vid_maxfps", "300", CVAR_ARCHIVE)
        cvars.host_speeds = get("host_speeds", "0", 0)
        cvars.log_stats = get("log_stats", "0", 0)
        cvars.showtrace = get("showtrace", "0", 0)

        # the client's "quit" isn't there when dedicated
        if cvars.dedicated.value:
            self.engine.commands.add_command("quit", printing.quit_game)

        # the late subsystems
        self.engine.netchan.init()
        self.engine.server.init()
        self.engine.client.init()

        if not self.add_late_commands():
            # the demo loop, or the dedicated server
            self.engine.commands.add_text("dedicated_start\n" if cvars.dedicated.value else "d1\n")
            self.engine.commands.execute()
        else:
            # the user asked for something explicit: drop the loading plaque
            self.engine.client.screen.end_loading_plaque()

        printing.printf(f"==== {protocol.APPNAME} Initialized ====\n\n")
        printing.printf("*************************************\n\n")

    def main_loop(self) -> None:
        """The frames, for ever (system.main runs it after init)."""
        cvars = self.engine.frame_cvars
        state = self.engine.frame_state
        oldtime = system.microseconds()
        while True:
            if not cvars.timedemo.value:
                # throttle the game a little bit
                if cvars.busywait.value:
                    spintime = system.microseconds()
                    # Yamagi runs a CPU pause hint in this spin
                    while system.microseconds() - spintime < 5:
                        pass
                else:
                    system.sleep(5000)
            newtime = system.microseconds()
            state.curtime = int(newtime // 1000)
            self.run_frame(newtime - oldtime)
            oldtime = newtime

    def _update_log_stats(self) -> None:
        cvars = self.engine.frame_cvars
        state = self.engine.frame_state
        if not cvars.log_stats.modified:
            return
        cvars.log_stats.modified = False
        if state.log_stats_file:
            state.log_stats_file.close()
            state.log_stats_file = None
        if cvars.log_stats.value:
            try:
                state.log_stats_file = open("stats.log", "w")
            except OSError:
                state.log_stats_file = None
            if state.log_stats_file:
                state.log_stats_file.write("entities,dlights,parts,frame time\n")

    def run_frame(self, usec: int) -> None:
        """One pass of the loop: the server frame and the client frame, when
        their rates (frame_timing) say they're due. A drop error ends the frame
        (the C's longjmp to abortframe)."""
        # the signal handlers' quit
        cvars = self.engine.frame_cvars
        state = self.engine.frame_state
        if state.quit_next_frame:
            self.engine.commands.add_text("quit")
        try:
            self._update_log_stats()

            # timing debug crap, just for historical reasons
            if cvars.fixedtime.value:
                usec = int(cvars.fixedtime.value)
            elif cvars.timescale.value:
                usec = int(usec * cvars.timescale.value)

            if cvars.showtrace.value:
                world = self.engine.collision
                printing.printf("%4i traces  %4i points\n", world.trace_count,
                                world.point_contents_count)
                world.trace_count = 0
                world.brush_trace_count = 0
                world.point_contents_count = 0

            # 1 to 999 frames rendered a second (the client's frame time is a
            # millisecond at least), 250 packets
            if cvars.vid_maxfps.value > 999 or cvars.vid_maxfps.value < 1:
                self.engine.cvars.set_value("vid_maxfps", 999)
            if cvars.cl_maxfps.value > 250:
                self.engine.cvars.set_value("cl_maxfps", 250)

            client = self.engine.client
            vsync = client.is_vsync_active()
            is_async = cvars.cl_async.value != 0.0
            rfps, pfps = frame_timing.target_rates(vsync, client.refresh_rate() if vsync else 0,
                                                   cvars.vid_maxfps.value, cvars.cl_maxfps.value,
                                                   is_async)
            clock = self.engine.clock
            packetframe, renderframe = clock.advance(usec, rfps, pfps, bool(cvars.timedemo.value),
                                                     is_async)

            # the dedicated server's terminal console
            dedicated = bool(cvars.dedicated is not None and cvars.dedicated.value)
            while s := system.console_input(dedicated):
                self.engine.commands.add_text(f"{s}\n")
            self.engine.commands.execute()

            speeds = cvars.host_speeds.value
            time_before = system.milliseconds() if speeds else 0
            if packetframe:
                self.engine.server.run_frame(clock.server_delta)
                clock.server_ran()
            time_between = system.milliseconds() if speeds else 0
            if packetframe or renderframe:
                self.engine.client.run_frame(clock.packet_delta, clock.render_delta,
                                             clock.client_delta, packetframe, renderframe)
                clock.client_ran()
            if speeds:
                time_after = system.milliseconds()
                game = state.time_after_game - state.time_before_game
                ref = state.time_after_ref - state.time_before_ref
                printing.printf("all:%3i sv:%3i gm:%3i cl:%3i rf:%3i\n",
                                time_after - time_before, time_between - time_before - game,
                                game, time_after - time_between - ref, ref)

            clock.frame_done(packetframe, renderframe)
        except errors.DropError:
            return

    def shutdown(self) -> None:
        """Nothing yet: the C's filesystem, cvar, key and command shutdowns
        aren't needed in Python."""
