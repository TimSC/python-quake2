"""Save games: the server's half (Yamagi's sv_save.c).

A save directory (``save/<name>/`` in the game directory) holds:

- ``server.ssv``: a 32 byte comment, the map command, and the latched
  cvars (skill, coop, deathmatch...) as name/value pairs;
- ``game.ssv``: the game's state (written by the game);
- per level visited, ``<map>.sv2`` (the configstrings and the area portal
  state) and ``<map>.sav`` (the level's entities, written by the game).

``current`` is the save of the game being played; ``save`` and ``load``
copy it to and from a named save, and ``save0`` is the autosave.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import glob
import os
import shutil
import time
from typing import TYPE_CHECKING

from quake2.engine import filesystem, printing
from quake2.platform import system
from quake2.server import state
from quake2.shared.game_api import CVAR_LATCH, STAT_HEALTH
from quake2.shared.limits import (
    CS_NAME,
    CS_STATUSBAR,
    CS_STATUSBAR_END,
    LATCH_CVAR_SAVELENGTH,
    MAX_CONFIGSTRINGS,
    MAX_QPATH,
)

if TYPE_CHECKING:
    from quake2.engine.filesystem import EngineFileSystem
    from quake2.server.context import Server

COMMENT_SIZE = 32
CVAR_VALUE_SIZE = 128
CONFIGSTRINGS_SIZE = MAX_CONFIGSTRINGS * MAX_QPATH
AUTOSAVES = ("save0", "current")


def _save_dir(fs: "EngineFileSystem", name: str) -> str:
    return f"{fs.gamedir}/save/{name}"


def _bad_save_name(name: str) -> bool:
    """A name that would leave the save directory.

    Yamagi only prints "Bad savedir." and carries on with the name; here it
    is refused.
    """
    if ".." in name or "/" in name or "\\" in name:
        printing.printf("Bad savedir.\n")
        return True
    return False


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def wipe_savegame(fs: "EngineFileSystem", name: str) -> None:
    """Deletes a save's files."""
    printing.dprintf(f"SV_WipeSaveGame({name})\n")
    directory = _save_dir(fs, name)
    _remove(f"{directory}/server.ssv")
    _remove(f"{directory}/game.ssv")
    for pattern in ("*.sav", "*.sv2"):
        for path in glob.glob(f"{glob.escape(directory)}/{pattern}"):
            _remove(path)


def _copy_file(src: str, dst: str) -> None:
    printing.dprintf(f"CopyFile ({src}, {dst})\n")
    try:
        shutil.copyfile(src, dst)
    except OSError:
        pass  # as the C, a file that can't be opened is skipped


def copy_savegame(fs: "EngineFileSystem", src: str, dst: str) -> None:
    """Replaces save dst with a copy of save src."""
    printing.dprintf(f"SV_CopySaveGame({src}, {dst})\n")
    wipe_savegame(fs, dst)

    src_dir, dst_dir = _save_dir(fs, src), _save_dir(fs, dst)
    fs.create_path(f"{dst_dir}/server.ssv")
    _copy_file(f"{src_dir}/server.ssv", f"{dst_dir}/server.ssv")
    _copy_file(f"{src_dir}/game.ssv", f"{dst_dir}/game.ssv")

    for level in glob.glob(f"{glob.escape(src_dir)}/*.sav"):
        target = f"{dst_dir}/{os.path.basename(level)}"
        _copy_file(level, target)
        _copy_file(level[:-3] + "sv2", target[:-3] + "sv2")  # and its .sv2


def parse_configstrings(data: bytes) -> list[str]:
    """The configstrings from configstrings_blob()'s layout.

    Every slot is NUL terminated, except inside the statusbar program; a
    string that runs on into the following slots is held whole at its first
    index, and the slots it covers are empty.
    """
    data = bytearray(data.ljust(CONFIGSTRINGS_SIZE, b"\0"))
    for i in range(MAX_CONFIGSTRINGS):
        if i < CS_STATUSBAR or i >= CS_STATUSBAR_END - 1:
            data[i * MAX_QPATH + MAX_QPATH - 1] = 0

    strings = [""] * MAX_CONFIGSTRINGS
    i = 0
    while i < MAX_CONFIGSTRINGS:
        start = i * MAX_QPATH
        end = data.index(0, start)
        strings[i] = data[start:end].decode("latin-1")
        i += 1 + (end - start) // MAX_QPATH
    return strings


