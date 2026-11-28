"""The interface between the server and the game (Yamagi's game.h):
``GameImports``, the server's functions the game calls, and ``GameExports``,
the game's entry points and its entities.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

GAME_API_VERSION = 3


@dataclass(slots=True)
class GameImports:
    """The server's functions the game calls (Yamagi's game_import_t, filled by
    server.sv_game). They keep the C API's names while the game's modules are in
    the C's style."""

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
    inPVS: Callable[..., bool] | None = None  # noqa: N815
    inPHS: Callable[..., bool] | None = None  # noqa: N815
    SetAreaPortalState: Callable[[int, bool], None] | None = None  # noqa: N815
    AreasConnected: Callable[[int, int], bool] | None = None  # noqa: N815
    # an entity isn't sent or collided with until it's linked; relinked
    # whenever its size, position or solidity changes
    linkentity: Callable[..., None] | None = None
    unlinkentity: Callable[..., None] | None = None  # before freeing an entity
    BoxEdicts: Callable[..., Any] | None = None  # noqa: N815
    Pmove: Callable[..., None] | None = None  # noqa: N815  # shared with the client's prediction
    # messages to the clients
    multicast: Callable[..., None] | None = None
    unicast: Callable[..., None] | None = None
    WriteChar: Callable[[int], None] | None = None  # noqa: N815
    WriteByte: Callable[[int], None] | None = None  # noqa: N815
    WriteShort: Callable[[int], None] | None = None  # noqa: N815
    WriteLong: Callable[[int], None] | None = None  # noqa: N815
    WriteFloat: Callable[[float], None] | None = None  # noqa: N815
    WriteString: Callable[[str], None] | None = None  # noqa: N815
    WritePosition: Callable[..., None] | None = None  # noqa: N815
    WriteDir: Callable[..., None] | None = None  # noqa: N815  # one byte, very coarse
    WriteAngle: Callable[[float], None] | None = None  # noqa: N815
    # the memory tags
    TagMalloc: Callable[..., Any] | None = None  # noqa: N815
    TagFree: Callable[..., None] | None = None  # noqa: N815
    FreeTags: Callable[[int], None] | None = None  # noqa: N815
    # cvars
    cvar: Callable[..., Any] | None = None
    cvar_set: Callable[..., Any] | None = None
    cvar_forceset: Callable[..., Any] | None = None
    # the arguments of ClientCommand and ServerCommand
    argc: Callable[[], int] | None = None
    argv: Callable[[int], str] | None = None
    args: Callable[[], str] | None = None  # every argument after the command
    # commands for the server's console, as if typed (map changes)
    AddCommandString: Callable[[str], None] | None = None  # noqa: N815
    DebugGraph: Callable[[float, int], None] | None = None  # noqa: N815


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
