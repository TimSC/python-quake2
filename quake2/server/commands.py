"""The server operator's console commands (Yamagi's sv_cmd.c).

``OperatorCommands.init`` adds them: maps (``map``, ``gamemap``,
``demomap``, ``listmaps``), clients (``kick``, ``status``, ``dumpuser``,
the dedicated console's ``say``), the server info, masters and heartbeats,
the server demo (``serverrecord``, ``serverstop``), saves, ``killserver``,
``gamemode``, and ``sv`` for the game's own commands.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import socket
from typing import TYPE_CHECKING

from q2data import demo as q2demo
from quake2.engine import filesystem, printing, protocol
from quake2.engine.messages import SizeBuffer
from quake2.platform import network
from quake2.server import save, send, state
from quake2.shared import infostring
from quake2.shared.game_api import PRINT_CHAT, PRINT_HIGH, STAT_FRAGS
from quake2.shared.limits import CS_NAME, MAX_CONFIGSTRINGS, MAX_QPATH, MAX_TOKEN_CHARS
from quake2.shared.text import parse_int

if TYPE_CHECKING:
    from quake2.server.main import Server

CS = state.ClientState
SVC = protocol.SvcOp

SAY_SIZE = 1024  # the C's char text[1024]
DEMO_MULTICAST_SIZE = 65536  # the C's is MAX_MSGLEN, which a busy frame overflows
SIGNON_SIZE = 32768


def find_client(who: str, clients: list) -> state.Client | str:
    """The client a command names, by slot number or name; else why not.

    A name starting with a digit is a slot number, read as the C's strtol
    (so "1abc" is slot 1).
    """
    if who[:1].isdigit():
        slot = parse_int(who)
        if slot >= len(clients):
            return f"Bad client slot: {slot}\n"
        if clients[slot].state == CS.FREE:
            return f"Client {slot} is not active\n"
        return clients[slot]

    for cl in clients:
        if cl.state != CS.FREE and cl.name == who:
            return cl
    return f"Userid {who} is not on the server\n"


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


    # then one message a frame (sv_entities.record_demo_message)


GAMEMODES = {  # (deathmatch, coop, singleplayer)
    "dm": ("1", "0", "0"),
    "coop": ("0", "1", "0"),
    "sp": ("0", "0", "1"),
}


class OperatorCommands:
    """The server operator's console commands: maps, kicks, status, demos and the rest."""

    def __init__(self, server: "Server") -> None:
        self.engine = server.engine
        self.server = server

    def _no_server(self) -> bool:
        if not self.server.persistent.initialized:
            printing.printf("No server running.\n")
            return True
        return False

    def _set_master(self) -> None:
        """``setmaster <address>...``: the master servers to send heartbeats to."""
        if not self.engine.frame_cvars.dedicated.value:
            printing.printf("Only dedicated servers use masters.\n")
            return

        self.engine.cvars.set("public", "1")  # listed in the masters

        masters = self.server.masters
        for i in range(1, state.MAX_MASTERS):
            masters[i] = protocol.NetAddress()

        slot = 1  # slot 0 is always the id master
        for i in range(1, self.engine.commands.argc()):
            if slot == state.MAX_MASTERS:
                break
            # into the slot it goes to (the C parses into slot i, which leaves
            # a gap after a bad address)
            adr = network.string_to_address(self.engine.commands.arg(i))
            if adr is None:
                printing.printf("Bad address: %s\n", self.engine.commands.arg(i))
                continue
            masters[slot] = adr
            if masters[slot].port == 0:
                masters[slot].port = socket.htons(protocol.PORT_MASTER)

            printing.printf("Master server at %s\n", network.address_to_string(masters[slot]))
            printing.printf("Sending a ping.\n")
            self.engine.netchan.out_of_band_print(protocol.NetSource.SERVER, masters[slot], "ping")
            slot += 1

        self.server.persistent.last_heartbeat = -9999999

    def _set_player(self) -> bool:
        """Makes the client that argument 1 names the current one."""
        if self.engine.commands.argc() < 2:
            return False
        who = self.engine.commands.arg(1)
        clients = self.server.persistent.clients[:self.server.maxclients]
        found = find_client(who, clients)

        if who[:1].isdigit():
            # the C makes a slot current even when it isn't active
            slot = parse_int(who)
            if slot < len(clients):
                self.server.set_client(clients[slot])
        if isinstance(found, str):
            printing.printf("%s", found)
            return False
        self.server.set_client(found)
        return True

    def _save_level_for_return(self) -> None:
        """Saves the level being left, with no clients in it.

        So the clients spawn at spawn points when the level is entered again,
        instead of in the bodies they left.
        """
        maxclients = self.server.maxclients
        was_in_use = []
        for i in range(maxclients):
            clent = self.server.edict(i + 1)
            was_in_use.append(bool(clent.inuse))
            clent.inuse = False

        self.server.saves.write_level_file()

        for i in range(maxclients):
            self.server.edict(i + 1).inuse = was_in_use[i]  # for the clients to move over

    def _game_map(self) -> None:
        """``gamemap <map>``: saves the level being left and goes to a new one.

        A map starting with '*' begins a new unit, which clears the current
        save's levels; ``*inter.cin+jail`` clears them, plays inter.cin and
        goes to jail.bsp.
        """
        if self.engine.commands.argc() != 2:
            printing.printf("USAGE: gamemap <map>\n")
            return
        name = self.engine.commands.arg(1)
        if len(name) >= MAX_QPATH:
            printing.printf("gamemap is too long\n")
            return

        printing.dprintf("%s(%s)\n", "SV_GameMap_f", name)
        self.engine.filesystem.create_path(f"{self.engine.filesystem.gamedir}/save/current/")

        if name[:1] == "*":
            save.wipe_savegame(self.engine.filesystem, "current")
        elif self.server.level.state == state.ServerState.GAME:
            self._save_level_for_return()

        name = self._map_name_as_file(name)
        self.server.maps.start_map(False, name, False, False)
        # the server state for saves
        self.server.persistent.mapcmd = name[:MAX_TOKEN_CHARS - 1]

        if not self.engine.frame_cvars.dedicated.value:
            # the autosave
            self.server.saves.write_server_file(True)
            save.copy_savegame(self.engine.filesystem, "current", "save0")

    def _map(self) -> None:
        """``map <map>``: goes to a map, with no save of the level being left."""
        if self.engine.commands.argc() != 2:
            printing.printf("USAGE: map <mapname>\n")
            return

        # a level (not a picture, demo or cinematic) has to exist
        name = self.engine.commands.arg(1)
        if "." not in name and "$" not in name and name[:1] != "*":
            expanded = f"maps/{name}.bsp"
            if self.engine.filesystem.load_file(expanded)[0] < 0:
                printing.printf("Can't find %s\n", expanded)
                return

        self.server.level.state = state.ServerState.DEAD  # don't save the level being left
        save.wipe_savegame(self.engine.filesystem, "current")
        self._game_map()

    def _kick(self) -> None:
        """``kick <slot or name>``."""
        if self._no_server():
            return
        if self.engine.commands.argc() != 2:
            printing.printf("Usage: kick <userid>\n")
            return
        if not self._set_player():
            return

        cl = self.server.client
        if cl.state == CS.SPAWNED and cl.name:
            self.server.send.broadcast_printf(PRINT_HIGH, "%s was kicked\n", cl.name)
        # to the client itself too: once dropped it doesn't get the broadcast
        send.client_printf(cl, PRINT_HIGH, "You were kicked from the game\n")
        self.server.drop_client(cl)
        cl.lastmessage = self.server.persistent.realtime  # in case there is a funny zombie

    def _status(self) -> None:
        if not self.server.persistent.clients:
            printing.printf("No server running.\n")
            return

        printing.printf("map              : %s\n", self.server.level.name)
        printing.printf(STATUS_HEADER)
        for i, cl in enumerate(self.server.persistent.clients[:self.server.maxclients]):
            if cl.state == CS.FREE:
                continue
            frags = self.server.client_edict(cl).client.ps.stats[STAT_FRAGS]
            printing.printf("%s", status_line(
                i, frags, cl, self.server.persistent.realtime - cl.lastmessage,
                network.address_to_string(cl.netchan.remote_address)))
        printing.printf("\n")

    def _console_say(self) -> None:
        """``say`` on a dedicated server's console."""
        if self.engine.commands.argc() < 2:
            return
        if self._no_server():
            return

        text = self.engine.commands.args
        if text[:1] == '"':
            text = text[1:-1]
        text = f"console: {text}"[:SAY_SIZE - 1]

        for client in self.server.persistent.clients[:self.server.maxclients]:
            if client.state == CS.SPAWNED:
                send.client_printf(client, PRINT_CHAT, "%s\n", text)

    def _heartbeat(self) -> None:
        self.server.persistent.last_heartbeat = -9999999

    def _dump_user(self) -> None:
        """``dumpuser <slot or name>``: a client's info strings."""
        if self._no_server():
            return
        if self.engine.commands.argc() != 2:
            printing.printf("Usage: dumpuser <userid>\n")
            return
        if not self._set_player():
            return
        printing.printf("userinfo\n")
        printing.printf("--------\n")
        infostring.print_info(self.server.client.userinfo)

    def _signon_message(self) -> SizeBuffer | None:
        """A server demo's first message: the serverdata and the configstrings."""
        sv = self.server.level
        buf = SizeBuffer()
        buf.init(SIGNON_SIZE)

        buf.write_byte(SVC.SERVERDATA)
        buf.write_long(protocol.PROTOCOL_VERSION)
        buf.write_long(self.server.persistent.spawncount)
        buf.write_byte(2)  # 2: a server demo (demos are always attract loops)
        buf.write_string(self.engine.cvars.string("gamedir"))
        buf.write_short(-1)
        buf.write_string(sv.configstrings[CS_NAME])  # the full level name

        for i, cs in enumerate(sv.configstrings[:MAX_CONFIGSTRINGS]):
            if cs:
                buf.write_byte(SVC.CONFIGSTRING)
                buf.write_config_string(i, cs)
                if buf.cursize + 67 >= buf.maxsize:
                    printing.printf("not enough buffer space available.\n")
                    return None
        return buf

    def _server_record(self) -> None:
        """``serverrecord <name>``: records every entity and message, without player info.

        For merging into demos.
        """
        svs = self.server.persistent
        if self.engine.commands.argc() != 2:
            printing.printf("serverrecord <demoname>\n")
            return
        if svs.demofile:
            printing.printf("Already recording.\n")
            return
        if self.server.level.state != state.ServerState.GAME:
            printing.printf("You must be in a level to record.\n")
            return
        name = self.engine.commands.arg(1)
        if ".." in name or "/" in name or "\\" in name:
            printing.printf("Illegal filename.\n")
            return

        path = f"{self.engine.filesystem.gamedir}/demos/{name}.dm2"
        printing.printf("recording to %s.\n", path)
        self.engine.filesystem.create_path(path)
        svs.demofile = filesystem.open_regular(path, "wb")
        if not svs.demofile:
            printing.printf("ERROR: couldn't open.\n")
            return

        svs.demo_multicast.init(DEMO_MULTICAST_SIZE)  # catches every multicast

        buf = self._signon_message()
        if buf is None:
            svs.demofile.close()
            svs.demofile = None
            return

        printing.dprintf("signon message length: %i\n", buf.cursize)
        q2demo.write_block(svs.demofile, buf.data[:buf.cursize])

    def _server_stop(self) -> None:
        if not self.server.persistent.demofile:
            printing.printf("Not doing a serverrecord.\n")
            return
        self.server.persistent.demofile.close()
        self.server.persistent.demofile = None
        printing.printf("Recording completed.\n")

    def _kill_server(self) -> None:
        """Drops everyone, perhaps for a new game."""
        if not self.server.persistent.initialized:
            return
        self.server.shutdown("Server was killed.\n", False)
        self.engine.network.config(False)  # closes the sockets

    def _server_command(self) -> None:
        """``sv ...``: a command for the game."""
        if not self.server.game:
            printing.printf("No game loaded.\n")
            return
        self.server.game.server_command()

    def init(self) -> None:
        """Registers the commands (say only on a dedicated server)."""
        commands = [
            ("gamemode", self._gamemode),
            ("heartbeat", self._heartbeat),
            ("kick", self._kick),
            ("status", self._status),
            ("serverinfo", self._serverinfo),
            ("dumpuser", self._dump_user),
            ("map", self._map),
            ("listmaps", self._list_maps),
            ("demomap", self._demo_map),
            ("gamemap", self._game_map),
            ("setmaster", self._set_master),
        ]
        if self.engine.frame_cvars.dedicated.value:
            commands.append(("say", self._console_say))
        commands += [
            ("serverrecord", self._server_record),
            ("serverstop", self._server_stop),
            ("save", self.server.saves.savegame_command),
            ("load", self.server.saves.loadgame_command),
            ("killserver", self._kill_server),
            ("sv", self._server_command),
        ]
        for name, function in commands:
            self.engine.commands.add_command(name, function)

    def _demo_map(self) -> None:
        """``demomap <demo.dm2>``: plays a demo (or a cinematic) on the server."""
        if self.engine.commands.argc() != 2:
            printing.printf("USAGE: demomap <demoname.dm2>\n")
            return
        self.server.maps.start_map(True, self.engine.commands.arg(1), False, False)

    def _map_name_as_file(self, name: str) -> str:
        """The map name in the case of its file (e.g. "BASE1" for maps/base1.bsp).

        A save made under the wrong case would not be found when coming back
        to the map. (Forms like base2$base1 aren't handled.)
        """
        star = name[:1] == "*"
        size, f = self.engine.filesystem.open_file(f"maps/{name[1:] if star else name}.bsp", False)
        if size < 0:
            return name
        path = self.engine.filesystem.filename_for_handle(f)[:MAX_QPATH - 1]
        self.engine.filesystem.close_file(f)

        fixed = path[4:]  # without "maps", keeping the '/'
        fixed = "*" + fixed[1:] if star else fixed[1:]
        return fixed[:-4]  # without ".bsp"

    def _serverinfo(self) -> None:
        printing.printf("Server info settings:\n")
        infostring.print_info(self.engine.cvars.server_info())

    def _gamemode(self) -> None:
        """``gamemode dm|coop|sp``, or ``gamemode ?`` for the current one."""
        if self.engine.commands.argc() != 2:
            printing.printf("gamemode dm, coop or sp\ngamemode ? to print current info\n")
            return

        arg = self.engine.commands.arg(1)
        if arg[:1] == "?":
            modes = [mode for mode, name in (("dm", "deathmatch"), ("coop", "coop"),
                                             ("sp", "singleplayer"))
                     if self.engine.cvars.value(name)]
            printing.printf("%s\n", " ".join(modes) + " " if modes else "none")
            return

        if arg not in GAMEMODES:
            printing.printf("unknown gamemode: '%s'\nspecify dm, coop or sp\n", arg)
            return
        for name, value in zip(("deathmatch", "coop", "singleplayer"), GAMEMODES[arg],
                               strict=True):
            self.engine.cvars.set(name, value)

    def _list_maps(self) -> None:
        printing.printf("\n")
        found = self.engine.filesystem.list_files("maps/*.bsp", 0, 0)
        for path in found:
            printing.printf("%s\n", path.rsplit("/", 1)[-1].split(".")[0])
