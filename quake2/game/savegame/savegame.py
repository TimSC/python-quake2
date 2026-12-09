"""The save games (Yamagi's savegame.c): the game (the players' persistent
state) and each level (its locals and entities), and the game's start-up
(its cvars and its entities and clients).

Yamagi's format, after Knightmare's: a struct is written as its bytes (the
x86_64 layout of the C's, game/savegame/layout.py, pointers as 0), each
pointer field (tables/*fields.py) given as a length or an index in its
place, then the strings, functions and monster moves those lengths count, by
name. A load finds the functions and moves by those names
(tables/names.py), so saves survive changes to the code, but not to the
tables (SAVEGAMEVER is bumped then), nor between operating systems or
architectures.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import platform
import struct
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any, BinaryIO

import numpy as np

from quake2.game import commands, edict, items
from quake2.game.edict import GameClient
from quake2.game.player import client as p_client
from quake2.game.savegame import layout
from quake2.game.savegame.tables import fields, functions, names
from quake2.game.savegame.tables.fields import FFL_NOSPAWN, FieldType
from quake2.game.state import BODY_QUEUE_SIZE, GAMEVERSION, TAG_GAME, TAG_LEVEL
from quake2.shared import build
from quake2.shared.game_api import (
    CVAR_ARCHIVE,
    CVAR_LATCH,
    CVAR_NOSET,
    CVAR_SERVERINFO,
    CVAR_USERINFO,
)
from quake2.shared.infostring import MAX_INFO_STRING
from quake2.shared.limits import MAX_ITEMS, MAX_QPATH
from quake2.shared.text import caseless_equal

if TYPE_CHECKING:
    from quake2.game.main import Game

# bumped whenever the tables change: older saves are refused
SAVEGAMEVER = "YQ2-5"
VERSIONS = {"YQ2-1": 1, "YQ2-2": 2, "YQ2-3": 3, "YQ2-4": 4, "YQ2-5": 5}
# YQ2-1 saves named the system and architecture the old way
OSTYPE_1 = {"Darwin": "MacOS X", "FreeBSD": "FreeBSD", "OpenBSD": "OpenBSD", "Linux": "Linux",
            "Windows": "Windows"}.get(platform.system(), "Unknown")
ARCH_1 = {"i386": "i386", "i686": "i386", "x86_64": "amd64", "AMD64": "amd64",
          "sparc64": "sparc64", "ia64": "ia64"}.get(platform.machine(), "unknown")
HEADER = "savegameHeader_t"
HEADER_FIELDS = ("ver", "game", "os", "arch")
HEADER_FIELD_SIZE = 32
NAME_SIZE = 128  # the C's buffers for a function's or move's name
HELP_SIZE = 512
NETNAME_SIZE = 16
# the fields kept in the struct's own bytes
IN_PLACE = (FieldType.INT, FieldType.FLOAT, FieldType.ANGLEHACK, FieldType.VECTOR,
            FieldType.IGNORE)
# the bits of each integer kind, as layout.py names them (the C's widths)
INT_BITS = {"i": 32, "I": 32, "h": 16, "H": 16, "b": 8, "B": 8, "c": 8}


@dataclass(slots=True, frozen=True)
class StructDef:
    """A struct to save: its pointer fields, the function lists of its
    function fields (by their path), and its layout's name."""

    fields: list[Any]
    function_lists: dict[str, Any]
    layout: str


# the layouts are the C structs' (layout.py), which the save files follow
ENTITY = StructDef(fields.ENTITY, functions.FUNCTIONS, "edict_s")
LEVEL = StructDef(fields.LEVEL, {}, "level_locals_t")
CLIENT = StructDef(fields.CLIENT, {}, "gclient_s")
GAME = StructDef([], {}, "game_locals_t")

