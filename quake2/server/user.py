"""What clients send the server (Yamagi's sv_user.c).

``execute_client_message`` reads a client's packet: user info, its moves
(checksummed, and replayed for dropped packets) and string commands. The
string commands the server knows are the ``USER_COMMANDS``: the sign-on
sequence (``new``, ``configstrings``, ``baselines``, ``begin``),
downloads, ``nextserver``, ``disconnect`` and ``info``; the game gets the
others.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from __future__ import annotations

from collections.abc import Callable

from quake2.engine import (
    crc,
    entity_delta,
    filesystem,
    infostring,
    messages,
    netchan,
    printing,
    protocol,
    shared,
    usercmd_delta,
)
from quake2.engine import text as stringlib
from quake2.engine.engine import engine
from quake2.engine.messages import SizeBuffer
from quake2.server import init, main, state

CS = state.ClientState
SS = state.ServerState
SVC = protocol.SvcOp
CLC = protocol.ClcOp

MAX_STRINGCMDS = 8  # string commands a packet may run

CMD_MARGIN = 40  # message space kept for a command
SAFE_MARGIN = 24  # message space kept for more data added elsewhere

DOWNLOAD_CHUNK = 1024


def _stufftext(msg: SizeBuffer, text: str) -> None:
    msg.write_byte(SVC.STUFFTEXT)
    msg.write_string(text)


def _arg_int(i: int) -> int:
    return stringlib.parse_int(engine.commands.arg(i))


def _same_level() -> bool:
    """Whether the command's spawn count is this level's (not one changed while connecting)."""
    return engine.commands.argc() > 1 and _arg_int(1) == init.svs.spawncount


def _start_arg() -> int:
    return max(_arg_int(2), 0) if engine.commands.argc() > 2 else 0


def _begin_demo_server() -> None:
    name = f"demos/{init.sv.name}"
    _, init.sv.demofile = filesystem.open_file(name, False)
    if not init.sv.demofile:
        printing.error(shared.ERR_DROP, "Couldn't open %s\n", name)


def _new(cl: state.Client) -> None:
    """The server's first message to a client, on connecting and on each level."""
    printing.dprintf("New() from %s\n", cl.name)
    if cl.state != CS.CONNECTED:
        printing.printf("New not valid -- already spawned\n")
        return

    sv = init.sv
    if sv.state == SS.DEMO:
        _begin_demo_server()  # demo servers just send the file
        return

    # the serverdata, for every kind of server: the protocol and the game directory
    msg = cl.netchan.message
    msg.write_byte(SVC.SERVERDATA)
    msg.write_long(protocol.PROTOCOL_VERSION)
    msg.write_long(init.svs.spawncount)
    msg.write_byte(1 if sv.attractloop else 0)
    msg.write_string(engine.cvars.string("gamedir"))

    playernum = -1 if sv.state in (SS.CINEMATIC, SS.PIC) else cl.slot
    msg.write_short(playernum)
    msg.write_string(sv.configstrings[shared.CS_NAME])  # the full level name

    if sv.state == SS.GAME:
        state.client_number_edict(playernum).s.number = playernum + 1
        cl.lastcmd = shared.UserCmd()
        _stufftext(msg, f"cmd configstrings {init.svs.spawncount} 0\n")


def _enough_space(msg: SizeBuffer, size: int, optimized: int) -> bool:
    """Whether size more bytes fit in a sign-on message."""
    if not optimized and msg.cursize >= protocol.MAX_MSGLEN // 2:
        return False
    return msg.cursize + size <= protocol.MAX_MSGLEN - (CMD_MARGIN + SAFE_MARGIN)


def _print_overflowed_configstrings() -> None:
    overflow = init.sv.configstrings_overflow
    if not overflow:
        return
    printing.printf("Failed to load %i resources: configstrings overflowed\n",
                            len(overflow))
    for name in overflow:
        printing.printf("  %s\n", name)


