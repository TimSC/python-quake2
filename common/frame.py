"""The engine's start-up and main loop (Yamagi's common/frame.c): the version
banner and --help, the subsystems' initialization, and each frame's timing,
server frame and client frame.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import sys
from dataclasses import dataclass
from typing import Any, TextIO

from backends.unix import network, system
from client import cl_keyboard, cl_main, cl_screen
from client.vid import vid
from common import (
    argproc,
    clientserver,
    cmdparser,
    collision,
    cvar,
    errors,
    filesystem,
    frame_timing,
    netchan,
    zone,
)
from common.engine import engine
from common.header import common as common_h
from common.header import shared
from common.shared import rand
from common.shared import shared as shared_c
from server import sv_main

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
    log_stats_file: TextIO | None = None
    # host_speeds' times, in milliseconds
    time_before_game: int = 0
    time_after_game: int = 0
    time_before_ref: int = 0
    time_after_ref: int = 0


# The process's main loop, as the C's globals: one engine runs it.
cvars = FrameCvars()
state = FrameState()


def build_string() -> None:
    """The version and the build's options, before the console exists."""
    version = f"{common_h.APPNAME} v{common_h.YQ2VERSION}"
    sys.stdout.write(f"\n{version}\n{'=' * len(version)}\n")
    sys.stdout.write("Client build options:\n + cURL HTTP downloads\n - OpenAL audio\n")
    sys.stdout.write(" - XDG directory support\n")
    sys.stdout.write(f"Platform: {common_h.YQ2OSTYPE}\nArchitecture: {common_h.YQ2ARCH}\n")


def check_for_help(argv: list[str]) -> bool:
    """--help (or -h, -?, ...): the help printed, True to exit."""
    if not any(shared_c.Q_stricmp(arg, h) == 0 for arg in argv[1:] for h in HELP_ARGS):
        return False
    sys.stdout.write(f"{common_h.APPNAME} v{common_h.YQ2VERSION}\n{HELP_TEXT}")
    return True


def exec_configs(game_start_up: bool) -> None:
    for name in ("default.cfg", "yq2.cfg", "config.cfg", "autoexec.cfg"):
        cmdparser.Cbuf_AddText(f"exec {name}\n")
    if game_start_up:
        # the command line's +set only at the start
        cmdparser.Cbuf_AddEarlyCommands(True)
    cmdparser.Cbuf_Execute()


def init() -> None:
    """The subsystems, early to late; then the command line's + commands, or
    the demo loop (or the dedicated server). A Com_Error here ends the
    program."""
    if check_for_help(sys.argv):
        sys.exit(1)
    build_string()
    rand.randk_seed()
    zone.memory.clear()

    # the early subsystems
    argproc.command_line.load(sys.argv)
    shared_c.Swap_Init()
    cmdparser.Cbuf_Init()
    cmdparser.Cmd_Init()
    cvar.Cvar_Init()
    cl_keyboard.init()

    # the early commands twice: a basedir or cddir before the configs, and
    # the other settings after them
    cmdparser.Cbuf_AddEarlyCommands(False)
    cmdparser.Cbuf_Execute()

    # the game the command line asked for
    game_cvar = cvar.Cvar_Get("game", "", shared.CVAR_LATCH | shared.CVAR_SERVERINFO)
    state.user_given_game = (game_cvar.string or "")[:shared.MAX_QPATH - 1]

    filesystem.FS_InitFilesystem()  # after the cvars
    exec_configs(True)
    cmdparser.Cmd_AddCommand("z_stats", zone.memory.print_stats)

    get = cvar.Cvar_Get
    cvars.cl_maxfps = get("cl_maxfps", "-1", shared.CVAR_ARCHIVE)
    cvars.developer = get("developer", "0", 0)
    cvars.fixedtime = get("fixedtime", "0", 0)
    clientserver.output.color_terminal = get("colorterminal", "1", shared.CVAR_ARCHIVE)
    clientserver.output.logfile_active = get("logfile", "1", shared.CVAR_ARCHIVE)
    cvars.modder = get("modder", "0", 0)
    cvars.timescale = get("timescale", "1", 0)
    version = (f"{common_h.YQ2VERSION} {common_h.YQ2ARCH} {common_h.BUILD_DATE} "
               f"{common_h.YQ2OSTYPE}")
    get("version", version, shared.CVAR_SERVERINFO | shared.CVAR_NOSET)
    cvars.busywait = get("busywait", "1", shared.CVAR_ARCHIVE)
    cvars.cl_async = get("cl_async", "1", shared.CVAR_ARCHIVE)
    cvars.timedemo = get("timedemo", "0", 0)
    cvars.dedicated = get("dedicated", "0", shared.CVAR_NOSET)
    cvars.vid_maxfps = get("vid_maxfps", "300", shared.CVAR_ARCHIVE)
    cvars.host_speeds = get("host_speeds", "0", 0)
    cvars.log_stats = get("log_stats", "0", 0)
    cvars.showtrace = get("showtrace", "0", 0)

    # the client's "quit" isn't there when dedicated
    if cvars.dedicated.value:
        cmdparser.Cmd_AddCommand("quit", clientserver.quit_game)

    # the late subsystems
    system.Sys_Init()
    network.NET_Init()
    netchan.init()
    sv_main.SV_Init()
    cl_main.init()

    if not cmdparser.Cbuf_AddLateCommands():
        # the demo loop, or the dedicated server
        cmdparser.Cbuf_AddText("dedicated_start\n" if cvars.dedicated.value else "d1\n")
        cmdparser.Cbuf_Execute()
    else:
        # the user asked for something explicit: drop the loading plaque
        cl_screen.end_loading_plaque()

    clientserver.printf(f"==== {common_h.APPNAME} Initialized ====\n\n")
    clientserver.printf("*************************************\n\n")