# the game's cvars: the module attribute, the name, the default and the
# flags, in the C's order
LATCHED_INFO = CVAR_SERVERINFO | CVAR_LATCH
CVARS = (
    ("gun_x", "gun_x", "0", 0),
    ("gun_y", "gun_y", "0", 0),
    ("gun_z", "gun_z", "0", 0),
    # the port's, and Q2RTX's in this fork: 0 holds the gun still, for comparing
    # screenshots; honoured only where cheats are allowed
    ("g_gun_bob", "g_gun_bob", "1", 0),
    # 0 holds a ready weapon on its first idle frame, as g_gun_bob
    ("g_gun_idle", "g_gun_idle", "1", 0),
    ("sv_rollspeed", "sv_rollspeed", "200", 0),
    ("sv_rollangle", "sv_rollangle", "2", 0),
    ("sv_maxvelocity", "sv_maxvelocity", "2000", 0),
    ("sv_gravity", "sv_gravity", "800", 0),
    ("dedicated", "dedicated", "0", CVAR_NOSET),
    ("sv_cheats", "cheats", "0", LATCHED_INFO),
    (None, "gamename", GAMEVERSION, LATCHED_INFO),
    (None, "gamedate", build.BUILD_DATE, LATCHED_INFO),
    ("maxclients", "maxclients", "4", LATCHED_INFO),
    ("maxspectators", "maxspectators", "4", CVAR_SERVERINFO),
    ("deathmatch", "deathmatch", "0", CVAR_LATCH),
    ("coop", "coop", "0", CVAR_LATCH),
    ("coop_pickup_weapons", "coop_pickup_weapons", "1", CVAR_ARCHIVE),
    ("coop_elevator_delay", "coop_elevator_delay", "1.0", CVAR_ARCHIVE),
    ("skill", "skill", "1", CVAR_LATCH),
    ("maxentities", "maxentities", "1024", CVAR_LATCH),
    ("g_footsteps", "g_footsteps", "1", CVAR_ARCHIVE),
    ("g_monsterfootsteps", "g_monsterfootsteps", "0", CVAR_ARCHIVE),
    ("g_fix_triggered", "g_fix_triggered", "0", 0),
    ("g_commanderbody_nogod", "g_commanderbody_nogod", "0", CVAR_ARCHIVE),
    ("dmflags", "dmflags", "0", CVAR_SERVERINFO),
    ("fraglimit", "fraglimit", "0", CVAR_SERVERINFO),
    ("timelimit", "timelimit", "0", CVAR_SERVERINFO),
    ("password", "password", "", CVAR_USERINFO),
    ("spectator_password", "spectator_password", "", CVAR_USERINFO),
    ("needpass", "needpass", "0", CVAR_SERVERINFO),
    ("filterban", "filterban", "1", 0),
    ("g_select_empty", "g_select_empty", "0", CVAR_ARCHIVE),
    ("run_pitch", "run_pitch", "0.002", 0),
    ("run_roll", "run_roll", "0.005", 0),
    ("bob_up", "bob_up", "0.005", 0),
    ("bob_pitch", "bob_pitch", "0.002", 0),
    ("bob_roll", "bob_roll", "0.002", 0),
    ("flood_msgs", "flood_msgs", "4", 0),
    ("flood_persecond", "flood_persecond", "4", 0),
    ("flood_waitdelay", "flood_waitdelay", "10", 0),
    ("sv_maplist", "sv_maplist", "", 0),
    ("aimfix", "aimfix", "0", CVAR_ARCHIVE),
    ("g_machinegun_norecoil", "g_machinegun_norecoil", "0", CVAR_ARCHIVE),
    ("g_quick_weap", "g_quick_weap", "1", CVAR_ARCHIVE),
    ("g_swap_speed", "g_swap_speed", "1", CVAR_ARCHIVE),
)


def _error(game: "Game", text: str, *args: Any) -> None:
    game.gi.error(text, *args)


def _read(game: "Game", f: BinaryIO, n: int) -> bytes:
    data = f.read(n)
    if len(data) != n:
        _error(game, "Error reading %i bytes from save file", n)
    return data


def _write(game: "Game", f: BinaryIO, data: bytes | bytearray) -> None:
    try:
        f.write(bytes(data))
    except OSError:
        _error(game, "Error writing %i bytes to save file", len(data))


def _read_int(game: "Game", f: BinaryIO) -> int:
    return struct.unpack("<i", _read(game, f, 4))[0]


