"""The server's side of the game interface (Yamagi's sv_game.c).

``init_game`` builds the table of server functions the game calls (its
``gi``: prints, configstrings, the multicast writers, linking and traces,
sounds, cvars and commands), loads the game with it, and keeps the game's
exports as ``server.game``. The table's field names are the game's
interface and keep their C names.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from __future__ import annotations

from backends.unix import system
from client import cl_screen
from common import clientserver, collision, mathlib, pmove, zone
from common.engine import engine
from common.header import common as common_h
from common.header import shared
from common.sizebuf import SizeBuffer
from game import api
from server import context, sv_init, sv_send, sv_world
from server.header import server as server_h

USHRT_MAX = 65535


def _client_number(ent) -> int | None:
    """The client slot + 1 of a player's edict, or None for other edicts."""
    n = server_h.edict_number(ent)
    return n if 1 <= n <= context.server.maxclients else None


def _format(fmt: str, args: tuple) -> str:
    return (fmt % args) if args else fmt


def unicast(ent, reliable: bool) -> None:
    """Sends the multicast buffer to one client (gi.unicast)."""
    if not ent:
        return
    n = _client_number(ent)
    if n is None:
        return
    client = sv_init.svs.clients[n - 1]
    multicast = sv_init.sv.multicast
    (client.netchan.message if reliable else client.datagram).write(
                   bytes(multicast.data[:multicast.cursize]))
    multicast.clear()


def dprintf(fmt: str, *args) -> None:
    """A debug print to the server console (gi.dprintf)."""
    clientserver.printf(_format(fmt, args))


def cprintf(ent, level: int, fmt: str, *args) -> None:
    """A print to one client, or the console for no edict (gi.cprintf)."""
    n = None
    if ent:
        n = _client_number(ent)
        if n is None:
            clientserver.error(common_h.ERR_DROP, "cprintf to a non-client")
    msg = _format(fmt, args)
    if ent:
        sv_send.client_printf(sv_init.svs.clients[n - 1], level, msg)
    else:
        clientserver.printf(msg)


def centerprintf(ent, fmt: str, *args) -> None:
    """A centre-screen print to one client (gi.centerprintf)."""
    if _client_number(ent) is None:
        return
    sv_init.sv.multicast.write_byte(common_h.SvcOp.CENTERPRINT)
    sv_init.sv.multicast.write_string(_format(fmt, args))
    unicast(ent, True)


def error(fmt: str, *args) -> None:
    """Ends the game with a game error (gi.error)."""
    clientserver.error(common_h.ERR_DROP, "Game Error: %s", _format(fmt, args))


def setmodel(ent, name: str) -> None:
    """Sets an entity's model; a brush model ("*n") also sets its size and links it."""
    if not name:
        clientserver.error(common_h.ERR_DROP, "PF_setmodel: NULL")

    ent.s.modelindex = sv_init.model_index(name)
    if name[0] == "*":
        model = collision.world.inline_model(name)
        mathlib.vector_copy(model.mins, ent.mins)
        mathlib.vector_copy(model.maxs, ent.maxs)
        sv_world.link_edict(ent)


def configstring(index: int, val: str) -> None:
    """Sets a configstring, and sends it to everyone outside of loading."""
    if index < 0 or index >= shared.MAX_CONFIGSTRINGS:
        clientserver.printf("%s: bad index %i\n", "PF_Configstring", index)
        return
    val = val or ""

    # the statusbar program covers several configstrings
    if shared.CS_STATUSBAR <= index < shared.CS_STATUSBAR_END:
        space = shared.statusbar_space(index)
        if len(val) >= space:
            clientserver.printf("%s: statusbar code too big: %d > %d\n",
                                    "PF_Configstring", len(val), space - 1)
            return
    elif len(val) >= shared.MAX_QPATH:
        clientserver.printf("%s; value too big: %d > %d\n",
                                "PF_Configstring", len(val), shared.MAX_QPATH - 1)
        return

    sv_init.sv.configstrings[index] = val

    if sv_init.sv.state != server_h.ServerState.LOADING:
        multicast = sv_init.sv.multicast
        multicast.clear()
        multicast.write_char(common_h.SvcOp.CONFIGSTRING)
        multicast.write_config_string(index, val)
        sv_send.multicast(mathlib.ORIGIN, shared.Multicast.ALL_R)


def _multicast_writer(write):
    """A gi.Write* function: writes its value into the multicast buffer."""
    return lambda value: write(sv_init.sv.multicast, value)


