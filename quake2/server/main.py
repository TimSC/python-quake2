"""The server's frame, its clients' life cycle and the masters (Yamagi's sv_main.c).

The engine calls ``SV_Init`` once, ``SV_Frame`` every frame and
``SV_Shutdown`` when a game ends. A frame reads the clients' packets,
runs the game every 100 ms and sends the clients their frames.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from __future__ import annotations

import struct
import traceback

from quake2.engine import (
    errors,
    filesystem,
    infostring,
    netchan,
    printing,
    protocol,
    rand,
    shared,
    text,
)
from quake2.engine.engine import engine
from quake2.platform import network, system
from quake2.server import (
    commands,
    connectionless,
    context,
    entities,
    game_imports,
    send,
    state,
    user,
)
from quake2.server import init as sv_init

CS = state.ClientState
SVC = protocol.SvcOp

HEARTBEAT_SECONDS = 300
STATUS_SIZE = protocol.MAX_MSGLEN - 16  # the C's static char status[MAX_MSGLEN - 16]
NAME_SIZE = 32


def _clients() -> list[state.Client]:
    return sv_init.svs.clients[:context.server.maxclients]


def drop_client(drop: state.Client) -> None:
    """A client leaves the server (not when the whole server stops).

    It stays a zombie for a few seconds, so its last reliable message can
    still be sent again.
    """
    drop.netchan.message.write_byte(SVC.DISCONNECT)

    if drop.state == CS.SPAWNED:
        # removes the body, among others
        context.server.game.client_disconnect(state.client_edict(drop))

    if drop.download:
        filesystem.free_file(drop.download)
        drop.download = None

    drop.state = CS.ZOMBIE
    drop.name = ""


def status_string() -> str:
    """The server info and the players, for heartbeats and ``status`` replies."""
    status = (engine.cvars.server_info() + "\n")[:STATUS_SIZE - 1]
    for cl in _clients():
        if cl.state in (CS.CONNECTED, CS.SPAWNED):
            frags = state.client_edict(cl).client.ps.stats[shared.STAT_FRAGS]
            player = f'{frags} {cl.ping} "{cl.name}"\n'
            if len(status) + len(player) >= STATUS_SIZE:
                break  # no room for more
            status += player
    return status


def accept_client(newcl: state.Client, adr, qport: int, userinfo: str,
                  challenge: int) -> None:
    """Sets up a connecting client in its slot, unless the game refuses it.

    The one place a client is set up.
    """
    cvars = context.server.cvars
    context.server.client = newcl
    ent = state.client_edict(newcl)
    newcl.challenge = challenge  # kept for the checksums

    # the game may refuse the client or change its userinfo
    accepted, userinfo = context.server.game.client_connect(ent, userinfo)
    if not accepted:
        reason = infostring.value_for_key(userinfo, "rejmsg")
        refusal = f"print\n{reason}\nConnection refused.\n" if reason else \
            "print\nConnection refused.\n"
        netchan.out_of_band_print(protocol.NetSource.SERVER, adr, refusal)
        printing.dprintf("Game rejected a connection.\n")
        return

    newcl.userinfo = userinfo[:shared.MAX_INFO_STRING - 1]
    userinfo_changed(newcl)

    connect = "client_connect"
    if cvars.downloadserver.string:
        connect += f" dlserver={cvars.downloadserver.string}"
    netchan.out_of_band_print(protocol.NetSource.SERVER, adr, connect)

    netchan.setup(protocol.NetSource.SERVER, newcl.netchan, adr, qport)
    newcl.state = CS.CONNECTED

    newcl.datagram.init(protocol.MAX_MSGLEN)
    newcl.datagram.allowoverflow = True
    newcl.lastmessage = sv_init.svs.realtime  # no timeout yet
    newcl.lastconnect = sv_init.svs.realtime


def _calc_pings() -> None:
    """Each client's ping: the average latency of its acknowledged frames."""
    for cl in _clients():
        if cl.state != CS.SPAWNED:
            continue
        latencies = [t for t in cl.frame_latency[:state.LATENCY_COUNTS] if t > 0]
        cl.ping = sum(latencies) // len(latencies) if latencies else 0
        state.client_edict(cl).client.ping = cl.ping  # for the game