def _write_int(game: "Game", f: BinaryIO, value: int) -> None:
    _write(game, f, struct.pack("<i", value))


def _open(game: "Game", filename: str, mode: str, caller: str) -> BinaryIO | None:
    try:
        return open(filename, mode)
    except OSError:
        _error(game, "%s: Couldn't open %s", caller, filename)
        return None


def find_spawntemp_field(key: str) -> Any:
    """A map key that's a spawn temporary (game.spawn_temp), or None."""
    return next((f for f in fields.SPAWN_TEMP if caseless_equal(f.name, key)), None)


def find_spawn_field(key: str) -> Any:
    """A map key that's an entity's field, or None."""
    return next((f for f in fields.ENTITY
                 if not f.flags & FFL_NOSPAWN and caseless_equal(f.name, key)),
                None)


def _init_allocations(game: "Game") -> None:
    # the entities and clients, as many as the cvars say (at least one
    # player, and the world)
    num_clients = int(game.maxclients.value)
    num_edicts = int(game.maxentities.value)
    gi = game.gi
    if num_clients < 1:
        num_clients = 1
        gi.cvar_forceset("maxclients", "1")
    if num_edicts < num_clients + 1:
        num_edicts = num_clients + 1
        gi.cvar_forceset("maxentities", f"{num_clients + 1}")
    game.edicts = [edict.Edict() for _ in range(num_edicts)]
    game.persistent.maxentities = num_edicts
    game.exports.edicts = game.edicts
    game.exports.num_edicts = num_clients + 1
    game.exports.max_edicts = num_edicts
    game.persistent.clients = [edict.GameClient() for _ in range(num_clients)]
    game.persistent.maxclients = num_clients


def init_game(game: "Game") -> None:
    """The game starts (a new game, or a load): the cvars, and a new game's
    state."""
    gi = game.gi
    gi.dprintf("Game is starting up.\n")
    gi.dprintf("Game is %s built on %s.\n", GAMEVERSION, build.BUILD_DATE)
    for attribute, name, default, flags in CVARS:
        cvar = gi.cvar(name, default, flags)
        if attribute:
            setattr(game, attribute, cvar)
    game.persistent.__init__()
    if len(game.items.table) > MAX_ITEMS:
        gi.error("Defined items more than %d\n", MAX_ITEMS)
    game.items.reset()
    _init_allocations(game)


# the names of the functions and moves

_by_name: dict[str, Any] | None = None  # a saved name to its function or move
_names_by_list: dict[int, dict[int, str]] = {}  # a list's objects to their first names


def _objects() -> dict[str, Any]:
    global _by_name
    if _by_name is None:
        _by_name = names.resolve()
    return _by_name


def _name_of(obj: Any, saved_names: Any) -> str | None:
    # an object's saved name, the first of the list that's it
    found = _names_by_list.get(id(saved_names))
    if found is None:
        objects = _objects()
        found = {}
        for name in saved_names:
            found.setdefault(id(objects.get(name)), name)
        _names_by_list[id(saved_names)] = found
    return found.get(id(obj))


def _function_list(path: str, sd: StructDef) -> Any:
    # a field's list of names: (its label, the names)
    return sd.function_lists.get(path)


def _function_name(fn: Any, function_list: Any) -> str | None:
    return _name_of(fn, function_list[1]) if fn and function_list else None


def _function_length(game: "Game", fn: Any, function_list: Any) -> int:
    if not fn:
        return 0
    name = _function_name(fn, function_list)
    if not name:
        game.gi.dprintf("%s: function at address %s not found in %s\n", "GetFuncLength",
                        getattr(fn, "__name__", fn),
                        function_list[0] if function_list else "unknown list")
        return 0
    return len(name) + 1


def _move_length(game: "Game", move: Any) -> int:
    if not move:
        return 0
    name = _name_of(move, functions.MOVES)
    if not name:
        game.gi.dprintf("%s: mmove at address %s not found\n", "GetMmoveLength", move)
        return 0
    return len(name) + 1


# the structs' bytes

_missing: set[tuple[str, str]] = set()  # the members the port's structs lack, said once


