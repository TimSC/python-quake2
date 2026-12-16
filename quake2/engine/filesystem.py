"""The engine's virtual file system (Yamagi's common/filesystem.c): the raw
paths (the home, binary, data and CD directories), the search path built from
them (each game directory and its .pak, .pk2, .pk3, .pkz and .zip archives,
newest first), the open file handles, the links, and the listings.

All of the game's reading goes through it; the first search path's directory
(``gamedir()``) is where everything is written. The archives are read with
``q2data.pak``.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import functools
import io
import os
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any

from q2data import FormatError, archives
from q2data import filesystem as q2fs
from quake2.engine import glob, printing, protocol
from quake2.engine.protocol import ERR_DROP, ERR_FATAL, SFF_HIDDEN, SFF_RDONLY, SFF_SUBDIR
from quake2.platform import system
from quake2.shared import text
from quake2.shared.game_api import CVAR_LATCH, CVAR_NOSET, CVAR_SERVERINFO
from quake2.shared.limits import MAX_OSPATH, MAX_QPATH

if TYPE_CHECKING:
    from quake2.engine.engine import Engine

MAX_HANDLES = 512
MAX_MODS = 32
MAX_PAKS = q2fs.MAX_PAKS
FIRST_MODS = (protocol.BASEDIRNAME, "xatrix", "rogue", "ctf")  # listed first, in this order


@functools.cache
def binary_dir() -> str:
    """The program's directory, with a trailing slash (the C's executable's),
    where the -portable files go: the one holding the quake2 package and
    main.py, however the game was started (main.py or ``python -m quake2``)."""
    package = os.path.dirname(os.path.abspath(__file__))  # quake2/common
    return os.path.dirname(os.path.dirname(package)) + "/"


class Mode(Enum):
    READ = 0
    WRITE = 1
    APPEND = 2


@dataclass(slots=True, eq=False)
class Handle:
    """An open file (a fileHandle_t is its index + 1)."""

    name: str = ""
    mode: Mode | None = None
    file: Any = None  # a file, or an io.BytesIO of a pack's member


@dataclass(slots=True, eq=False)
class Link:
    """``link <from> <to>``: names starting with from are read from to."""

    from_: str = ""
    to: str = ""
    length: int = 0


@dataclass(slots=True, eq=False)
class PackFile:
    name: str = ""
    size: int = 0
    offset: int = 0  # not used in zips


@dataclass(slots=True, eq=False)
class Pack:
    name: str = ""
    archive: Any = None  # a q2data PakArchive or ZipArchive
    protected: bool = False  # official data: never offered for download
    files: list[PackFile] = field(default_factory=list)
    lookup: dict[str, int] = field(default_factory=dict)  # lower-case name: index

    @property
    def num_files(self) -> int:
        return len(self.files)

    def sort(self) -> None:
        """The files by name, ignoring case, and their lookup (the C's sort
        and binary search)."""
        self.files.sort(key=lambda f: f.name.lower())
        self.lookup = {}
        for i, f in enumerate(self.files):
            self.lookup.setdefault(f.name.lower(), i)

    def find(self, name: str) -> int:
        return self.lookup.get(name.lower(), -1)


@dataclass(slots=True, eq=False)
class SearchPath:
    path: str = ""  # a directory, or
    pack: Pack | None = None  # an archive


@dataclass(slots=True, eq=False)
class RawPath:
    path: str = ""
    create: bool = False  # made if missing (the home directory)


def open_regular(path: str, mode: str) -> Any:
    """A regular file (or a new one) opened, None on failure (shared.c's
    Q_fopen)."""
    if os.path.exists(path) and not os.path.isfile(path):
        return None
    try:
        return open(path, mode)
    except OSError:
        return None


def _file_length(f: Any) -> int:
    try:
        pos = f.tell()
    except OSError:
        printing.printf("%s: refusing to ftell\n", "FS_FileLength")
        return -1
    try:
        f.seek(0, os.SEEK_END)
        end = f.tell()
        f.seek(pos, os.SEEK_SET)
    except OSError:
        printing.printf("%s: seek failed", "FS_FileLength")
        return -1
    return end


def _clean_name(rawname: str) -> str:
    """The name without "./" in it, doubled slashes or a leading slash:
    archives don't have them, but some maps and models do."""
    name: list[str] = []
    n = len(rawname)
    at = lambda k: rawname[k] if k < n else "\0"  # noqa: E731
    i = 0
    while i < n:
        c = rawname[i]
        if c == ".":
            if name:
                if name[-1] == "/" and at(i + 1) == "/":
                    i += 2  # a self reference inside the path
                    continue
            elif at(i + 1) == "/":
                i += 1  # at the start: the VFS has no current directory
                continue
        if c == "/" and (at(i + 1) == "/" or not name):
            i += 1  # an empty directory, or a leading slash
            continue
        name.append(c)
        i += 1
    return "".join(name)