def _index_skips(start: int, end: int) -> int:
    """The configstrings after start that its text runs into.

    A configstring that fills its MAX_QPATH buffer runs into the next ones,
    as the statusbar program does. Here the whole text is in the first
    index, and the ones its length covers are skipped.
    """
    length = len(init.sv.configstrings[start])
    i = start
    while i < end - 1 and length >= shared.MAX_QPATH * (i - start + 1):
        i += 1
    return i - start


def _next_configstring(i: int, opt: int) -> int:
    # the statusbar program goes as one string
    if opt & state.OPTIMIZE_HUDSEND and shared.CS_STATUSBAR <= i < shared.CS_STATUSBAR_END:
        return i + 1 + _index_skips(i, shared.CS_STATUSBAR_END)
    return i + 1


def _add_baselines(cl: state.Client, start: int, allow_zero: bool) -> None:
    """Sends the entity baselines from start that fit, and the next command."""
    sv = init.sv
    msg = cl.netchan.message
    optimized = main.optimizations() & state.OPTIMIZE_MSGUTIL
    start = max(start, 0)

    i = start
    while i < sv.numbaselines:
        base = sv.baselines[i]
        if base.modelindex or base.sound or base.effects:
            if not _enough_space(msg, entity_delta.delta_size(None, base, True, True), optimized):
                break
            msg.write_byte(SVC.SPAWNBASELINE)
            entity_delta.write_delta(None, base, msg, True, True)
        i += 1

    if not allow_zero and i == start and i < sv.numbaselines:
        printing.printf("%s: skipping index %i: too big to send\n", "SV_AddBaselines", i)
        i += 1

    if i >= sv.numbaselines:
        _stufftext(msg, f"precache {init.svs.spawncount}\n")
    else:
        _stufftext(msg, f"cmd baselines {init.svs.spawncount} {i}\n")


def _configstrings(cl: state.Client) -> None:
    """Sends the configstrings from the given index that fit, and the next command."""
    start = _start_arg()
    printing.dprintf("Configstrings(%i) from %s\n", start, cl.name)
    if cl.state != CS.CONNECTED:
        printing.printf("configstrings not valid -- already spawned\n")
        return
    if not _same_level():
        printing.printf("SV_Configstrings_f from different level\n")
        _new(cl)
        return

    msg = cl.netchan.message
    opt = main.optimizations()
    i = start
    while i < shared.MAX_CONFIGSTRINGS:
        cs = init.sv.configstrings[i]
        if cs != "":
            if not _enough_space(msg, messages.config_string_size(cs),
                                 opt & state.OPTIMIZE_MSGUTIL):
                break
            msg.write_byte(SVC.CONFIGSTRING)
            msg.write_config_string(i, cs)
        i = _next_configstring(i, opt)

    if i == start and i < shared.MAX_CONFIGSTRINGS:
        printing.printf("%s: skipping index %i: too big to send\n",
                                "SV_Configstrings_f", i)
        i = _next_configstring(i, opt)

    if i < shared.MAX_CONFIGSTRINGS:
        _stufftext(msg, f"cmd configstrings {init.svs.spawncount} {i}\n")
        return

    _print_overflowed_configstrings()
    if opt & state.OPTIMIZE_CSBASE:
        _add_baselines(cl, 0, True)  # the rest of the packet for baselines
    else:
        _stufftext(msg, f"cmd baselines {init.svs.spawncount} 0\n")


def _baselines(cl: state.Client) -> None:
    start = _start_arg()
    printing.dprintf("Baselines(%i) from %s\n", start, cl.name)
    if cl.state != CS.CONNECTED:
        printing.printf("baselines not valid -- already spawned\n")
        return
    if not _same_level():
        printing.printf("SV_Baselines_f from different level\n")
        _new(cl)
        return
    _add_baselines(cl, start, False)


def _begin(cl: state.Client) -> None:
    """The client has everything: it enters the game."""
    printing.dprintf("Begin() from %s\n", cl.name)
    if _arg_int(1) != init.svs.spawncount:
        printing.printf("SV_Begin_f from different level\n")
        _new(cl)
        return

    cl.state = CS.SPAWNED
    init.server.game.client_begin(init.server.player)
    engine.commands.insert_from_defer()