def _path_get(obj: Any, path: str) -> Any:
    for part in path.split("."):
        obj = getattr(obj, part)
    return obj


def _path_set(obj: Any, path: str, value: Any) -> None:
    parts = path.split(".")
    for part in parts[:-1]:
        obj = getattr(obj, part)
    setattr(obj, parts[-1], value)


def _field_offset(name: str, path: str) -> int:
    offset = 0
    for part in path.split("."):
        for member, member_offset, _, _, sub in layout.LAYOUT[name]["members"]:
            if member == part:
                offset += member_offset
                name = sub
                break
        else:
            raise KeyError(f"{name} has no member {part}")
    return offset


def _scalar(value: Any, kind: str) -> int | float:
    if isinstance(value, Enum):
        value = value.value
    if kind in "fd":
        return float(value) if value is not None else 0.0
    value = int(value) if value is not None else 0
    # the C stores the bits: wrapped to the member's width (FL_RESPAWN in an
    # int, say)
    bits = INT_BITS[kind]
    value &= (1 << bits) - 1
    if kind in "ihb" and value >= 1 << (bits - 1):
        value -= 1 << bits
    return value


def _pack(game: "Game", obj: Any, name: str, buf: bytearray, base: int) -> None:
    for member, offset, kind, count, sub in layout.LAYOUT[name]["members"]:
        if kind == "ptr":
            continue  # left 0
        if not hasattr(obj, member):
            if (name, member) not in _missing:
                _missing.add((name, member))
                game.gi.dprintf("savegame: the port's %s has no %s\n", name, member)
            continue
        value = getattr(obj, member)
        at = base + offset
        if kind == "struct":
            size = layout.LAYOUT[sub]["size"]
            if count == 1:
                _pack(game, value, sub, buf, at)
            else:
                for i in range(count):
                    _pack(game, value[i], sub, buf, at + i * size)
        elif kind == "c":
            if value is None:
                value = ""
            raw = value.encode("latin-1", "replace") if isinstance(value, str) else bytes(value)
            raw = raw[:count]
            buf[at:at + len(raw)] = raw
        elif count == 1:
            struct.pack_into("<" + kind, buf, at, _scalar(value, kind))
        else:
            values = [_scalar(x, kind) for x in value][:count]
            values += [0] * (count - len(values))
            struct.pack_into(f"<{count}{kind}", buf, at, *values)


def _unpack(data: bytes, obj: Any, name: str, base: int) -> None:
    for member, offset, kind, count, sub in layout.LAYOUT[name]["members"]:
        if kind == "ptr":
            continue  # the field tables restore these
        at = base + offset
        have = getattr(obj, member, None)
        if kind == "struct":
            size = layout.LAYOUT[sub]["size"]
            if have is None:
                continue
            if count == 1:
                _unpack(data, have, sub, at)
            else:
                for i in range(count):
                    _unpack(data, have[i], sub, at + i * size)
        elif kind == "c":
            raw = bytes(data[at:at + count])
            setattr(obj, member, raw.split(b"\0", 1)[0].decode("latin-1"))
        elif count == 1:
            value = struct.unpack_from("<" + kind, data, at)[0]
            if isinstance(have, bool):
                value = bool(value)
            elif isinstance(have, Enum):
                value = type(have)(value)
            setattr(obj, member, value)
        else:
            values = struct.unpack_from(f"<{count}{kind}", data, at)
            if isinstance(have, np.ndarray):
                have[:len(values)] = values
            elif isinstance(have, list):
                have[:] = list(values)[:len(have)] + have[len(values):]
            else:
                setattr(obj, member, np.array(values, dtype=np.float32) if kind in "fd"
                        else list(values))


def _copy(game: "Game", obj: Any, name: str) -> bytearray:
    # the struct's bytes, its pointers 0 (the C's temp = *obj)
    temp = bytearray(layout.LAYOUT[name]["size"])
    _pack(game, obj, name, temp, 0)
    return temp


def _set_int(temp: bytearray, name: str, path: str, value: int) -> None:
    struct.pack_into("<i", temp, _field_offset(name, path), int(value))