def _give_msec() -> None:
    """Every 16 frames, the time the clients' moves may take (more is cheating)."""
    if sv_init.sv.framenum & 15:
        return
    for cl in _clients():
        if cl.state != CS.FREE:
            cl.command_msec = 1800  # 1600 and some slop


def _untrusted_data_error(err: Exception, what: str) -> None:
    """Reports an exception while handling a packet (not in the C).

    Packets are untrusted data, and an exception a bad one causes (where
    the C would read garbage or drop the client) would otherwise end the
    whole server: a connectionless packet is ignored instead, and a
    client's message drops that client. The traceback shows with
    developer 1.
    """
    printing.printf("{}: {} in {} from {}, ignored\n".format(
        "SV_ReadPackets", type(err).__name__, what, network.address_to_string(netchan.net_from)))
    printing.dprintf("{}".format("".join(traceback.format_exception(err))))


def _client_for_packet(qport: int) -> state.Client | None:
    for cl in _clients():
        if (cl.state != CS.FREE
                and network.same_host(netchan.net_from, cl.netchan.remote_address)
                and cl.netchan.qport == qport):
            return cl
    return None


def _read_packets() -> None:
    msg = engine.net_message
    while True:
        sender = engine.network.get_packet(protocol.NetSource.SERVER, msg)
        if sender is None:
            break
        netchan.net_from = sender

        # a connectionless packet starts with 0xffffffff
        if msg.cursize >= 4 and struct.unpack_from("<i", msg.data, 0)[0] == -1:
            try:
                connectionless.connectionless_packet()
            except errors.DropError:
                raise
            except Exception as err:
                _untrusted_data_error(err, "connectionless packet")
            continue

        # the qport, to fix up routers that translate addresses
        msg.begin_reading()
        msg.read_long()  # sequence number
        msg.read_long()  # acknowledged sequence number
        qport = msg.read_short() & 0xffff

        cl = _client_for_packet(qport)
        if cl is None:
            continue

        if cl.netchan.remote_address.port != netchan.net_from.port:
            printing.printf("%s: fixing up a translated port\n", "SV_ReadPackets")
            cl.netchan.remote_address.port = netchan.net_from.port

        if not netchan.process(cl.netchan, msg) or cl.state == CS.ZOMBIE:
            continue  # not a valid, sequenced packet
        cl.lastmessage = sv_init.svs.realtime  # no timeout
        if sv_init.sv.demofile and sv_init.sv.state == state.ServerState.DEMO:
            continue
        try:
            user.execute_client_message(cl)
        except errors.DropError:
            raise
        except Exception as err:
            _untrusted_data_error(err, f"message from {cl.name}")
            drop_client(cl)


def _check_timeouts() -> None:
    """Drops the clients silent for ``timeout`` seconds, and frees the old zombies.

    Server time, not real time, so a debugger doesn't drop the local client.
    """
    cvars = context.server.cvars
    realtime = sv_init.svs.realtime
    droppoint = int(realtime - 1000 * cvars.timeout.value)
    zombiepoint = int(realtime - 1000 * cvars.zombietime.value)

    for cl in _clients():
        if cl.lastmessage > realtime:
            cl.lastmessage = realtime  # message times can be wrong across a level change

        if cl.state == CS.ZOMBIE and cl.lastmessage < zombiepoint:
            cl.state = CS.FREE  # can be used again
            continue

        if cl.state in (CS.CONNECTED, CS.SPAWNED) and cl.lastmessage < droppoint:
            send.broadcast_printf(shared.PRINT_HIGH, "%s timed out\n", cl.name)
            drop_client(cl)
            cl.state = CS.FREE  # no zombie


def _prep_world_frame() -> None:
    """Clears the entities' events: they last one message.

    Before the world logic, as the players are handled outside RunFrame.
    """
    for i in range(context.server.game.num_edicts):
        state.edict_num(i).s.event = 0