def _in_set(p1, p2, cluster_set) -> bool:
    """Whether p2 is in p1's PVS or PHS, and a door doesn't close it off."""
    leafnum = collision.world.point_leafnum(p1)
    area1 = collision.world.leaf_area(leafnum)
    mask = cluster_set(collision.world.leaf_cluster(leafnum))

    leafnum = collision.world.point_leafnum(p2)
    cluster = collision.world.leaf_cluster(leafnum)
    area2 = collision.world.leaf_area(leafnum)
    if cluster < 0 or not (mask[cluster >> 3] & (1 << (cluster & 7))):
        return False
    return bool(collision.world.areas_connected(area1, area2))


def in_pvs(p1, p2) -> bool:
    """Whether p2 may be visible from p1 (gi.in_pvs)."""
    return _in_set(p1, p2, collision.world.cluster_pvs)


def in_phs(p1, p2) -> bool:
    """Whether p2 may be heard from p1: at most one bounce away (gi.in_phs)."""
    return _in_set(p1, p2, collision.world.cluster_phs)


def start_sound(entity, channel: int, sound_num: int, volume: float, attenuation: float,
                timeofs: float) -> None:
    """A sound from an entity (gi.sound)."""
    if entity:
        sv_send.start_sound(None, entity, channel, sound_num, volume, attenuation, timeofs)


def tag_malloc(size: int, tag: int):
    if size < 0:
        clientserver.error(shared.ERR_FATAL, "%s: size < 0: %i\n", "GI_TagMalloc", size)
        return None
    if tag > USHRT_MAX or tag < 0:
        clientserver.printf("%s: tag outside [0, 65535]: %i\n", "GI_TagMalloc", tag)
        tag = 0
    return zone.memory.malloc(size, tag)


def free_tags(tag: int) -> None:
    if tag > USHRT_MAX or tag <= 0:
        clientserver.printf("%s: tag outside [1, 65535]: %i\n", "GI_FreeTags", tag)
        return
    zone.memory.free_tags(tag)


def shutdown_game() -> None:
    """Shuts the game down (the server stops, or changes game directory)."""
    game = context.server.game
    if game is None:
        return
    game.shutdown()
    system.unload_game()
    context.server.game = None


def _game_imports() -> api.GameImports:
    gi = api.GameImports()
    for name, function in {
        "multicast": sv_send.multicast,
        "unicast": unicast,
        "bprintf": sv_send.broadcast_printf,
        "dprintf": dprintf,
        "cprintf": cprintf,
        "centerprintf": centerprintf,
        "error": error,
        "linkentity": sv_world.link_edict,
        "unlinkentity": sv_world.unlink_edict,
        "box_edicts": sv_world.area_edicts,
        "trace": sv_world.trace,
        "pointcontents": sv_world.point_contents,
        "setmodel": setmodel,
        "in_pvs": in_pvs,
        "in_phs": in_phs,
        "pmove": pmove.pmove,
        "modelindex": sv_init.model_index,
        "soundindex": sv_init.sound_index,
        "imageindex": sv_init.image_index,
        "configstring": configstring,
        "sound": start_sound,
        "positioned_sound": sv_send.start_sound,
        "write_char": _multicast_writer(SizeBuffer.write_char),
        "write_byte": _multicast_writer(SizeBuffer.write_byte),
        "write_short": _multicast_writer(SizeBuffer.write_short),
        "write_long": _multicast_writer(SizeBuffer.write_long),
        "write_float": _multicast_writer(SizeBuffer.write_float),
        "write_string": _multicast_writer(SizeBuffer.write_string),
        "write_position": _multicast_writer(SizeBuffer.write_pos),
        "write_dir": _multicast_writer(SizeBuffer.write_dir),
        "write_angle": _multicast_writer(SizeBuffer.write_angle),
        "tag_malloc": tag_malloc,
        "tag_free": zone.memory.free,
        "free_tags": free_tags,
        "cvar": engine.cvars.get,
        "cvar_set": engine.cvars.set,
        "cvar_forceset": lambda name, value: engine.cvars.set(name, value, force=True),
        "argc": engine.commands.argc,
        "argv": engine.commands.arg,
        "args": lambda: engine.commands.args,
        "add_command_string": engine.commands.add_text,
        "debug_graph": cl_screen.debug_graph,
        "set_area_portal_state": collision.world.set_area_portal_state,
        "areas_connected": collision.world.areas_connected,
    }.items():
        setattr(gi, name, function)
    return gi


def init_game() -> None:
    """Loads the game for a new map (unloading the one before)."""
    if context.server.game is not None:
        shutdown_game()

    clientserver.printf("-------- game initialization -------\n")

    game = context.server.game = system.get_game_api(_game_imports())
    if game.api_version != api.GAME_API_VERSION:
        clientserver.error(common_h.ERR_DROP, "game is version %d, not %d",
                               game.api_version, api.GAME_API_VERSION)
    game.init()

    clientserver.printf("------------------------------------\n\n")