# writing

def _field_in_place(game: "Game", field: Any, obj: Any, temp: bytearray, sd: StructDef) -> None:
    # a pointer field's length or index, in the struct's bytes
    if field.type in IN_PLACE:
        return
    value = _path_get(obj, field.path)
    if field.type == FieldType.LSTRING:
        number = len(value.encode("latin-1", "replace")) + 1 if value else 0
    elif field.type == FieldType.EDICT:
        number = -1 if value is None else game.edicts.index(value)
    elif field.type == FieldType.ITEM:
        number = -1 if value is None else game.items.index(value)
    elif field.type == FieldType.FUNCTION:
        number = _function_length(game, value, _function_list(field.path, sd))
    elif field.type == FieldType.MMOVE:
        number = _move_length(game, value)
    else:
        _error(game, "%s: unknown field type", "WriteField1")
        return
    struct.pack_into("<i", temp, _field_offset(sd.layout, field.path), number)


def _field_after(game: "Game", f: BinaryIO, field: Any, obj: Any, sd: StructDef) -> None:
    # what a pointer field's length counts: a string, a function's name or
    # a move's
    if field.type == FieldType.LSTRING:
        value = _path_get(obj, field.path)
        if value:
            _write(game, f, value.encode("latin-1", "replace") + b"\0")
    elif field.type == FieldType.FUNCTION:
        name = _function_name(_path_get(obj, field.path), _function_list(field.path, sd))
        if name:
            _write(game, f, name.encode("latin-1") + b"\0")
    elif field.type == FieldType.MMOVE:
        move = _path_get(obj, field.path)
        name = _name_of(move, functions.MOVES) if move else None
        if name:
            _write(game, f, name.encode("latin-1") + b"\0")


def _write_struct(game: "Game", f: BinaryIO, obj: Any, temp: bytearray, sd: StructDef) -> None:
    for field in sd.fields:
        _field_in_place(game, field, obj, temp, sd)
    _write(game, f, temp[:layout.LAYOUT[sd.layout]["size"]])
    for field in sd.fields:
        _field_after(game, f, field, obj, sd)


# reading

def _read_name(game: "Game", f: BinaryIO, length: int, size: int) -> str:
    # a function's or move's name, into the C's buffer of size bytes
    if not length:
        return ""
    if length < 0:
        _error(game, "%s: string length < 0", "ReadStringToBuf")
        return ""
    if length >= size:
        _error(game, "%s: string is too long for buffer: %i > %i ", "ReadStringToBuf", length,
               size)
        return ""
    return _read(game, f, length).split(b"\0", 1)[0].decode("latin-1")


def _read_string(game: "Game", f: BinaryIO, length: int) -> str | None:
    if not length:
        return None
    if length < 0:
        _error(game, "%s: string length < 0", "ReadString")
        return None
    return _read(game, f, length).split(b"\0", 1)[0].decode("latin-1")


def _read_function(game: "Game", f: BinaryIO, length: int, function_list: Any) -> Any:
    if not length:
        return None
    name = _read_name(game, f, length, NAME_SIZE)
    fn = _objects().get(name) if function_list and name in function_list[1] else None
    if not fn:
        game.gi.dprintf("%s: function %s not found in %s\n", "ReadFunction", name,
                        function_list[0] if function_list else "unknown list")
    return fn


def _read_move(game: "Game", f: BinaryIO, length: int) -> Any:
    if not length:
        return None
    name = _read_name(game, f, length, NAME_SIZE)
    move = _objects().get(name) if name in functions.MOVES else None
    if not move:
        game.gi.dprintf("%s: mmove %s not found\n", "ReadMmove", name)
    return move


