"""The interface between the server and the game (Yamagi's game.h):
``GameImports``, the server's functions the game calls, and ``GameExports``,
the game's entry points and its entities.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

GAME_API_VERSION = 3

# the protocol's bytes the game writes into messages
SVC_MUZZLEFLASH = 1
SVC_MUZZLEFLASH2 = 2
SVC_TEMP_ENTITY = 3
SVC_LAYOUT = 4
SVC_INVENTORY = 5
SVC_STUFFTEXT = 11


@dataclass(slots=True)
class GameImports:
    """The server's functions the game calls (Yamagi's game_import_t, filled by
    server.sv_game), with PEP 8 names (``write_byte`` for WriteByte, ...)."""

    # messages
    bprintf: Callable[..., None] | None = None
    dprintf: Callable[..., None] | None = None
    cprintf: Callable[..., None] | None = None
    centerprintf: Callable[..., None] | None = None
    sound: Callable[..., None] | None = None
    positioned_sound: Callable[..., None] | None = None
    # the configstrings: the index strings, the lightstyles, the sky, the
    # CD track; all sent to each client on connecting, and changes to all
    configstring: Callable[[int, str], None] | None = None
    error: Callable[..., None] | None = None
    # making configstrings
    modelindex: Callable[[str], int] | None = None
    soundindex: Callable[[str], int] | None = None
    imageindex: Callable[[str], int] | None = None
    setmodel: Callable[..., None] | None = None
    # collision
    trace: Callable[..., Any] | None = None
    pointcontents: Callable[..., int] | None = None
    in_pvs: Callable[..., bool] | None = None
    in_phs: Callable[..., bool] | None = None
    set_area_portal_state: Callable[[int, bool], None] | None = None
    areas_connected: Callable[[int, int], bool] | None = None
    # an entity isn't sent or collided with until it's linked; relinked
    # whenever its size, position or solidity changes
    linkentity: Callable[..., None] | None = None
    unlinkentity: Callable[..., None] | None = None  # before freeing an entity
    box_edicts: Callable[..., Any] | None = None
    pmove: Callable[..., None] | None = None  # shared with the client's prediction
    # messages to the clients
    multicast: Callable[..., None] | None = None
    unicast: Callable[..., None] | None = None
    write_char: Callable[[int], None] | None = None
    write_byte: Callable[[int], None] | None = None
    write_short: Callable[[int], None] | None = None
    write_long: Callable[[int], None] | None = None
    write_float: Callable[[float], None] | None = None
    write_string: Callable[[str], None] | None = None
    write_position: Callable[..., None] | None = None
    write_dir: Callable[..., None] | None = None  # one byte, very coarse
    write_angle: Callable[[float], None] | None = None
    # the memory tags
    tag_malloc: Callable[..., Any] | None = None
    tag_free: Callable[..., None] | None = None
    free_tags: Callable[[int], None] | None = None
    # cvars
    cvar: Callable[..., Any] | None = None
    cvar_set: Callable[..., Any] | None = None
    cvar_forceset: Callable[..., Any] | None = None
    # the arguments of ClientCommand and ServerCommand
    argc: Callable[[], int] | None = None
    argv: Callable[[int], str] | None = None
    args: Callable[[], str] | None = None  # every argument after the command
    # commands for the server's console, as if typed (map changes)
    add_command_string: Callable[[str], None] | None = None
    debug_graph: Callable[[float, int], None] | None = None


@dataclass(slots=True)
class GameExports:
    """What the game gives the server (Yamagi's game_export_t, made by
    game.g_main.get_game_api)."""

    api_version: int = 0
    # once per game, not per level: the persistent data is made here
    init: Callable[[], None] | None = None
    shutdown: Callable[[], None] | None = None
    spawn_entities: Callable[[str, str, str], None] | None = None  # each level
    # the state across levels and the players: written as a level is
    # left, read by loadgame
    write_game: Callable[[str, bool], None] | None = None
    read_game: Callable[[str], None] | None = None
    # the level, read after spawn_entities has set up the map's defaults
    write_level: Callable[[str], None] | None = None
    read_level: Callable[[str], None] | None = None
    # whether the client may join, and its userinfo (with rejmsg when not)
    client_connect: Callable[..., tuple[bool, str]] | None = None
    client_begin: Callable[..., None] | None = None
    client_userinfo_changed: Callable[..., None] | None = None
    client_disconnect: Callable[..., None] | None = None
    client_command: Callable[..., None] | None = None
    client_think: Callable[..., None] | None = None
    run_frame: Callable[[], None] | None = None
    # "sv <command>" on the server's console; it reads gi.argc and gi.argv
    server_command: Callable[[], None] | None = None
    # the game's entities, shared with the server: fixed in size by init
    edicts: Any = None
    edict_size: int = 0
    num_edicts: int = 0  # in use, up to max_edicts
    max_edicts: int = 0