def _compare_pack_file(findname: str, name: str, musthave: int, canthave: int) -> str | None:
    """A pack member's name, as a listing shows it, if it has the
    attributes and matches findname."""
    buffer = name[:MAX_OSPATH - 1]
    if canthave & SFF_SUBDIR and name[-1:] == "/":
        return None
    if musthave & SFF_SUBDIR:
        slash = buffer.rfind("/")
        if slash == -1:
            return None
        buffer = buffer[:slash]
    if musthave & SFF_HIDDEN or canthave & SFF_HIDDEN:
        slash = max(buffer.rfind("/"), 0)
        c = buffer[slash + 1:slash + 2]
        if (musthave & SFF_HIDDEN and c != ".") or (canthave & SFF_HIDDEN
                                                            and c == "."):
            return None
    if canthave & SFF_RDONLY:
        return None
    return buffer if glob.glob_match(findname, buffer) else None


def list_host_files(findname: str, musthave: int, canthave: int) -> list[str]:
    """The host's files matching findname (a path and a pattern)."""
    return [name for name in system.find_files(findname) if name[-1] != "."]


def _mod_order(name: str) -> tuple[int, str]:
    for i, first in enumerate(FIRST_MODS):
        if text.caseless_equal(first, name):
            return (i, "")
    return (len(FIRST_MODS), name.lower())


def _has_valid_pack(directory: str) -> bool:
    # a pack of any kind but a zip (they cause false positives)
    return any(suffix != "zip" and list_host_files(f"{directory}/*.{suffix}", 0, 0)
               for suffix, _ in q2fs.PACK_TYPES)


