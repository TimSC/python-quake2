"""The server operator's console commands (Yamagi's sv_cmd.c).

``SV_InitOperatorCommands`` adds them: maps (``map``, ``gamemap``,
``demomap``, ``listmaps``), clients (``kick``, ``status``, ``dumpuser``,
the dedicated console's ``say``), the server info, masters and heartbeats,
the server demo (``serverrecord``, ``serverstop``), saves, ``killserver``,
``gamemode``, and ``sv`` for the game's own commands.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from __future__ import annotations

import socket

from q2data import demo as q2demo
from quake2.engine import filesystem, infostring, netchan, printing, protocol, shared
from quake2.engine import text as stringlib
from quake2.engine.engine import engine
from quake2.engine.messages import SizeBuffer
from quake2.platform import network
from quake2.server import init, main, save, send, state

CS = state.ClientState
SVC = protocol.SvcOp

SAY_SIZE = 1024  # the C's char text[1024]
DEMO_MULTICAST_SIZE = 65536  # the C's is MAX_MSGLEN, which a busy frame overflows
SIGNON_SIZE = 32768


def _no_server() -> bool:
    if not init.svs.initialized:
        printing.printf("No server running.\n")
        return True
    return False


def _set_master() -> None:
    """``setmaster <address>...``: the master servers to send heartbeats to."""
    if not engine.frame_cvars.dedicated.value:
        printing.printf("Only dedicated servers use masters.\n")
        return

    engine.cvars.set("public", "1")  # listed in the masters

    masters = init.server.masters
    for i in range(1, state.MAX_MASTERS):
        masters[i] = protocol.NetAddress()

    slot = 1  # slot 0 is always the id master
    for i in range(1, engine.commands.argc()):
        if slot == state.MAX_MASTERS:
            break
        # into the slot it goes to (the C parses into slot i, which leaves
        # a gap after a bad address)
        adr = network.string_to_address(engine.commands.arg(i))
        if adr is None:
            printing.printf("Bad address: %s\n", engine.commands.arg(i))
            continue
        masters[slot] = adr
        if masters[slot].port == 0:
            masters[slot].port = socket.htons(protocol.PORT_MASTER)

        printing.printf("Master server at %s\n", network.address_to_string(masters[slot]))
        printing.printf("Sending a ping.\n")
        netchan.out_of_band_print(protocol.NetSource.SERVER, masters[slot], "ping")
        slot += 1

    init.svs.last_heartbeat = -9999999


def find_client(who: str, clients: list) -> state.Client | str:
    """The client a command names, by slot number or name; else why not.

    A name starting with a digit is a slot number, read as the C's strtol
    (so "1abc" is slot 1).
    """
    if who[:1].isdigit():
        slot = stringlib.parse_int(who)
        if slot >= len(clients):
            return f"Bad client slot: {slot}\n"
        if clients[slot].state == CS.FREE:
            return f"Client {slot} is not active\n"
        return clients[slot]

    for cl in clients:
        if cl.state != CS.FREE and cl.name == who:
            return cl
    return f"Userid {who} is not on the server\n"


def _set_player() -> bool:
    """Makes the client that argument 1 names the current one."""
    if engine.commands.argc() < 2:
        return False
    who = engine.commands.arg(1)
    clients = init.svs.clients[:init.server.maxclients]
    found = find_client(who, clients)

    if who[:1].isdigit():
        # the C makes a slot current even when it isn't active
        slot = stringlib.parse_int(who)
        if slot < len(clients):
            init.server.set_client(clients[slot])
    if isinstance(found, str):
        printing.printf("%s", found)
        return False
    init.server.set_client(found)
    return True


def _demo_map() -> None:
    """``demomap <demo.dm2>``: plays a demo (or a cinematic) on the server."""
    if engine.commands.argc() != 2:
        printing.printf("USAGE: demomap <demoname.dm2>\n")
        return
    init.start_map(True, engine.commands.arg(1), False, False)


def _save_level_for_return() -> None:
    """Saves the level being left, with no clients in it.

    So the clients spawn at spawn points when the level is entered again,
    instead of in the bodies they left.
    """
    maxclients = init.server.maxclients
    was_in_use = []
    for i in range(maxclients):
        clent = state.client_number_edict(i)
        was_in_use.append(bool(clent.inuse))
        clent.inuse = False

    save.write_level_file()

    for i in range(maxclients):
        state.client_number_edict(i).inuse = was_in_use[i]  # for the clients to move over


def _map_name_as_file(name: str) -> str:
    """The map name in the case of its file (e.g. "BASE1" for maps/base1.bsp).

    A save made under the wrong case would not be found when coming back
    to the map. (Forms like base2$base1 aren't handled.)
    """
    star = name[:1] == "*"
    size, f = filesystem.open_file(f"maps/{name[1:] if star else name}.bsp", False)
    if size < 0:
        return name
    path = engine.filesystem.filename_for_handle(f)[:shared.MAX_QPATH - 1]
    filesystem.close_file(f)

    fixed = path[4:]  # without "maps", keeping the '/'
    fixed = "*" + fixed[1:] if star else fixed[1:]
    return fixed[:-4]  # without ".bsp"


def _game_map() -> None:
    """``gamemap <map>``: saves the level being left and goes to a new one.

    A map starting with '*' begins a new unit, which clears the current
    save's levels; ``*inter.cin+jail`` clears them, plays inter.cin and
    goes to jail.bsp.
    """
    if engine.commands.argc() != 2:
        printing.printf("USAGE: gamemap <map>\n")
        return
    name = engine.commands.arg(1)
    if len(name) >= shared.MAX_QPATH:
        printing.printf("gamemap is too long\n")
        return

    printing.dprintf("%s(%s)\n", "SV_GameMap_f", name)
    filesystem.create_path(f"{filesystem.gamedir()}/save/current/")

    if name[:1] == "*":
        save.wipe_savegame("current")
    elif init.sv.state == state.ServerState.GAME:
        _save_level_for_return()

    name = _map_name_as_file(name)
    init.start_map(False, name, False, False)
    init.svs.mapcmd = name[:shared.MAX_TOKEN_CHARS - 1]  # the server state for saves

    if not engine.frame_cvars.dedicated.value:
        # the autosave
        save.write_server_file(True)
        save.copy_savegame("current", "save0")


def _map() -> None:
    """``map <map>``: goes to a map, with no save of the level being left."""
    if engine.commands.argc() != 2:
        printing.printf("USAGE: map <mapname>\n")
        return

    # a level (not a picture, demo or cinematic) has to exist
    name = engine.commands.arg(1)
    if "." not in name and "$" not in name and name[:1] != "*":
        expanded = f"maps/{name}.bsp"
        if filesystem.load_file(expanded)[0] < 0:
            printing.printf("Can't find %s\n", expanded)
            return

    init.sv.state = state.ServerState.DEAD  # don't save the level being left
    save.wipe_savegame("current")
    _game_map()


def _list_maps() -> None:
    printing.printf("\n")
    found = filesystem.list_files("maps/*.bsp", 0, 0)
    for path in found:
        printing.printf("%s\n", path.rsplit("/", 1)[-1].split(".")[0])


def _kick() -> None:
    """``kick <slot or name>``."""
    if _no_server():
        return
    if engine.commands.argc() != 2:
        printing.printf("Usage: kick <userid>\n")
        return
    if not _set_player():
        return

    cl = init.server.client
    if cl.state == CS.SPAWNED and cl.name:
        send.broadcast_printf(shared.PRINT_HIGH, "%s was kicked\n", cl.name)
    # to the client itself too: once dropped it doesn't get the broadcast
    send.client_printf(cl, shared.PRINT_HIGH, "You were kicked from the game\n")
    main.drop_client(cl)
    cl.lastmessage = init.svs.realtime  # in case there is a funny zombie


STATUS_HEADER = (
    "num score ping name            lastmsg address               qport \n"
    "--- ----- ---- --------------- ------- --------------------- ------\n")


def status_line(slot: int, frags: int, cl: state.Client, idle: int, address: str) -> str:
    """A client's line of ``status``."""
    if cl.state == CS.CONNECTED:
        ping = "CNCT"
    elif cl.state == CS.ZOMBIE:
        ping = "ZMBI"
    else:
        ping = f"{min(cl.ping, 9999):4}"
    return (f"{slot:2} {frags:5} {ping} {cl.name:<16}{idle:7} {address:<22}"
            f"{cl.netchan.qport:5}\n")


def _status() -> None:
    if not init.svs.clients:
        printing.printf("No server running.\n")
        return

    printing.printf("map              : %s\n", init.sv.name)
    printing.printf(STATUS_HEADER)
    for i, cl in enumerate(init.svs.clients[:init.server.maxclients]):
        if cl.state == CS.FREE:
            continue
        frags = state.client_edict(cl).client.ps.stats[shared.STAT_FRAGS]
        printing.printf("%s", status_line(
            i, frags, cl, init.svs.realtime - cl.lastmessage,
            network.address_to_string(cl.netchan.remote_address)))
    printing.printf("\n")


def _console_say() -> None:
    """``say`` on a dedicated server's console."""
    if engine.commands.argc() < 2:
        return
    if _no_server():
        return

    text = engine.commands.args
    if text[:1] == '"':
        text = text[1:-1]
    text = f"console: {text}"[:SAY_SIZE - 1]

    for client in init.svs.clients[:init.server.maxclients]:
        if client.state == CS.SPAWNED:
            send.client_printf(client, shared.PRINT_CHAT, "%s\n", text)


def _heartbeat() -> None:
    init.svs.last_heartbeat = -9999999


def _serverinfo() -> None:
    printing.printf("Server info settings:\n")
    infostring.print_info(engine.cvars.server_info())


def _dump_user() -> None:
    """``dumpuser <slot or name>``: a client's info strings."""
    if _no_server():
        return
    if engine.commands.argc() != 2:
        printing.printf("Usage: dumpuser <userid>\n")
        return
    if not _set_player():
        return
    printing.printf("userinfo\n")
    printing.printf("--------\n")
    infostring.print_info(init.server.client.userinfo)


def _signon_message() -> SizeBuffer | None:
    """A server demo's first message: the serverdata and the configstrings."""
    sv = init.sv
    buf = SizeBuffer()
    buf.init(SIGNON_SIZE)

    buf.write_byte(SVC.SERVERDATA)
    buf.write_long(protocol.PROTOCOL_VERSION)
    buf.write_long(init.svs.spawncount)
    buf.write_byte(2)  # 2: a server demo (demos are always attract loops)
    buf.write_string(engine.cvars.string("gamedir"))
    buf.write_short(-1)
    buf.write_string(sv.configstrings[shared.CS_NAME])  # the full level name

    for i, cs in enumerate(sv.configstrings[:shared.MAX_CONFIGSTRINGS]):
        if cs:
            buf.write_byte(SVC.CONFIGSTRING)
            buf.write_config_string(i, cs)
            if buf.cursize + 67 >= buf.maxsize:
                printing.printf("not enough buffer space available.\n")
                return None
    return buf


def _server_record() -> None:
    """``serverrecord <name>``: records every entity and message, without player info.

    For merging into demos.
    """
    svs = init.svs
    if engine.commands.argc() != 2:
        printing.printf("serverrecord <demoname>\n")
        return
    if svs.demofile:
        printing.printf("Already recording.\n")
        return
    if init.sv.state != state.ServerState.GAME:
        printing.printf("You must be in a level to record.\n")
        return
    name = engine.commands.arg(1)
    if ".." in name or "/" in name or "\\" in name:
        printing.printf("Illegal filename.\n")
        return

    path = f"{filesystem.gamedir()}/demos/{name}.dm2"
    printing.printf("recording to %s.\n", path)
    filesystem.create_path(path)
    svs.demofile = filesystem.open_regular(path, "wb")
    if not svs.demofile:
        printing.printf("ERROR: couldn't open.\n")
        return

    svs.demo_multicast.init(DEMO_MULTICAST_SIZE)  # catches every multicast

    buf = _signon_message()
    if buf is None:
        svs.demofile.close()
        svs.demofile = None
        return

    printing.dprintf("signon message length: %i\n", buf.cursize)
    q2demo.write_block(svs.demofile, buf.data[:buf.cursize])
    # then one message a frame (sv_entities.record_demo_message)


def _server_stop() -> None:
    if not init.svs.demofile:
        printing.printf("Not doing a serverrecord.\n")
        return
    init.svs.demofile.close()
    init.svs.demofile = None
    printing.printf("Recording completed.\n")


def _kill_server() -> None:
    """Drops everyone, perhaps for a new game."""
    if not init.svs.initialized:
        return
    main.shutdown("Server was killed.\n", False)
    engine.network.config(False)  # closes the sockets


def _server_command() -> None:
    """``sv ...``: a command for the game."""
    if not init.server.game:
        printing.printf("No game loaded.\n")
        return
    init.server.game.server_command()


GAMEMODES = {  # (deathmatch, coop, singleplayer)
    "dm": ("1", "0", "0"),
    "coop": ("0", "1", "0"),
    "sp": ("0", "0", "1"),
}


def _gamemode() -> None:
    """``gamemode dm|coop|sp``, or ``gamemode ?`` for the current one."""
    if engine.commands.argc() != 2:
        printing.printf("gamemode dm, coop or sp\ngamemode ? to print current info\n")
        return

    arg = engine.commands.arg(1)
    if arg[:1] == "?":
        modes = [mode for mode, name in (("dm", "deathmatch"), ("coop", "coop"),
                                         ("sp", "singleplayer"))
                 if engine.cvars.value(name)]
        printing.printf("%s\n", " ".join(modes) + " " if modes else "none")
        return

    if arg not in GAMEMODES:
        printing.printf("unknown gamemode: '%s'\nspecify dm, coop or sp\n", arg)
        return
    for name, value in zip(("deathmatch", "coop", "singleplayer"), GAMEMODES[arg], strict=True):
        engine.cvars.set(name, value)


def init_operator_commands() -> None:
    commands = [
        ("gamemode", _gamemode),
        ("heartbeat", _heartbeat),
        ("kick", _kick),
        ("status", _status),
        ("serverinfo", _serverinfo),
        ("dumpuser", _dump_user),
        ("map", _map),
        ("listmaps", _list_maps),
        ("demomap", _demo_map),
        ("gamemap", _game_map),
        ("setmaster", _set_master),
    ]
    if engine.frame_cvars.dedicated.value:
        commands.append(("say", _console_say))
    commands += [
        ("serverrecord", _server_record),
        ("serverstop", _server_stop),
        ("save", save.savegame_command),
        ("load", save.loadgame_command),
        ("killserver", _kill_server),
        ("sv", _server_command),
    ]
    for name, function in commands:
        engine.commands.add_command(name, function)