def _read_field(game: "Game", f: BinaryIO, field: Any, obj: Any, data: bytes,
                sd: StructDef) -> None:
    if field.type in IN_PLACE:
        return
    number = struct.unpack_from("<i", data, _field_offset(sd.layout, field.path))[0]
    if field.type == FieldType.LSTRING:
        value = _read_string(game, f, number)
    elif field.type == FieldType.EDICT:
        value = None if number < 0 or number >= game.persistent.maxentities else (
            game.edicts[number])
    elif field.type == FieldType.ITEM:
        value = items.get_item_by_index(game, number)
    elif field.type == FieldType.FUNCTION:
        value = _read_function(game, f, number, _function_list(field.path, sd))
    elif field.type == FieldType.MMOVE:
        value = _read_move(game, f, number)
    else:
        _error(game, "%s: unknown field type", "ReadField")
        return
    _path_set(obj, field.path, value)


def _read_struct(game: "Game", f: BinaryIO, obj: Any, sd: StructDef, save_ver: int) -> None:
    data = _read(game, f, layout.LAYOUT[sd.layout]["size"])
    _unpack(data, obj, sd.layout, 0)
    for field in sd.fields:
        if field.save_ver <= save_ver:
            _read_field(game, f, field, obj, data, sd)


# the game

def _write_header(game: "Game", f: BinaryIO) -> None:
    header = bytearray(layout.LAYOUT[HEADER]["size"])
    values = (SAVEGAMEVER, GAMEVERSION, build.YQ2OSTYPE, build.YQ2ARCH)
    for name, value in zip(HEADER_FIELDS, values, strict=True):
        offset = _field_offset(HEADER, name)
        # as the C's Q_strlcpy(..., sizeof - 1)
        raw = value.encode("latin-1")[:HEADER_FIELD_SIZE - 2]
        header[offset:offset + len(raw)] = raw
    _write(game, f, header)


def _read_header(game: "Game", f: BinaryIO) -> dict[str, str]:
    data = _read(game, f, layout.LAYOUT[HEADER]["size"])
    header = {}
    for name in HEADER_FIELDS:
        offset = _field_offset(HEADER, name)
        raw = data[offset:offset + HEADER_FIELD_SIZE - 1]
        header[name] = raw.split(b"\0", 1)[0].decode("latin-1")
    return header


def _incompatibility(header: dict[str, str], save_ver: int) -> str | None:
    if save_ver == 0:
        return "Savegame from an incompatible version."
    # YQ2-1 named the system and architecture the old way (the C's _WIN32
    # case isn't ported)
    os_type, arch = (OSTYPE_1, ARCH_1) if save_ver == 1 else (build.YQ2OSTYPE,
                                                              build.YQ2ARCH)
    if header["game"] != GAMEVERSION:
        return "Savegame from another game.so."
    if header["os"] != os_type:
        return "Savegame from another os."
    if header["arch"] != arch:
        return "Savegame from another architecture."
    return None


def _write_client(game: "Game", f: BinaryIO, client: GameClient) -> None:
    _write_struct(game, f, client, _copy(game, client, CLIENT.layout), CLIENT)


def _sanitize_client(game: "Game", client: GameClient) -> None:
    for pers in (client.pers, client.resp.coop_respawn):
        pers.userinfo = pers.userinfo[:MAX_INFO_STRING - 1]
        pers.netname = pers.netname[:NETNAME_SIZE - 1]
    commands.validate_selected_item(game, client)
    client.ammo_index = items.weapon_ammo_index(game, client.pers.weapon)
    client.flood_whenhead = 0


def _read_client(game: "Game", f: BinaryIO, client: GameClient, save_ver: int) -> None:
    _read_struct(game, f, client, CLIENT, save_ver)
    _sanitize_client(game, client)
    if save_ver < 3:
        p_client.init_client_resp(game, client)


def write_game(game: "Game", filename: str, autosave: bool) -> None:
    """The game: what lasts from level to level, and each player's
    persistent state (a save, or an autosave on a new level)."""
    if not autosave:
        p_client.save_client_data(game)
    f = _open(game, filename, "wb", "WriteGame")
    if f is None:
        return
    with f:
        _write_header(game, f)
        # the counts and the clients are set at the load
        temp = _copy(game, game.persistent, GAME.layout)
        for path, value in (("autosaved", autosave), ("maxclients", 0), ("maxentities", 0),
                            ("num_items", 0)):
            _set_int(temp, GAME.layout, path, value)
        _write_struct(game, f, game.persistent, temp, GAME)
        for client in game.persistent.clients[:game.persistent.maxclients]:
            _write_client(game, f, client)