class EngineFileSystem:
    def __init__(self, engine: "Engine") -> None:
        self.engine = engine
        self.handles = [Handle() for _ in range(MAX_HANDLES)]
        self.links: list[Link] = []  # newest first
        self.search_paths: list[SearchPath] = []  # first searched first
        self.base_search_paths = 0  # the generic ones, at the end of the list
        self.raw_paths: list[RawPath] = []
        self.datadir = ""  # -datadir
        self.gamedir = ""
        self.file_from_protected_pak = False  # the last file opened
        self.basedir: Any = None  # the cvars
        self.cddir: Any = None
        self.game: Any = None
        self.debug: Any = None
        self._next_path_index = -1

    def dprintf(self, fmt: str, *args: Any) -> None:
        if self.debug is not None and self.debug.value == 1:
            printing.printf("%s", ((fmt % args) if args else fmt)[:1023])

    def create_path(self, path: str) -> None:
        """The directories needed to store path."""
        self.dprintf("%s(%s)\n", "FS_CreatePath", path)
        if ".." in path:
            printing.printf("WARNING: refusing to create relative path '%s'.\n", path)
            return
        dir_path = path[:MAX_OSPATH - 1]
        old = 0
        cur = 0
        while cur != -1:
            if cur - old > 1:
                system.make_dir(dir_path[:cur])
            old = cur
            cur = dir_path.find("/", old + 1)

    # the handles

    def _new_handle(self, path: str) -> tuple[Handle, int]:
        for i, handle in enumerate(self.handles):
            if handle.file is None:
                handle.name = path[:MAX_QPATH - 1]
                return handle, i + 1
        printing.error(ERR_DROP, "%s: none free", "FS_HandleForFile")
        return None, 0

    def handle(self, f: int) -> Handle:
        if f < 0 or f > MAX_HANDLES:
            printing.error(ERR_DROP, "%s: out of range", "FS_GetFileByHandle")
        # handle 0 is taken as handle 1, as the C
        return self.handles[max(f, 1) - 1]

    def close_file(self, f: int) -> None:
        handle = self.handle(f)
        if handle.file is not None:
            handle.file.close()
        self.handles[self.handles.index(handle)] = Handle()

    def filename_for_handle(self, f: int) -> str | None:
        """The name a file was opened with, in the pack's case."""
        handle = self.handle(f)
        return handle.name if handle is not None else None

    def open_file(self, rawname: str, gamedir_only: bool = False) -> tuple[int, int]:
        """The file's size (-1 if it isn't found) and its handle, first found
        along the search path."""
        if len(rawname) > MAX_OSPATH - 1:
            printing.printf("%s: used unexpectly long name: %s\n", "FS_FOpenFile", rawname)
            return -1, 0
        name = _clean_name(rawname)
        self.file_from_protected_pak = False
        handle, f = self._new_handle(name)
        handle.mode = Mode.READ

        for search in self.search_paths:
            if gamedir_only and self.gamedir not in search.path:
                continue
            # maps.lst and players/ are read from the game directory over the
            # paks (a flag to ignore the paks would be better)
            if (self.game.string == "" and search.pack is not None
                    and (name == "maps.lst" or name[:8] == "players/")
                    and self.file_in_gamedir(name)):
                continue
            if search.pack is not None:
                pack = search.pack
                i = pack.find(handle.name)
                if i < 0:
                    continue
                if self.debug.value:
                    printing.printf("%s: '%s' (found in '%s').\n", "FS_FOpenFile",
                                        handle.name, pack.name)
                # the name in the pack's case: a save game names the map's
                # files by it
                handle.name = pack.files[i].name[:MAX_QPATH - 1]
                if pack.protected:
                    self.file_from_protected_pak = True
                # read whole and served from memory, so that a read can't run
                # into the next member
                try:
                    handle.file = io.BytesIO(pack.archive.read(pack.files[i].name))
                    return pack.files[i].size, f
                except (OSError, FormatError):
                    handle.file = None
                printing.error(ERR_FATAL, "Couldn't reopen '%s'", pack.name)
                return 0, f
            # a directory tree, as named, then in lower case
            handle.file = open_regular(f"{search.path}/{handle.name}", "rb")
            if handle.file is None:
                handle.file = open_regular(f"{search.path}/{handle.name.lower()}", "rb")
            if handle.file is not None:
                if self.debug.value:
                    printing.printf("%s: '%s' (found in '%s').\n", "FS_FOpenFile",
                                        handle.name, search.path)
                return _file_length(handle.file), f

        if self.debug.value:
            printing.printf("%s: couldn't find '%s'.\n", "FS_FOpenFile", handle.name)
        self.handles[f - 1] = Handle()
        return -1, 0

    def read(self, size: int, f: Any) -> bytes:
        """size bytes from the handle (or from a Python file); fatal when
        the file ends twice in a row (the C's retry for a CD)."""
        if not isinstance(f, int):
            return f.read(size)
        handle = self.handle(f)
        tried = False
        remaining = size
        chunks = []
        while remaining:
            if handle.file is None:
                return b""
            data = handle.file.read(remaining)
            if not data:
                if tried:
                    printing.error(ERR_FATAL, "%s: 0 bytes read from '%s'", "FS_Read",
                                       handle.name)
                    return b"".join(chunks)
                tried = True
            remaining -= len(data)
            chunks.append(data)
        return b"".join(chunks)

    def read_chunks(self, size: int, count: int, f: Any) -> bytes:
        """count chunks of size bytes, as many as there are: no error at the
        end (the C's FS_FRead)."""
        if not isinstance(f, int):
            return f.read(size * count)
        handle = self.handle(f)
        tried = False
        chunks = []
        for _ in range(count):
            remaining = size
            while remaining:
                if handle.file is None:
                    return b"".join(chunks)
                data = handle.file.read(remaining)
                if not data:
                    if tried:
                        return b"".join(chunks)
                    tried = True
                remaining -= len(data)
                chunks.append(data)
        return b"".join(chunks)

    def load_file(self, path: str) -> tuple[int, bytes | None]:
        """A whole file: its size (-1 if not found) and its bytes."""
        size, f = self.open_file(path, False)
        if size <= 0:
            if not size:
                self.close_file(f)
            return size, None
        data = self.read(size, f)
        self.close_file(f)
        return size, data

    def file_exists(self, path: str) -> bool:
        return self.load_file(path)[0] >= 0

    def free_file(self, data: Any) -> None:
        if data is None:
            self.dprintf("FS_FreeFile: NULL buffer.\n")

    # the archives

    # A broken pack in a game directory is fatal, as Yamagi's FS_LoadPAK and
    # FS_LoadPK3 make it; add_pack passes fatal=False, so a bad rtx_media
    # path only leaves the pack unmounted.

    def _load_pak(self, path: str, fatal: bool = True) -> Pack | None:
        if not os.path.isfile(path):
            return None
        try:
            archive = archives.PakArchive(path)
        except OSError:
            return None
        except FormatError as err:
            if not fatal:
                return None
            reason = "is not a pack file" if str(err) == "not a pack file" else "is too short."
            printing.error(ERR_FATAL, "%s: '%s' %s", "FS_LoadPAK", path, reason)
            return None
        if len(archive) > archives.MAX_FILES_IN_PACK:
            printing.printf("%s: '%s' has %i > %i files\n", "FS_LoadPAK", path, len(archive),
                                archives.MAX_FILES_IN_PACK)
        files = [PackFile(e.name[:MAX_QPATH - 1], e.length, e.offset)
                 for e in archive.entries]
        return self._added(Pack(path[:MAX_OSPATH - 1], archive, files=files))

    def _load_pk3(self, path: str, fatal: bool = True) -> Pack | None:
        if not os.path.isfile(path):
            return None
        try:
            archive = archives.ZipArchive(path)
        except (OSError, FormatError):
            if not fatal:
                return None
            printing.error(ERR_FATAL, "%s: '%s' is not a pack file", "FS_LoadPK3",
                               path)
            return None
        if len(archive) <= 0:
            archive.close()
            if not fatal:
                return None
            printing.error(ERR_FATAL, "%s: '%s' has %i files", "FS_LoadPK3", path,
                               len(archive))
            return None
        files = [PackFile(name[:MAX_QPATH - 1], archive.size(name), -1)
                 for name in archive.names()]
        return self._added(Pack(path[:MAX_OSPATH - 1], archive, files=files))

    def _added(self, pack: Pack) -> Pack:
        printing.printf("Added packfile '%s' (%i files).\n", pack.name, pack.num_files)
        return pack

    def _load_pack(self, path: str, reader: Any, fatal: bool = True) -> Pack | None:
        if reader is archives.PakArchive:
            return self._load_pak(path, fatal)
        return self._load_pk3(path, fatal)

    def _free_search_paths(self, start: int, end: int) -> None:
        for search in self.search_paths[start:end]:
            if search.pack is not None and search.pack.archive is not None:
                search.pack.archive.close()
        del self.search_paths[start:end]

    def add_pack(self, path: str) -> SearchPath | None:
        """Mount an archive from an arbitrary path -- the RTX media pack --
        ahead of everything already mounted, so its files take precedence
        over baseq2's, as Q2RTX searches q2rtx_media.pkz before pak0.pak.
        The search path for remove_pack, or None if the path is not a
        readable archive."""
        lowered = path.lower()
        for suffix, reader in q2fs.PACK_TYPES:
            if not lowered.endswith(suffix):
                continue
            pack = self._load_pack(path, reader, fatal=False)
            if pack is None:
                return None
            pack.sort()
            search = SearchPath(pack=pack)
            self.search_paths.insert(0, search)
            return search
        return None

    def remove_pack(self, search: SearchPath) -> None:
        """Unmount and close an archive added by add_pack."""
        try:
            i = self.search_paths.index(search)
        except ValueError:
            return
        self._free_search_paths(i, i + 1)

    # the paths

    def next_path(self, prev: str | None) -> str | None:
        """The game directory, then each directory of the search path: for
        walking them all, from None."""
        # the C compares prev with the pointers it returned; equal strings
        # would loop for ever, so the place of the last one is kept
        paths = [self.gamedir] + [s.path for s in self.search_paths if s.pack is None]
        if prev is None:
            self._next_path_index = 0
            return self.gamedir
        if not (0 <= self._next_path_index < len(paths) and paths[self._next_path_index] == prev):
            self._next_path_index = paths.index(prev) if prev in paths else len(paths)
        self._next_path_index += 1
        if self._next_path_index < len(paths):
            return paths[self._next_path_index]
        return None

    def next_raw_path(self, last: str | None) -> str | None:
        assert self.raw_paths, "Don't call this if before FS_InitFilesystem()"
        if last is None:
            return self.raw_paths[0].path
        for k, raw in enumerate(self.raw_paths):
            if raw.path == last:
                return self.raw_paths[k + 1].path if k + 1 < len(self.raw_paths) else None
        return None

    def file_in_gamedir(self, name: str) -> bool:
        """Whether a real file (not in an archive) is there in a directory
        of the search path."""
        path = None
        while (path := self.next_path(path)) is not None:
            fd = open_regular(f"{path}/{name}", "rb")
            if fd is not None:
                fd.close()
                return True
        return False

    def add_pak_from_gamedir(self, pak: str) -> bool:
        """An archive the game directory got while running (a download)."""
        path = f"{self.gamedir}/{pak}"
        fd = open_regular(path, "rb")
        assert fd is not None, "FS_AddPAKfromGamedir() called with nonexisting file"
        fd.close()
        for suffix, reader in q2fs.PACK_TYPES:
            if not pak.endswith(suffix):
                continue
            pack = self._load_pack(path, reader)
            if pack is None:
                return False
            pack.sort()
            self.search_paths.insert(0, SearchPath(pack=pack))
            return True
        return False

    def _add_dir_to_search_path(self, directory: str, create: bool) -> None:
        # no trailing slash: the rest of the code depends on it
        if directory[-1:] in ("/", "\\"):
            directory = directory[:-1]
        # the game directory is the last directory added (fragile, as the C)
        self.gamedir = directory[:MAX_OSPATH - 1]
        if create:
            self.create_path(self.gamedir)
        self.search_paths.insert(0, SearchPath(path=directory[:MAX_OSPATH - 1]))
        # the archives, in Quake II's order (q2data.filesystem): the numbered
        # paks first (protected), then the others as the directory lists them
        for spec in q2fs.game_directory_archives(directory):
            pack = self._load_pack(spec.path, spec.reader)
            if pack is None:
                continue
            pack.protected = spec.protected
            pack.sort()
            self.search_paths.insert(0, SearchPath(pack=pack))

    def _make_gamedir(self) -> None:
        system.make_dir(self.gamedir)
        # the screenshots' directory too, the renderer has no filesystem
        system.make_dir(f"{self.gamedir}/scrnshot")

    def _build_generic_search_path(self) -> None:
        for raw in self.raw_paths:
            self._add_dir_to_search_path(f"{raw.path}/{protocol.BASEDIRNAME}", raw.create)
        # the generic directories end here: a mod's go in front of them
        self.base_search_paths = len(self.search_paths)
        self._make_gamedir()

    def build_game_search_path(self, game: str) -> None:
        """A mod's directories in front of baseq2's (the game cvar
        changed): the configs read again, the renderer and the sound
        restarted, the music and the maps listed again."""
        # the config, or the current mod's changes are lost
        self.engine.client.write_configuration()
        if game == "":
            game = protocol.BASEDIRNAME
        # against PEBCAK: xatrix/ or /home/stupid/quake2/xatrix
        if game == "." or ".." in game or "/" in game or "\\" in game:
            printing.printf("Gamedir should be a single filename, not a path.\n")
            return

        # the last mod's directories out
        self._free_search_paths(0, len(self.search_paths) - self.base_search_paths)
        # its open files closed: Yamagi passes the index, so the handle
        # before each one is closed
        for i in range(MAX_HANDLES):
            if game in self.handles[i].name and self.handles[i].file is not None:
                self.close_file(i)

        # a renderer and sound restart, to purge their caches
        dedicated = self.engine.frame_cvars.dedicated
        if dedicated is not None and dedicated.value != 1:
            self.engine.commands.add_text("vid_restart\nsnd_restart\n")

        if text.caseless_equal(game, protocol.BASEDIRNAME):
            self.engine.cvars.full_set("gamedir", "", CVAR_SERVERINFO | CVAR_NOSET)
            self.engine.cvars.full_set("game", "", CVAR_LATCH | CVAR_SERVERINFO)
            # back to the generic search path's last directory
            self.gamedir = f"{self.raw_paths[0].path}/{protocol.BASEDIRNAME}"[
                :MAX_OSPATH - 1]
        else:
            self.engine.cvars.full_set("gamedir", game, CVAR_SERVERINFO | CVAR_NOSET)
            for raw in self.raw_paths:
                self._add_dir_to_search_path(f"{raw.path}/{game}", raw.create)

        self._make_gamedir()
        self.engine.loop.exec_configs(False)
        self.engine.client.music.init_track_list()  # the mod's music
        self.engine.client.menus.start_server.forget_maps()
        # the demo loop, when the menu asked for it: it's aliases, which
        # only see the new game from here
        if self.engine.client.menus.stack.start_demo_loop:
            self.engine.commands.add_text("d1\n")
            self.engine.client.menus.stack.start_demo_loop = False

    def _add_raw_path(self, rawdir: str, create: bool, required: bool) -> None:
        directory = system.realpath(rawdir)
        if directory is None:
            if required:
                printing.error(ERR_FATAL,
                                   "Couldn't add required directory %s to search path\n", rawdir)
            return
        directory = directory.replace("\\", "/")
        while len(directory) > 1 and directory[-1] == "/":
            directory = directory[:-1]
        if any(raw.path == directory for raw in self.raw_paths):
            return
        self.raw_paths.insert(0, RawPath(directory[:MAX_OSPATH - 1], create))

    def _build_raw_path(self) -> None:
        # the home directory last of all, required: the config is written
        # there
        if not self.engine.frame_state.is_portable:
            home = system.home_dir()
            if home is not None:
                self._add_raw_path(home, True, True)
        # the binary directory, required (the renderers load from it)
        binary = binary_dir()
        if binary != "":
            self._add_raw_path(binary, False, True)
        # the data directory, required: the user means it to work
        self._add_raw_path(self.datadir, False, True)
        # the CD last of the path, so that the videos aren't streamed from it
        if self.cddir.string != "":
            self._add_raw_path(self.cddir.string, False, True)

    def init(self) -> None:
        self.engine.commands.add_command("path", self.path_command)
        self.engine.commands.add_command("link", self.link_command)
        self.engine.commands.add_command("dir", self.dir_command)
        self.basedir = self.engine.cvars.get("basedir", ".", CVAR_NOSET)
        self.cddir = self.engine.cvars.get("cddir", "", CVAR_NOSET)
        self.game = self.engine.cvars.get("game", "", CVAR_LATCH | CVAR_SERVERINFO)
        self.debug = self.engine.cvars.get("fs_debug", "0", 0)
        if self.basedir.string != ".":
            printing.printf("+set basedir is deprecated, use -datadir instead\n")
            self.datadir = self.basedir.string[:MAX_OSPATH - 1]
        elif not self.datadir:
            self.datadir = "."

        self._build_raw_path()
        self._build_generic_search_path()
        if self.game.string != "":
            self.build_game_search_path(self.game.string)
        else:
            self.engine.client.music.init_track_list()  # the music, of baseq2
        printing.printf("Using '%s' for writing.\n", self.gamedir)

    def shutdown(self) -> None:
        self._free_search_paths(0, len(self.search_paths))
        self.raw_paths.clear()
        self.base_search_paths = 0

    # the listings

    def list_files(self, findname: str, musthave: int = 0, canthave: int = 0) -> list[str]:
        """The files matching findname in every directory and archive of the
        search path, once each, relative to them."""
        found: list[str] = []
        for search in self.search_paths:
            if search.pack is not None:
                if canthave & protocol.SFF_INPACK:
                    continue
                for packed in search.pack.files:
                    name = _compare_pack_file(findname, packed.name, musthave, canthave)
                    if name is not None and name not in found:
                        found.append(name)
            if musthave & protocol.SFF_INPACK or search.path == "":
                continue
            # the host's files
            skip = len(search.path) + 1
            for path in list_host_files(f"{search.path}/{findname}", musthave, canthave):
                if path[skip:] not in found:
                    found.append(path[skip:])
        return found

    def list_mods(self) -> list[str]:
        """The raw paths' directories that have packs (MAX_MODS at most):
        baseq2, xatrix, rogue and ctf first, then by name."""
        mods: list[str] = []
        for raw in self.raw_paths:
            if not raw.path:
                continue
            # a raw path without a trailing / would list its parent
            pattern = raw.path if raw.path[-1] == "/" else f"{raw.path}/*"
            for child in list_host_files(pattern, 0, 0):
                if len(mods) >= MAX_MODS:
                    break
                slash = child.rfind("/")
                if slash == -1 or not _has_valid_pack(child):
                    continue
                name = child[slash + 1:]
                if name not in mods:
                    mods.append(name)
        if len(mods) > 1:
            mods.sort(key=_mod_order)
        return mods

    # the console's commands

    def path_command(self) -> None:
        """``path``: the search path, the raw paths, the handles and links."""
        total = 0
        printing.printf("Current search path:\n")
        for search in self.search_paths:
            if search.pack is not None:
                printing.printf("%s (%i files)\n", search.pack.name, search.pack.num_files)
                total += search.pack.num_files
            else:
                printing.printf("%s\n", search.path)
        printing.printf("\n")
        printing.printf("Raw search paths:\n")
        for raw in self.raw_paths:
            printing.printf("%s\n", raw.path)
        printing.printf("\n")
        for i, handle in enumerate(self.handles):
            if handle.file is not None:
                printing.printf("Handle %i: '%s'.\n", i + 1, handle.name)
        for i, link in enumerate(self.links):
            printing.printf("Link %i: '%s' -> '%s'.\n", i, link.from_, link.to)
        printing.printf("----------------------\n")
        printing.printf("%i files in PAK/PK2/PK3/ZIP files.\n", total)

    def link_command(self) -> None:
        """``link <from> <to>``; an empty to deletes it."""
        if self.engine.commands.argc() != 3:
            printing.printf("USAGE: link <from> <to>\n")
            return
        from_, to = self.engine.commands.arg(1), self.engine.commands.arg(2)
        for link in self.links:
            if link.from_ == from_:
                if not to:
                    self.links.remove(link)
                else:
                    link.to = to
                return
        self.links.insert(0, Link(from_, to, len(from_)))

    def dir_command(self) -> None:
        """``dir [wildcard]``: the files of each directory of the search path."""
        wildcard = self.engine.commands.arg(1) if self.engine.commands.argc() > 1 else "*.*"
        path = None
        while (path := self.next_path(path)) is not None:
            findname = f"{path}/{wildcard}"
            printing.printf("Directory of '%s'.\n", findname)
            printing.printf("----\n")
            for name in list_host_files(findname, 0, 0):
                printing.printf("%s\n", name[name.rfind("/") + 1:])
            printing.printf("\n")