def main_loop() -> None:
    """The frames, for ever (system.main runs it after init)."""
    oldtime = system.Sys_Microseconds()
    while True:
        if not cvars.timedemo.value:
            # throttle the game a little bit
            if cvars.busywait.value:
                spintime = system.Sys_Microseconds()
                while True:
                    # a hint to the CPU that this is a tight spin loop
                    system.Sys_CpuPause()
                    if system.Sys_Microseconds() - spintime >= 5:
                        break
            else:
                system.Sys_Nanosleep(5000)
        newtime = system.Sys_Microseconds()
        state.curtime = int(newtime // 1000)
        run_frame(newtime - oldtime)
        oldtime = newtime


def _update_log_stats() -> None:
    if not cvars.log_stats.modified:
        return
    cvars.log_stats.modified = False
    if state.log_stats_file:
        state.log_stats_file.close()
        state.log_stats_file = None
    if cvars.log_stats.value:
        try:
            state.log_stats_file = open("stats.log", "w")  # noqa: SIM115 (open while logging)
        except OSError:
            state.log_stats_file = None
        if state.log_stats_file:
            state.log_stats_file.write("entities,dlights,parts,frame time\n")


def run_frame(usec: int) -> None:
    """One pass of the loop: the server frame and the client frame, when
    their rates (frame_timing) say they're due. A drop error ends the frame
    (the C's longjmp to abortframe)."""
    # the signal handlers' quit
    if state.quit_next_frame:
        cmdparser.Cbuf_AddText("quit")
    try:
        _update_log_stats()

        # timing debug crap, just for historical reasons
        if cvars.fixedtime.value:
            usec = int(cvars.fixedtime.value)
        elif cvars.timescale.value:
            usec = int(usec * cvars.timescale.value)

        if cvars.showtrace.value:
            world = collision.world
            clientserver.printf("%4i traces  %4i points\n", world.trace_count,
                                world.point_contents_count)
            world.trace_count = 0
            world.brush_trace_count = 0
            world.point_contents_count = 0

        # 1 to 999 frames rendered a second (the client's frame time is a
        # millisecond at least), 250 packets
        if cvars.vid_maxfps.value > 999 or cvars.vid_maxfps.value < 1:
            cvar.Cvar_SetValue("vid_maxfps", 999)
        if cvars.cl_maxfps.value > 250:
            cvar.Cvar_SetValue("cl_maxfps", 250)

        vsync = vid.R_IsVSyncActive()
        is_async = cvars.cl_async.value != 0.0
        rfps, pfps = frame_timing.target_rates(vsync, vid.GLimp_GetRefreshRate() if vsync else 0,
                                               cvars.vid_maxfps.value, cvars.cl_maxfps.value,
                                               is_async)
        clock = engine.clock
        packetframe, renderframe = clock.advance(usec, rfps, pfps, bool(cvars.timedemo.value),
                                                 is_async)

        # the dedicated server's terminal console
        while s := system.Sys_ConsoleInput():
            cmdparser.Cbuf_AddText(f"{s}\n")
        cmdparser.Cbuf_Execute()

        speeds = cvars.host_speeds.value
        time_before = system.Sys_Milliseconds() if speeds else 0
        if packetframe:
            sv_main.SV_Frame(clock.server_delta)
            clock.server_ran()
        time_between = system.Sys_Milliseconds() if speeds else 0
        if packetframe or renderframe:
            cl_main.run_frame(clock.packet_delta, clock.render_delta, clock.client_delta,
                              packetframe, renderframe)
            clock.client_ran()
        if speeds:
            time_after = system.Sys_Milliseconds()
            game = state.time_after_game - state.time_before_game
            ref = state.time_after_ref - state.time_before_ref
            clientserver.printf("all:%3i sv:%3i gm:%3i cl:%3i rf:%3i\n",
                                time_after - time_before, time_between - time_before - game, game,
                                time_after - time_between - ref, ref)

        clock.frame_done(packetframe, renderframe)
    except errors.DropError:
        return


def shutdown() -> None:
    """Nothing yet: the C's filesystem, cvar, key and command shutdowns
    aren't needed in Python."""