def _run_game_frame() -> None:
    cvars = context.server.cvars
    sv = sv_init.sv
    if engine.frame_cvars.host_speeds.value:
        engine.frame_state.time_before_game = system.milliseconds()

    # the frame number moves on even when paused, or the delta compression
    # gets confused when a client has the "current" frame
    sv.framenum += 1
    sv.time = sv.framenum * 100

    if not cvars.paused.value or cvars.maxclients.value > 1:
        context.server.game.run_frame()

        # never more than one frame behind
        if sv.time < sv_init.svs.realtime:
            if cvars.showclamp.value:
                printing.printf("sv highclamp\n")
            sv_init.svs.realtime = sv.time

    if engine.frame_cvars.host_speeds.value:
        engine.frame_state.time_after_game = system.milliseconds()


def optimizations() -> int:
    """The sv_optimize_*_loadtime flags of this game mode."""
    gamemode = sv_init.svs.gamemode
    if gamemode <= 0 or gamemode > 3:
        return 0
    cvars = context.server.cvars
    cv = cvars.optimize_sp_loadtime if gamemode == state.GAMEMODE_SP else \
        cvars.optimize_mp_loadtime
    return int(cv.value) & state.OPTIMIZE_MASK_ALL


def run_frame(usec: int) -> None:
    cvars = context.server.cvars
    sv = sv_init.sv
    svs = sv_init.svs
    engine.frame_state.time_before_game = engine.frame_state.time_after_game = 0

    if not svs.initialized:
        return

    svs.realtime += usec // 1000
    rand.randk()  # keeps the random numbers time dependent

    _check_timeouts()
    _read_packets()

    # clients getting ready to spawn get their sign-on faster
    fast_signon = optimizations() & state.OPTIMIZE_SENDRATE
    if fast_signon:
        send.send_prep_client_messages()

    # the world moves on once enough time has passed
    if not cvars.timedemo.value and svs.realtime < sv.time:
        if sv.time - svs.realtime > 100:
            # never let the time get too far off
            if cvars.showclamp.value:
                printing.printf("sv lowclamp\n")
            svs.realtime = sv.time - 100
        engine.network.sleep(sv.time - svs.realtime)
        return

    _calc_pings()
    _give_msec()
    _run_game_frame()

    send.send_client_messages()
    if not fast_signon:
        send.send_prep_client_messages()

    entities.record_demo_message()  # serverrecord
    _master_heartbeat()
    _prep_world_frame()  # clears the events for the next frame


def _public_dedicated() -> bool:
    cvars = context.server.cvars
    # only public dedicated servers talk to masters
    return (engine.frame_cvars.dedicated is not None and bool(engine.frame_cvars.dedicated.value)
            and cvars is not None and bool(cvars.public.value))


def _master_heartbeat() -> None:
    """Tells the masters every few minutes that the server is up, and its status."""
    if not _public_dedicated():
        return

    svs = sv_init.svs
    if svs.last_heartbeat > svs.realtime:
        svs.last_heartbeat = svs.realtime  # the time wrapped around
    if svs.realtime - svs.last_heartbeat < HEARTBEAT_SECONDS * 1000:
        return
    svs.last_heartbeat = svs.realtime

    status = status_string()  # as for a status packet
    for adr in context.server.masters:
        if adr.port:
            printing.printf("Sending heartbeat to %s\n", network.address_to_string(adr))
            netchan.out_of_band_print(protocol.NetSource.SERVER, adr,
                                           "heartbeat\n" + status)


def _master_shutdown() -> None:
    """Tells the masters the server is going down."""
    if not _public_dedicated():
        return
    for i, adr in enumerate(context.server.masters):
        if adr.port:
            if i > 0:
                printing.printf("Sending heartbeat to %s\n", network.address_to_string(adr))
            netchan.out_of_band_print(protocol.NetSource.SERVER, adr, "shutdown")


def userinfo_changed(cl: state.Client) -> None:
    """Takes the name and the rate from a client's new userinfo."""
    # the game may change it
    context.server.game.client_userinfo_changed(state.client_edict(cl), cl.userinfo)

    name = infostring.value_for_key(cl.userinfo, "name")[:NAME_SIZE - 1]
    cl.name = "".join(chr(ord(c) & 127) for c in name)  # without the high bit

    rate = infostring.value_for_key(cl.userinfo, "rate")
    cl.rate = min(max(text.parse_int(rate), 100), 15000) if rate else 5000