def _write_download_refusal(msg: SizeBuffer) -> None:
    msg.write_byte(SVC.DOWNLOAD)
    msg.write_short(-1)
    msg.write_byte(0)


def _next_download(cl: state.Client) -> None:
    """Sends the next chunk of the client's download."""
    if not cl.download:
        return

    n = min(cl.downloadsize - cl.downloadcount, DOWNLOAD_CHUNK)
    msg = cl.netchan.message
    msg.write_byte(SVC.DOWNLOAD)
    msg.write_short(n)

    cl.downloadcount += n
    msg.write_byte(cl.downloadcount * 100 // (cl.downloadsize or 1))  # percent
    msg.write(cl.download[cl.downloadcount - n:cl.downloadcount])

    if cl.downloadcount == cl.downloadsize:
        filesystem.free_file(cl.download)
        cl.download = None


def download_allowed(name: str) -> bool:
    """Whether the allow_download cvars let a client download a file (zoid's rules)."""
    cvars = init.server.cvars
    if ".." in name or "\\" in name or ":" in name or not cvars.allow_download.value:
        return False
    if name[:1] in (".", "/"):
        return False  # no leading dot, and it must be relative
    for prefix, allowed in (("players/", cvars.allow_download_players),
                            ("models/", cvars.allow_download_models),
                            ("sound/", cvars.allow_download_sounds),
                            ("maps/", cvars.allow_download_maps)):
        if name.startswith(prefix) and not allowed.value:
            return False
    return "/" in name  # it must be in a directory


def _begin_download(cl: state.Client) -> None:
    """Starts a download (from an offset, to resume one)."""
    name = engine.commands.arg(1)
    offset = max(_arg_int(2), 0) if engine.commands.argc() > 2 else 0

    if not download_allowed(name):
        _write_download_refusal(cl.netchan.message)
        return

    if cl.download:
        filesystem.free_file(cl.download)

    cl.downloadsize, cl.download = filesystem.load_file(name)
    cl.downloadcount = min(offset, cl.downloadsize)

    # maps from the game's own paks can't be downloaded
    if not cl.download or (name.startswith("maps/") and filesystem.fs.file_from_protected_pak):
        printing.dprintf("Couldn't download %s to %s\n", name, cl.name)
        if cl.download:
            filesystem.free_file(cl.download)
            cl.download = None
        _write_download_refusal(cl.netchan.message)
        return

    _next_download(cl)
    printing.dprintf("Downloading %s to %s\n", name, cl.name)


def _disconnect(cl: state.Client) -> None:
    main.drop_client(cl)


def _show_serverinfo(cl: state.Client) -> None:
    infostring.print_info(engine.cvars.server_info())


def next_server() -> None:
    """Goes on to the nextserver cvar's command (after a cinematic, demo or end picture)."""
    sv = init.sv
    if sv.state == SS.GAME or (sv.state == SS.PIC and not engine.cvars.value("coop")):
        return  # not while playing a normal game

    init.svs.spawncount += 1  # so another doesn't sneak in
    v = engine.cvars.string("nextserver")
    engine.commands.add_text(f"{v}\n" if v else "killserver\n")
    engine.cvars.set("nextserver", "")


def _nextserver(cl: state.Client) -> None:
    """A client finished or skipped a cinematic."""
    if _arg_int(1) != init.svs.spawncount:
        printing.dprintf("Nextserver() from wrong level, from %s\n", cl.name)
        return  # left over from the last server
    printing.dprintf("Nextserver() from %s\n", cl.name)
    next_server()


USER_COMMANDS: dict[str, Callable[[state.Client], None]] = {
    # sent by the client itself
    "new": _new,
    "configstrings": _configstrings,
    "baselines": _baselines,
    "begin": _begin,
    "nextserver": _nextserver,
    "disconnect": _disconnect,
    # typed at the client's console
    "info": _show_serverinfo,
    "download": _begin_download,
    "nextdl": _next_download,
}


def execute_user_command(cl: state.Client, text: str) -> None:
    """Runs a client's string command, or hands it to the game."""
    # no $cvar expansion: clients mustn't read the server's cvars
    engine.commands.tokenize(text, False)
    init.server.set_client(cl)

    handler = USER_COMMANDS.get(engine.commands.arg(0))
    if handler is not None:
        handler(cl)
    elif init.sv.state == SS.GAME:
        init.server.game.client_command(init.server.player)


def _client_think(cl: state.Client, cmd: shared.UserCmd) -> None:
    cl.command_msec -= cmd.msec
    if cl.command_msec < 0 and init.server.cvars.enforcetime.value:
        printing.dprintf("command_msec underflow from %s\n", cl.name)
        return
    init.server.game.client_think(state.client_edict(cl), cmd)


def _read_move(cl: state.Client, msg: SizeBuffer) -> bool:
    """Reads a move and runs it (and the ones lost with dropped packets).

    False when the rest of the packet is to be ignored (a bad checksum).
    """
    checksum_index = msg.readcount
    checksum = msg.read_byte()
    lastframe = msg.read_slong()  # signed: -1 is no frame yet

    if lastframe != cl.lastframe:
        cl.lastframe = lastframe
        if cl.lastframe > 0:
            cl.frame_latency[cl.lastframe & (state.LATENCY_COUNTS - 1)] = \
                init.svs.realtime - cl.frames[cl.lastframe & protocol.UPDATE_MASK].senttime

    oldest = shared.UserCmd()
    oldcmd = shared.UserCmd()
    newcmd = shared.UserCmd()
    usercmd_delta.read_delta(msg, shared.UserCmd(), oldest)
    usercmd_delta.read_delta(msg, oldest, oldcmd)
    usercmd_delta.read_delta(msg, oldcmd, newcmd)

    if cl.state != CS.SPAWNED:
        cl.lastframe = -1
        return True

    if msg.readcount > msg.cursize:
        # cut short by the end of the packet (the C checksums what lies
        # past it in its buffer, which fails)
        printing.dprintf("Failed command checksum for %s (truncated move)\n", cl.name)
        return False

    calculated = crc.sequence_crc_byte(msg.data, checksum_index + 1,
                                       msg.readcount - checksum_index - 1,
                                       cl.netchan.incoming_sequence)
    if calculated != checksum:
        printing.dprintf("Failed command checksum for %s (%d != %d)/%d\n",
                                 cl.name, calculated, checksum, cl.netchan.incoming_sequence)
        return False

    if not init.server.cvars.paused.value:
        dropped = cl.netchan.dropped
        if dropped < 20:
            # replay what the dropped packets carried
            for _ in range(dropped - 2):
                _client_think(cl, cl.lastcmd)
            if dropped > 1:
                _client_think(cl, oldest)
            if dropped > 0:
                _client_think(cl, oldcmd)
        _client_think(cl, newcmd)

    cl.lastcmd = newcmd
    return True


def execute_client_message(cl: state.Client) -> None:
    """Reads the client's packet in net_message."""
    init.server.set_client(cl)
    msg = netchan.net_message

    move_issued = False  # one move a packet
    string_commands = 0

    while True:
        if msg.readcount > msg.cursize:
            printing.printf("SV_ReadClientMessage: badread\n")
            main.drop_client(cl)
            return

        c = msg.read_byte()
        if c == -1:
            break

        if c == CLC.NOP:
            pass

        elif c == CLC.USERINFO:
            cl.userinfo = msg.read_string()[:shared.MAX_INFO_STRING - 1]
            main.userinfo_changed(cl)

        elif c == CLC.MOVE:
            if move_issued:
                return  # someone is trying to cheat
            move_issued = True
            if not _read_move(cl, msg):
                return

        elif c == CLC.STRINGCMD:
            text = msg.read_string()
            # against floods of string commands
            string_commands += 1
            if string_commands < MAX_STRINGCMDS:
                execute_user_command(cl, text)
            if cl.state == CS.ZOMBIE:
                return  # it disconnected

        else:
            printing.printf("SV_ReadClientMessage: unknown command char\n")
            main.drop_client(cl)
            return