def save_comment(autosave: bool, levelname: str, now: time.struct_time) -> str:
    """The comment the load menu shows: the time and date, or ENTERING for an autosave."""
    if autosave:
        comment = f"ENTERING {levelname}"
    else:
        # as the C's "%2i:%i%i %2i/%2i  " (struct_time's months count from 1)
        comment = (f"{now.tm_hour:2}:{now.tm_min // 10}{now.tm_min % 10} "
                   f"{now.tm_mon:2}/{now.tm_mday:2}  {levelname}")
    return comment[:COMMENT_SIZE - 1]


def _padded(text: str, size: int) -> bytes:
    return text.encode("latin-1")[:size].ljust(size, b"\0")


def _c_string(data: bytes) -> str:
    return data.split(b"\0", 1)[0].decode("latin-1")


class SaveGames:
    """The server's half of the save games: the level and server state written and read, and the
    savegame and loadgame commands."""

    def __init__(self, server: "Server") -> None:
        self.engine = server.engine
        self.server = server

    def configstrings_blob(self) -> bytes:
        """The configstrings as the C's char[MAX_CONFIGSTRINGS][MAX_QPATH].

        The statusbar program is longer than one slot and runs on into the
        following ones, as in the C's array.
        """
        blob = bytearray(CONFIGSTRINGS_SIZE)
        for i, text in enumerate(self.server.level.configstrings[:MAX_CONFIGSTRINGS]):
            if text:
                data = text.encode("latin-1")
                start = i * MAX_QPATH
                blob[start:start + len(data)] = data
                blob[start + len(data)] = 0
        return bytes(blob)

    def write_level_file(self) -> None:
        """Saves the level being played into the current save (.sv2 and .sav)."""
        printing.dprintf("SV_WriteLevelFile()\n")
        current = _save_dir(self.engine.filesystem, "current")
        name = f"{current}/{self.server.level.name}.sv2"
        f = filesystem.open_regular(name, "wb")
        if f is None:
            printing.printf("Failed to open %s\n", name)
            return
        f.write(self.configstrings_blob())
        self.engine.collision.write_portal_state(f)
        f.close()

        # Yamagi changes the working directory and passes a relative name; the
        # full path does the same
        system.make_dir(current)
        self.server.game.write_level(f"{current}/{self.server.level.name}.sav")

    def read_level_file(self) -> None:
        """Loads the level being entered from the current save."""
        printing.dprintf("SV_ReadLevelFile()\n")
        name = f"save/current/{self.server.level.name}.sv2"
        _, f = self.engine.filesystem.open_file(name, True)
        if not f:
            printing.printf("Failed to open %s\n", name)
            return

        strings = parse_configstrings(self.engine.filesystem.read(CONFIGSTRINGS_SIZE, f))
        self.server.level.configstrings[:MAX_CONFIGSTRINGS] = strings
        self.engine.collision.read_portal_state(f)
        self.engine.filesystem.close_file(f)

        current = _save_dir(self.engine.filesystem, "current")
        self.server.game.read_level(f"{current}/{self.server.level.name}.sav")

    def write_server_file(self, autosave: bool) -> None:
        """Writes server.ssv and the game state into the current save."""
        printing.dprintf("SV_WriteServerFile(%s)\n", "true" if autosave else "false")
        current = _save_dir(self.engine.filesystem, "current")
        name = f"{current}/server.ssv"
        f = filesystem.open_regular(name, "wb")
        if f is None:
            printing.printf("Couldn't write %s\n", name)
            return

        comment = save_comment(autosave, self.server.level.configstrings[CS_NAME],
                               time.localtime())
        f.write(_padded(comment, COMMENT_SIZE))
        f.write(_padded(self.server.persistent.mapcmd[:state.MAX_SAVE_TOKEN_CHARS - 1],
                        state.MAX_SAVE_TOKEN_CHARS))

        # the latched cvars: coop, skill, deathmatch...
        for var in self.engine.cvars.vars:
            if not var.flags & CVAR_LATCH:
                continue
            if (len(var.name) >= LATCH_CVAR_SAVELENGTH - 1
                    or len(var.string) >= CVAR_VALUE_SIZE - 1):
                printing.printf("Cvar too long: %s = %s\n", var.name, var.string)
                continue
            f.write(_padded(var.name, LATCH_CVAR_SAVELENGTH))
            f.write(_padded(var.string, CVAR_VALUE_SIZE))
        f.close()

        system.make_dir(current)
        self.server.game.write_game(f"{current}/game.ssv", autosave)

    def read_server_file(self) -> None:
        """Restarts the server with the current save's cvars, and reads the game state."""
        printing.dprintf("SV_ReadServerFile()\n")
        name = "save/current/server.ssv"
        _, f = self.engine.filesystem.open_file(name, True)
        if not f:
            printing.printf("Couldn't read %s\n", name)
            return

        self.engine.filesystem.read(COMMENT_SIZE, f)
        mapcmd = _c_string(self.engine.filesystem.read(state.MAX_SAVE_TOKEN_CHARS, f))

        # the latched cvars, until the end of the file
        while True:
            data = self.engine.filesystem.read_chunks(1, LATCH_CVAR_SAVELENGTH, f)
            if not data:
                break
            name = _c_string(data)
            value = _c_string(self.engine.filesystem.read(CVAR_VALUE_SIZE, f))
            printing.dprintf("Set %s = %s\n", name, value)
            self.engine.cvars.set(name, value, force=True)
        self.engine.filesystem.close_file(f)

        self.server.maps.new_game()  # a fresh game, with these cvars
        self.server.persistent.mapcmd = mapcmd
        self.server.game.read_game(f"{_save_dir(self.engine.filesystem, 'current')}/game.ssv")

    def loadgame_command(self) -> None:
        """``load <name>``."""
        if self.engine.commands.argc() != 2:
            printing.printf("USAGE: loadgame <directory>\n")
            return

        printing.printf("Loading game...\n")
        name = self.engine.commands.arg(1)
        if _bad_save_name(name):
            return

        path = f"{_save_dir(self.engine.filesystem, name)}/server.ssv"
        if not os.path.exists(path):
            printing.printf("No such savegame: %s\n", path)
            return
        printing.printf("Savegame: %s\n", name)

        copy_savegame(self.engine.filesystem, name, "current")
        self.read_server_file()

        self.server.level.state = state.ServerState.DEAD  # don't save the level being left
        self.server.maps.start_map(False, self.server.persistent.mapcmd, True, name in AUTOSAVES)

    def savegame_command(self) -> None:
        """``save <name>``."""
        if self.server.level.state != state.ServerState.GAME:
            printing.printf("You must be in a game to save.\n")
            return
        if self.engine.commands.argc() != 2:
            printing.printf("USAGE: savegame <directory>\n")
            return
        if self.engine.cvars.value("deathmatch"):
            printing.printf("Can't savegame in a deathmatch\n")
            return
        name = self.engine.commands.arg(1)
        if name == "current":
            printing.printf("Can't save to 'current'\n")
            return
        player = self.server.client_edict(self.server.persistent.clients[0])
        if self.server.maxclients == 1 and player.client.ps.stats[STAT_HEALTH] <= 0:
            printing.printf("\nCan't savegame while dead!\n")
            return
        if _bad_save_name(name):
            return

        printing.printf("Saving game...\n")
        # the level, with all the client edicts: when it is loaded they are
        # shells waiting for their clients
        self.write_level_file()
        self.write_server_file(False)
        copy_savegame(self.engine.filesystem, "current", name)
        printing.printf("Done.\n")