def init() -> None:
    """Sets the server up, once at start-up (not for each game)."""
    commands.init_operator_commands()

    get = engine.cvars.get
    info_latch = shared.CVAR_SERVERINFO | shared.CVAR_LATCH
    optimize_sp = get("sv_optimize_sp_loadtime", "31", 0)
    optimize_mp = get("sv_optimize_mp_loadtime", "7", 0)
    rcon_password = get("rcon_password", "", 0)
    get("skill", "1", 0)
    get("singleplayer", "0", info_latch)
    get("deathmatch", "0", info_latch)
    get("coop", "0", info_latch)
    get("dmflags", str(shared.DF_INSTANT_ITEMS), shared.CVAR_SERVERINFO)
    get("fraglimit", "0", shared.CVAR_SERVERINFO)
    get("timelimit", "0", shared.CVAR_SERVERINFO)
    get("cheats", "0", info_latch)
    get("protocol", str(protocol.PROTOCOL_VERSION), shared.CVAR_SERVERINFO | shared.CVAR_NOSET)

    context.server.cvars = context.ServerCvars(
        optimize_sp_loadtime=optimize_sp,
        optimize_mp_loadtime=optimize_mp,
        rcon_password=rcon_password,
        maxclients=get("maxclients", "1", info_latch),
        hostname=get("hostname", "noname", shared.CVAR_SERVERINFO | shared.CVAR_ARCHIVE),
        timeout=get("timeout", "125", 0),
        zombietime=get("zombietime", "2", 0),
        showclamp=get("showclamp", "0", 0),
        paused=get("paused", "0", 0),
        timedemo=get("timedemo", "0", 0),
        enforcetime=get("sv_enforcetime", "0", 0),
        allow_download=get("allow_download", "1", shared.CVAR_ARCHIVE),
        allow_download_players=get("allow_download_players", "0", shared.CVAR_ARCHIVE),
        allow_download_models=get("allow_download_models", "1", shared.CVAR_ARCHIVE),
        allow_download_sounds=get("allow_download_sounds", "1", shared.CVAR_ARCHIVE),
        allow_download_maps=get("allow_download_maps", "1", shared.CVAR_ARCHIVE),
        downloadserver=get("sv_downloadserver", "", 0),
        noreload=get("sv_noreload", "0", 0),
        airaccelerate=get("sv_airaccelerate", "0", shared.CVAR_LATCH),
        public=get("public", "0", 0),
        entfile=get("sv_entfile", "1", shared.CVAR_ARCHIVE),
    )

    engine.net_message.init(protocol.MAX_MSGLEN)


def _final_message(message: str, reconnect: bool) -> None:
    """Sends every client a last message, at once (the server is about to stop)."""
    msg = engine.net_message
    msg.clear()
    msg.write_byte(SVC.PRINT)
    msg.write_byte(shared.PRINT_HIGH)
    msg.write_string(message)
    msg.write_byte((SVC.RECONNECT if reconnect else SVC.DISCONNECT).value)

    # The clients of the server being stopped, not maxclients: that may
    # already be set for the next game (4 for coop after single player).
    # num_client_entities is maxclients * UPDATE_BACKUP * 64 of this server.
    count = sv_init.svs.num_client_entities // (protocol.UPDATE_BACKUP * 64)
    connected = [cl for cl in sv_init.svs.clients[:count]
                 if cl.state >= CS.CONNECTED]
    for _ in range(2):  # twice, against OS buffers that are too small
        for cl in connected:
            netchan.transmit(cl.netchan, msg.data[:msg.cursize])


def clear_baselines() -> None:
    sv_init.sv.baselines = []
    sv_init.sv.numbaselines = 0


def shutdown(finalmsg: str, reconnect: bool) -> None:
    """Stops the server, when a game ends (and before quitting or a fatal error)."""
    if sv_init.svs.clients:
        _final_message(finalmsg, reconnect)

    _master_shutdown()
    game_imports.shutdown_game()

    sv = sv_init.sv
    if sv.demofile:
        filesystem.close_file(sv.demofile)
    sv.configstrings_overflow = []
    clear_baselines()
    sv.clear()
    printing.set_server_state(sv.state.value)

    if sv_init.svs.demofile is not None:
        sv_init.svs.demofile.close()
    sv_init.svs.clear()
