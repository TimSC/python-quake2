"""The server: its state, its frame, its clients' life cycle and the masters
(Yamagi's sv_main.c).

``Server`` holds what the C keeps in its server globals: the level being
played (``level``, the C's ``sv``), the state that lasts across levels
(``persistent``, the C's ``svs``: the client slots, the challenges, the
frame ring, the server demo), the client whose packet or command is being
handled (``client`` and its edict, ``player``), the cvars and the loaded
game (``game``, the C's ``ge``), and its parts: the world, the frames, what
it sends and reads, the maps, the saves and the game interface.

The engine calls ``server.init`` once, ``server.run_frame`` every frame and
``server.shutdown`` when a game ends. A frame reads the clients' packets,
runs the game every 100 ms and sends the clients their frames.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from __future__ import annotations

import functools
import struct
import traceback
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from quake2.engine import errors, printing, protocol
from quake2.platform import network, system
from quake2.server import (
    commands,
    connectionless,
    context,
    entities,
    game_imports,
    init,
    save,
    send,
    state,
    user,
    world,
)
from quake2.shared import infostring, rand, text
from quake2.shared.game_api import (
    CVAR_ARCHIVE,
    CVAR_LATCH,
    CVAR_NOSET,
    CVAR_SERVERINFO,
    DF_INSTANT_ITEMS,
    PRINT_HIGH,
    STAT_FRAGS,
)
from quake2.shared.infostring import MAX_INFO_STRING

if TYPE_CHECKING:
    from quake2.engine.engine import Engine
    from quake2.server import (
        commands,
        connectionless,
        entities,
        game_imports,
        init,
        save,
        send,
        user,
        world,
    )

CS = state.ClientState
SVC = protocol.SvcOp

HEARTBEAT_SECONDS = 300
STATUS_SIZE = protocol.MAX_MSGLEN - 16  # the C's static char status[MAX_MSGLEN - 16]
NAME_SIZE = 32


class Server:
    """The level, the persistent server state, the current client, and the
    server's parts.

    The parts are made when first used: their modules import this one.
    """

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.level = state.Level()
        self.persistent = state.Persistent()
        self.client: state.Client | None = None  # whose message is being handled
        self.player = None  # that client's edict
        self.cvars: context.ServerCvars | None = None  # None until init
        self.game: Any = None  # the loaded game's exports (the C's ge), None without one
        self.masters = [protocol.NetAddress() for _ in range(state.MAX_MASTERS)]  # slot 0: id's

    @property
    def maxclients(self) -> int:
        return int(self.cvars.maxclients.value)

    @property
    def clients(self) -> list[state.Client]:
        """The client slots (maxclients of them, made by new_game)."""
        return self.persistent.clients

    def make_clients(self, count: int) -> None:
        self.persistent.clients = [state.Client(slot) for slot in range(count)]

    def clients_from(self, least: state.ClientState) -> Iterator[state.Client]:
        """The clients in this state or later (connected, spawned)."""
        return (cl for cl in self.clients if cl.state >= least)

    def edict(self, number: int) -> Any:
        """The game's entity by number."""
        return self.game.edicts[number]

    def edict_index(self, ent: Any) -> int:
        return self.game.edicts.index(ent)

    def client_edict(self, client: state.Client) -> Any:
        """A client's player entity: the one after the world, by slot."""
        return self.game.edicts[1 + client.slot]

    def set_client(self, client: state.Client) -> None:
        """Makes client the one being handled, with its edict as the player."""
        self.client = client
        self.player = self.client_edict(client)

    @functools.cached_property
    def world(self) -> world.World:
        """The area tree and the entities linked into it."""

        return world.World(self)

    @functools.cached_property
    def frames(self) -> entities.ClientFrames:
        """The frames the clients are sent."""

        return entities.ClientFrames(self)

    @functools.cached_property
    def send(self) -> send.Sender:
        """What the server sends its clients."""

        return send.Sender(self)

    @functools.cached_property
    def connectionless(self) -> connectionless.Connectionless:
        """The packets sent outside a connection."""

        return connectionless.Connectionless(self)

    @functools.cached_property
    def saves(self) -> save.SaveGames:
        """The save games (the server's half)."""

        return save.SaveGames(self)

    @functools.cached_property
    def operator_commands(self) -> commands.OperatorCommands:
        """The server operator's console commands."""

        return commands.OperatorCommands(self)

    @functools.cached_property
    def parser(self) -> user.ClientMessageParser:
        """What the clients send the server."""

        return user.ClientMessageParser(self)

    @functools.cached_property
    def game_interface(self) -> game_imports.GameInterface:
        """The server's side of the game interface."""

        return game_imports.GameInterface(self)

    @functools.cached_property
    def maps(self) -> init.MapLoader:
        """Starting games and maps."""

        return init.MapLoader(self)

    def _clients(self) -> list[state.Client]:
        return self.persistent.clients[:self.maxclients]

    def drop_client(self, drop: state.Client) -> None:
        """A client leaves the server (not when the whole server stops).

        It stays a zombie for a few seconds, so its last reliable message can
        still be sent again.
        """
        drop.netchan.message.write_byte(SVC.DISCONNECT)

        if drop.state == CS.SPAWNED:
            # removes the body, among others
            self.game.client_disconnect(self.client_edict(drop))

        if drop.download:
            self.engine.filesystem.free_file(drop.download)
            drop.download = None

        drop.state = CS.ZOMBIE
        drop.name = ""

    def status_string(self) -> str:
        """The server info and the players, for heartbeats and ``status`` replies."""
        status = (self.engine.cvars.server_info() + "\n")[:STATUS_SIZE - 1]
        for cl in self._clients():
            if cl.state in (CS.CONNECTED, CS.SPAWNED):
                frags = self.client_edict(cl).client.ps.stats[STAT_FRAGS]
                player = f'{frags} {cl.ping} "{cl.name}"\n'
                if len(status) + len(player) >= STATUS_SIZE:
                    break  # no room for more
                status += player
        return status

    def accept_client(self, newcl: state.Client, adr, qport: int, userinfo: str,
                      challenge: int) -> None:
        """Sets up a connecting client in its slot, unless the game refuses it.

        The one place a client is set up.
        """
        cvars = self.cvars
        self.client = newcl
        ent = self.client_edict(newcl)
        newcl.challenge = challenge  # kept for the checksums

        # the game may refuse the client or change its userinfo
        accepted, userinfo = self.game.client_connect(ent, userinfo)
        if not accepted:
            reason = infostring.value_for_key(userinfo, "rejmsg")
            refusal = f"print\n{reason}\nConnection refused.\n" if reason else \
                "print\nConnection refused.\n"
            self.engine.netchan.out_of_band_print(protocol.NetSource.SERVER, adr, refusal)
            printing.dprintf("Game rejected a connection.\n")
            return

        newcl.userinfo = userinfo[:MAX_INFO_STRING - 1]
        self.userinfo_changed(newcl)

        connect = "client_connect"
        if cvars.downloadserver.string:
            connect += f" dlserver={cvars.downloadserver.string}"
        self.engine.netchan.out_of_band_print(protocol.NetSource.SERVER, adr, connect)

        self.engine.netchan.setup(protocol.NetSource.SERVER, newcl.netchan, adr, qport)
        newcl.state = CS.CONNECTED

        newcl.datagram.init(protocol.MAX_MSGLEN)
        newcl.datagram.allowoverflow = True
        newcl.lastmessage = self.persistent.realtime  # no timeout yet
        newcl.lastconnect = self.persistent.realtime

    def _calc_pings(self) -> None:
        """Each client's ping: the average latency of its acknowledged frames."""
        for cl in self._clients():
            if cl.state != CS.SPAWNED:
                continue
            latencies = [t for t in cl.frame_latency[:state.LATENCY_COUNTS] if t > 0]
            cl.ping = sum(latencies) // len(latencies) if latencies else 0
            self.client_edict(cl).client.ping = cl.ping  # for the game

    def _give_msec(self) -> None:
        """Every 16 frames, the time the clients' moves may take (more is cheating)."""
        if self.level.framenum & 15:
            return
        for cl in self._clients():
            if cl.state != CS.FREE:
                cl.command_msec = 1800  # 1600 and some slop

    def _client_for_packet(self, qport: int) -> state.Client | None:
        for cl in self._clients():
            if (cl.state != CS.FREE
                and network.same_host(self.engine.netchan.net_from, cl.netchan.remote_address)
                    and cl.netchan.qport == qport):
                return cl
        return None

    def _read_packets(self) -> None:
        msg = self.engine.net_message
        while True:
            sender = self.engine.network.get_packet(protocol.NetSource.SERVER, msg)
            if sender is None:
                break
            self.engine.netchan.net_from = sender

            # a connectionless packet starts with 0xffffffff
            if msg.cursize >= 4 and struct.unpack_from("<i", msg.data, 0)[0] == -1:
                try:
                    self.connectionless.packet()
                except errors.DropError:
                    raise
                except Exception as err:
                    self._untrusted_data_error(err, "connectionless packet")
                continue

            # the qport, to fix up routers that translate addresses
            msg.begin_reading()
            msg.read_long()  # sequence number
            msg.read_long()  # acknowledged sequence number
            qport = msg.read_short() & 0xffff

            cl = self._client_for_packet(qport)
            if cl is None:
                continue

            if cl.netchan.remote_address.port != self.engine.netchan.net_from.port:
                printing.printf("%s: fixing up a translated port\n", "SV_ReadPackets")
                cl.netchan.remote_address.port = self.engine.netchan.net_from.port

            if not self.engine.netchan.process(cl.netchan, msg) or cl.state == CS.ZOMBIE:
                continue  # not a valid, sequenced packet
            cl.lastmessage = self.persistent.realtime  # no timeout
            if self.level.demofile and self.level.state == state.ServerState.DEMO:
                continue
            try:
                self.parser.execute_client_message(cl)
            except errors.DropError:
                raise
            except Exception as err:
                self._untrusted_data_error(err, f"message from {cl.name}")
                self.drop_client(cl)

    def _check_timeouts(self) -> None:
        """Drops the clients silent for ``timeout`` seconds, and frees the old zombies.

        Server time, not real time, so a debugger doesn't drop the local client.
        """
        cvars = self.cvars
        realtime = self.persistent.realtime
        droppoint = int(realtime - 1000 * cvars.timeout.value)
        zombiepoint = int(realtime - 1000 * cvars.zombietime.value)

        for cl in self._clients():
            if cl.lastmessage > realtime:
                cl.lastmessage = realtime  # message times can be wrong across a level change

            if cl.state == CS.ZOMBIE and cl.lastmessage < zombiepoint:
                cl.state = CS.FREE  # can be used again
                continue

            if cl.state in (CS.CONNECTED, CS.SPAWNED) and cl.lastmessage < droppoint:
                self.send.broadcast_printf(PRINT_HIGH, "%s timed out\n", cl.name)
                self.drop_client(cl)
                cl.state = CS.FREE  # no zombie

    def _prep_world_frame(self) -> None:
        """Clears the entities' events: they last one message.

        Before the world logic, as the players are handled outside RunFrame.
        """
        for i in range(self.game.num_edicts):
            self.edict(i).s.event = 0

    def _run_game_frame(self) -> None:
        cvars = self.cvars
        sv = self.level
        if self.engine.frame_cvars.host_speeds.value:
            self.engine.frame_state.time_before_game = system.milliseconds()

        # the frame number moves on even when paused, or the delta compression
        # gets confused when a client has the "current" frame
        sv.framenum += 1
        sv.time = sv.framenum * 100

        if not cvars.paused.value or cvars.maxclients.value > 1:
            self.game.run_frame()

            # never more than one frame behind
            if sv.time < self.persistent.realtime:
                if cvars.showclamp.value:
                    printing.printf("sv highclamp\n")
                self.persistent.realtime = sv.time

        if self.engine.frame_cvars.host_speeds.value:
            self.engine.frame_state.time_after_game = system.milliseconds()

    def optimizations(self) -> int:
        """The sv_optimize_*_loadtime flags of this game mode."""
        gamemode = self.persistent.gamemode
        if gamemode <= 0 or gamemode > 3:
            return 0
        cvars = self.cvars
        cv = cvars.optimize_sp_loadtime if gamemode == state.GAMEMODE_SP else \
            cvars.optimize_mp_loadtime
        return int(cv.value) & state.OPTIMIZE_MASK_ALL

    def run_frame(self, usec: int) -> None:
        cvars = self.cvars
        sv = self.level
        svs = self.persistent
        self.engine.frame_state.time_before_game = self.engine.frame_state.time_after_game = 0

        if not svs.initialized:
            return

        svs.realtime += usec // 1000
        rand.randk()  # keeps the random numbers time dependent

        self._check_timeouts()
        self._read_packets()

        # clients getting ready to spawn get their sign-on faster
        fast_signon = self.optimizations() & state.OPTIMIZE_SENDRATE
        if fast_signon:
            self.send.send_prep_client_messages()

        # the world moves on once enough time has passed
        if not cvars.timedemo.value and svs.realtime < sv.time:
            if sv.time - svs.realtime > 100:
                # never let the time get too far off
                if cvars.showclamp.value:
                    printing.printf("sv lowclamp\n")
                svs.realtime = sv.time - 100
            self.engine.network.sleep(sv.time - svs.realtime)
            return

        self._calc_pings()
        self._give_msec()
        self._run_game_frame()

        self.send.send_client_messages()
        if not fast_signon:
            self.send.send_prep_client_messages()

        self.frames.record_demo_message()  # serverrecord
        self._master_heartbeat()
        self._prep_world_frame()  # clears the events for the next frame

    def _public_dedicated(self) -> bool:
        cvars = self.cvars
        dedicated = self.engine.frame_cvars.dedicated
        # only public dedicated servers talk to masters
        return (dedicated is not None and bool(dedicated.value)
                and cvars is not None and bool(cvars.public.value))

    def _master_heartbeat(self) -> None:
        """Tells the masters every few minutes that the server is up, and its status."""
        if not self._public_dedicated():
            return

        svs = self.persistent
        if svs.last_heartbeat > svs.realtime:
            svs.last_heartbeat = svs.realtime  # the time wrapped around
        if svs.realtime - svs.last_heartbeat < HEARTBEAT_SECONDS * 1000:
            return
        svs.last_heartbeat = svs.realtime

        status = self.status_string()  # as for a status packet
        for adr in self.masters:
            if adr.port:
                printing.printf("Sending heartbeat to %s\n", network.address_to_string(adr))
                self.engine.netchan.out_of_band_print(protocol.NetSource.SERVER, adr,
                                               "heartbeat\n" + status)

    def _master_shutdown(self) -> None:
        """Tells the masters the server is going down."""
        if not self._public_dedicated():
            return
        for i, adr in enumerate(self.masters):
            if adr.port:
                if i > 0:
                    printing.printf("Sending heartbeat to %s\n", network.address_to_string(adr))
                self.engine.netchan.out_of_band_print(protocol.NetSource.SERVER, adr, "shutdown")

    def userinfo_changed(self, cl: state.Client) -> None:
        """Takes the name and the rate from a client's new userinfo."""
        # the game may change it
        self.game.client_userinfo_changed(self.client_edict(cl), cl.userinfo)

        name = infostring.value_for_key(cl.userinfo, "name")[:NAME_SIZE - 1]
        cl.name = "".join(chr(ord(c) & 127) for c in name)  # without the high bit

        rate = infostring.value_for_key(cl.userinfo, "rate")
        cl.rate = min(max(text.parse_int(rate), 100), 15000) if rate else 5000

    def init(self) -> None:
        """Sets the server up, once at start-up (not for each game)."""
        self.operator_commands.init()

        get = self.engine.cvars.get
        info_latch = CVAR_SERVERINFO | CVAR_LATCH
        optimize_sp = get("sv_optimize_sp_loadtime", "31", 0)
        optimize_mp = get("sv_optimize_mp_loadtime", "7", 0)
        rcon_password = get("rcon_password", "", 0)
        get("skill", "1", 0)
        get("singleplayer", "0", info_latch)
        get("deathmatch", "0", info_latch)
        get("coop", "0", info_latch)
        get("dmflags", str(DF_INSTANT_ITEMS), CVAR_SERVERINFO)
        get("fraglimit", "0", CVAR_SERVERINFO)
        get("timelimit", "0", CVAR_SERVERINFO)
        get("cheats", "0", info_latch)
        get("protocol", str(protocol.PROTOCOL_VERSION), CVAR_SERVERINFO | CVAR_NOSET)

        self.cvars = context.ServerCvars(
            optimize_sp_loadtime=optimize_sp,
            optimize_mp_loadtime=optimize_mp,
            rcon_password=rcon_password,
            maxclients=get("maxclients", "1", info_latch),
            hostname=get("hostname", "noname", CVAR_SERVERINFO | CVAR_ARCHIVE),
            timeout=get("timeout", "125", 0),
            zombietime=get("zombietime", "2", 0),
            showclamp=get("showclamp", "0", 0),
            paused=get("paused", "0", 0),
            timedemo=get("timedemo", "0", 0),
            enforcetime=get("sv_enforcetime", "0", 0),
            allow_download=get("allow_download", "1", CVAR_ARCHIVE),
            allow_download_players=get("allow_download_players", "0", CVAR_ARCHIVE),
            allow_download_models=get("allow_download_models", "1", CVAR_ARCHIVE),
            allow_download_sounds=get("allow_download_sounds", "1", CVAR_ARCHIVE),
            allow_download_maps=get("allow_download_maps", "1", CVAR_ARCHIVE),
            downloadserver=get("sv_downloadserver", "", 0),
            noreload=get("sv_noreload", "0", 0),
            airaccelerate=get("sv_airaccelerate", "0", CVAR_LATCH),
            public=get("public", "0", 0),
            entfile=get("sv_entfile", "1", CVAR_ARCHIVE),
        )

        self.engine.net_message.init(protocol.MAX_MSGLEN)

    def _final_message(self, message: str, reconnect: bool) -> None:
        """Sends every client a last message, at once (the server is about to stop)."""
        msg = self.engine.net_message
        msg.clear()
        msg.write_byte(SVC.PRINT)
        msg.write_byte(PRINT_HIGH)
        msg.write_string(message)
        msg.write_byte((SVC.RECONNECT if reconnect else SVC.DISCONNECT).value)

        # The clients of the server being stopped, not maxclients: that may
        # already be set for the next game (4 for coop after single player).
        # num_client_entities is maxclients * UPDATE_BACKUP * 64 of this server.
        count = self.persistent.num_client_entities // (protocol.UPDATE_BACKUP * 64)
        connected = [cl for cl in self.persistent.clients[:count]
                     if cl.state >= CS.CONNECTED]
        for _ in range(2):  # twice, against OS buffers that are too small
            for cl in connected:
                self.engine.netchan.transmit(cl.netchan, msg.data[:msg.cursize])

    def clear_baselines(self) -> None:
        self.level.baselines = []
        self.level.numbaselines = 0

    def shutdown(self, finalmsg: str, reconnect: bool) -> None:
        """Stops the server, when a game ends (and before quitting or a fatal error)."""
        if self.persistent.clients:
            self._final_message(finalmsg, reconnect)

        self._master_shutdown()
        self.game_interface.shutdown_game()

        sv = self.level
        if sv.demofile:
            self.engine.filesystem.close_file(sv.demofile)
        sv.configstrings_overflow = []
        self.clear_baselines()
        sv.clear()
        self.engine.frame_state.server_state = sv.state.value

        if self.persistent.demofile is not None:
            self.persistent.demofile.close()
        self.persistent.clear()

    def _untrusted_data_error(self, err: Exception, what: str) -> None:
        """Reports an exception while handling a packet (not in the C).

        Packets are untrusted data, and an exception a bad one causes (where
        the C would read garbage or drop the client) would otherwise end the
        whole server: a connectionless packet is ignored instead, and a
        client's message drops that client. The traceback shows with
        developer 1.
        """
        sender = network.address_to_string(self.engine.netchan.net_from)
        printing.printf("{}: {} in {} from {}, ignored\n".format(
            "SV_ReadPackets", type(err).__name__, what, sender))
        printing.dprintf("{}".format("".join(traceback.format_exception(err))))