def _sanitize_game(game: "Game") -> None:
    persistent = game.persistent
    # init_allocations sets these
    persistent.clients = None
    persistent.maxclients = 0
    persistent.maxentities = 0
    persistent.helpmessage1 = persistent.helpmessage1[:HELP_SIZE - 1]
    persistent.helpmessage2 = persistent.helpmessage2[:HELP_SIZE - 1]
    persistent.spawnpoint = persistent.spawnpoint[:HELP_SIZE - 1]
    persistent.num_items = 0  # not used: for safety


def read_game(game: "Game", filename: str) -> None:
    game.gi.free_tags(TAG_GAME)
    f = _open(game, filename, "rb", "ReadGame")
    if f is None:
        return
    with f:
        header = _read_header(game, f)
        save_ver = VERSIONS.get(header["ver"], 0)
        problem = _incompatibility(header, save_ver)
        if problem:
            _error(game, "%s", problem)
            return
        _read_struct(game, f, game.persistent, GAME, save_ver)
        _sanitize_game(game)
        _init_allocations(game)
        for client in game.persistent.clients[:game.persistent.maxclients]:
            _read_client(game, f, client, save_ver)


# the level

def write_level(game: "Game", filename: str) -> None:
    """The level: its locals and every entity in use, each after its number;
    -1 ends it."""
    f = _open(game, filename, "wb", "WriteLevel")
    if f is None:
        return
    with f:
        _write_int(game, f, layout.LAYOUT[ENTITY.layout]["size"])  # to check at the load
        _write_struct(game, f, game.level, _copy(game, game.level, LEVEL.layout), LEVEL)
        for i, ent in enumerate(game.edicts[:game.exports.num_edicts]):
            if ent.inuse:
                _write_int(game, f, i)
                _write_struct(game, f, ent, _copy(game, ent, ENTITY.layout), ENTITY)
        _write_int(game, f, -1)


def _sanitize_level(game: "Game") -> None:
    level = game.level
    level.level_name = level.level_name[:MAX_QPATH - 1]
    level.mapname = level.mapname[:MAX_QPATH - 1]
    level.nextmap = level.nextmap[:MAX_QPATH - 1]
    level.pic_health = game.gi.imageindex("i_health")
    level.body_que %= BODY_QUEUE_SIZE


def read_level(game: "Game", filename: str) -> None:
    """A level back, over the one its map spawned; no client is connected
    yet."""
    f = _open(game, filename, "rb", "ReadLevel")
    if f is None:
        return
    gi = game.gi
    with f:
        gi.free_tags(TAG_LEVEL)
        for ent in game.edicts:
            ent.clear()
        game.exports.num_edicts = int(game.maxclients.value) + 1
        if _read_int(game, f) != layout.LAYOUT[ENTITY.layout]["size"]:
            _error(game, "%s: mismatched edict size", "ReadLevel")
            return
        _read_struct(game, f, game.level, LEVEL, 0)
        _sanitize_level(game)

        while True:
            number = _read_int(game, f)
            if number < -1 or number >= game.persistent.maxentities:
                _error(game, "%s: entnum out of bounds: %d", "ReadLevel", number)
            if number == -1:
                break
            if number >= game.exports.num_edicts:
                game.exports.num_edicts = number + 1
            ent = game.edicts[number]
            _read_struct(game, f, ent, ENTITY, 0)
            ent.client = None
            ent.inuse = True
            ent.s.number = number
            if not ent.classname:
                ent.classname = "noclass"
            # the server links it into the world again
            ent.area.__init__()
            gi.linkentity(ent)

    # the clients aren't connected yet
    for i in range(int(game.maxclients.value)):
        ent = game.edicts[i + 1]
        ent.client = game.persistent.clients[i]
        ent.client.pers.connected = False
    # the cross-level triggers fire
    for ent in game.edicts[:game.exports.num_edicts]:
        if ent.inuse and ent.classname == "target_crosslevel_target":
            ent.nextthink = game.level.time + ent.delay
