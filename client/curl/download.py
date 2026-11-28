"""Downloads over HTTP with cURL (Yamagi's curl/download.c).

A server may name a download server (``dlserver=`` in its challenge); the
precacher then asks ``http.queue`` for each missing file before falling
back to UDP. Files are fetched up to ``cl_http_max_connections`` at a time
into ``<file>.tmp`` and renamed when done. With each first file and each
map, the server's file lists (``.filelist``) are fetched too: they name more
files to get, and paks, which are added to the search path as they arrive.

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2018 Yamagi; GPL version 2
or later.
"""

import functools
from dataclasses import dataclass
from enum import Enum, auto
from typing import Any, BinaryIO

import pycurl

from backends.unix import system
from client import cl_download, cl_main
from client.curl import qcurl
from client.header import client as client_h
from common import clientserver, cvar, filesystem
from common.header import common as common_h
from common.header import shared
from common.shared import shared as shared_c

MAX_HTTP_HANDLES = 4
MAX_URL = 576  # the C's buffers, the strings cut to fit
MAX_SERVER_URL = 512

# the archives: the same as the file system's pack types
PAK_TYPES = ("pak", "pk2", "pk3", "zip")
# what a file list may name besides paks: the files Quake II reads
FILE_TYPES = ("pcx", "wal", "wav", "md2", "sp2", "tga", "png", "jpg", "bsp", "ent", "txt",
              "dm2", "loc")
# the characters a path keeps in a URL; cURL's escaping would escape some
# Quake II needs
URL_SAFE = frozenset(";/?:@&=+$,[]-_.!~*'()")


class QueueState(Enum):
    NOT_STARTED = auto()
    RUNNING = auto()


class Abort(Enum):
    NONE = 0
    SOFT = 1  # let the running downloads finish
    HARD = 2  # and download nothing more from this server


@dataclass(slots=True)
class QueuedFile:
    path: str  # the game path; a file list's starts with /
    state: QueueState = QueueState.NOT_STARTED


@dataclass(slots=True)
class DownloadHandle:
    """One of the transfers that can run at once."""

    curl: Any = None  # a pycurl.Curl, kept for the next download
    file_path: str = ""  # the .tmp file being written
    file: BinaryIO | None = None  # None for a file list, read into buffer
    entry: QueuedFile | None = None  # None when the handle is free
    file_size: int = 0
    downloaded: int = 0
    url: str = ""
    buffer: bytearray | None = None  # the file list being read


@dataclass(slots=True)
class Quirks:
    """What the precacher and the downloads tell each other."""

    error: bool = False  # a file wasn't found: the precacher tries UDP
    filelist: bool = True  # the generic file list is still to fetch
    gamedir: str = ""  # the server's game directory, on the download server


@dataclass(slots=True)
class HttpCvars:
    """The cl_http_* cvars, made by cl_main."""

    verifypeer: Any = None
    proxy: Any = None
    filelists: Any = None
    downloads: Any = None
    max_connections: Any = None
    show_dw_progress: Any = None
    bw_limit_rate: Any = None
    bw_limit_tmout: Any = None


def escape_path(path: str) -> str:
    """The path for a URL: %-escaped, with every ./ taken out (some request
    filters refuse uncondensed paths)."""
    escaped = "".join(
        c if (c.isascii() and c.isalnum()) or c in URL_SAFE else f"%{ord(c) & 0xFF:02x}"
        for c in path)
    start = escaped.find("./")
    while start != -1:
        escaped = escaped[:start] + escaped[start + 2:]
        start = escaped.find("./", start)
    return escaped


def is_pak(path: str) -> bool:
    return path[-4:] in (".pak", ".pk2", ".pk3", ".zip")


def _remove_handle(multi: pycurl.CurlMulti, curl: pycurl.Curl) -> None:
    # libcurl ignores removing a handle twice (the C does, for a finished
    # download); pycurl raises
    try:
        multi.remove_handle(curl)
    except pycurl.error:
        pass


def _write_file(handle: DownloadHandle, data: bytes) -> int:
    assert handle.file is not None
    return handle.file.write(data)


def _write_buffer(handle: DownloadHandle, data: bytes) -> None:
    assert handle.buffer is not None
    handle.buffer += data


def _progress(handle: DownloadHandle, total: int, now: int, uptotal: int, upnow: int) -> int:
    if now:
        handle.downloaded = now
        clientserver.Com_DPrintf("CL_HTTP_CurlProgressCB: Downloaded %d/%d\n", handle.downloaded,
                                 handle.file_size)
    return 0


class HttpDownloads:
    """The download queue, the transfers and the server they come from."""

    def __init__(self) -> None:
        self.cvars = HttpCvars()
        self.quirks = Quirks()
        self.queue: list[QueuedFile] = []
        self.handles = [DownloadHandle() for _ in range(MAX_HTTP_HANDLES)]
        # the URL prefix to download from; empty, no HTTP downloads
        self.server = ""
        self.server_retry = ""  # the server given up on, for the next connection
        self.referer = ""
        self.multi: pycurl.CurlMulti | None = None
        self.handle_count = 0  # the transfers running
        self.pending_count = 0  # the files queued and not finished
        self.abort = Abort.NONE
        self.downloading_pak = False  # one at a time: it may hold the other files
        self.shut_down = False

    # starting and stopping

    def init(self) -> None:
        qcurl.init()

    def cleanup(self, full_shutdown: bool) -> None:
        """Drops every transfer and the queue; at the full shutdown, cURL too."""
        if full_shutdown and self.shut_down:
            return
        for handle in self.handles:
            if handle.file:
                handle.file.close()
                system.Sys_Remove(handle.file_path)
                handle.file = None
            handle.buffer = None
            if handle.curl:
                if self.multi:
                    _remove_handle(self.multi, handle.curl)
                handle.curl.close()
                handle.curl = None
            handle.entry = None
        self.queue.clear()
        if self.multi:
            self.multi.close()
            self.multi = None
        if full_shutdown:
            qcurl.shutdown()
            self.shut_down = True

    def set_server(self, url: str) -> None:
        """A new download server: starts over."""
        if not qcurl.initialized:
            self.server = ""
            return
        self.cleanup(False)
        # the server chooses the URL: only HTTP(S), or cURL would fail each
        # download and the map wouldn't load (a port fix)
        if url[:7].lower() != "http://" and url[:8].lower() != "https://":
            clientserver.Com_Printf("HTTP download: Ignoring a download server that isn't "
                                    "http:// or https://: %s\n", url)
            self.server = ""
            return
        self.abort = Abort.NONE
        self.handle_count = self.pending_count = 0
        self.server_retry = ""
        self.quirks.error = False
        self.server = url.removesuffix("/")[:MAX_SERVER_URL - 2]
        self.multi = pycurl.CurlMulti()

    def cancel(self, permanent: bool) -> None:
        """Drops the files not started; permanently, no more from this server."""
        if permanent:
            cl_download.precacher.reset()
            self.abort = Abort.HARD
        else:
            self.abort = Abort.SOFT
        self.queue = [entry for entry in self.queue if entry.state != QueueState.NOT_STARTED]
        if not self.pending_count and not self.handle_count and self.abort == Abort.HARD:
            self.server = ""
        self.pending_count = 0

    # queueing

    def queue_file(self, path: str, gamedir_for_filelist: bool = False) -> bool:
        """Queues a file (the precacher's); False if it can't come over HTTP."""
        if not self.server or self.abort != Abort.NONE or not self.cvars.downloads.value:
            return False
        # with the first file, the generic file list
        need_list = bool(self.quirks.filelist and self.cvars.filelists.value)
        if need_list:
            self.quirks.filelist = False
        # the precacher asks for the same file more than once
        if any(entry.path == path for entry in self.queue):
            return True
        entry = QueuedFile(path[:shared.MAX_QPATH - 2])
        self.queue.append(entry)

        if need_list:
            # as the C: the game directory's list is /<gamedir>.filelist
            self.queue_file(f"/{self.quirks.gamedir}.filelist" if gamedir_for_filelist
                            else "/.filelist")
        # a map's own list, as r1q2 and the others do (though it may name
        # maps with lists of their own)
        if self.cvars.filelists.value and len(path) > 4 and path[-4:].lower() == ".bsp":
            remote = f"/{self.quirks.gamedir}/{path}" if self.quirks.gamedir else f"/{path}"
            self.queue_file(shared_c.COM_StripExtension(remote) + ".filelist")

        self.pending_count += 1  # finishing it is now certain
        clientserver.Com_Printf("HTTP download: %s - Queued\n", entry.path)
        return True

    def pending(self) -> bool:
        """Whether files are still to come (the precacher waits for them)."""
        if not self.server:
            return False
        return self.pending_count + self.handle_count > 0

    def _remove_from_queue(self, entry: QueuedFile | None) -> None:
        for index, queued in enumerate(self.queue):
            if queued is entry:
                del self.queue[index]
                return

    def _check_and_queue(self, path: str) -> None:
        """Queues a file a file list names, if it's one Quake II reads, its path
        is safe and the file isn't here."""
        if len(path) >= shared.MAX_QPATH:
            return  # a malicious list may have very long lines
        # the checks on the lower case path: servers are assumed to have
        # the names right, as r1q2, q2pro and q2dos do
        lower = path.lower()
        dot = lower.rfind(".")
        if dot == -1 or not lower[dot + 1:]:
            return  # Quake II's files all have an extension
        extension = lower[dot + 1:]
        pak = extension in PAK_TYPES
        if not pak and extension not in FILE_TYPES:
            clientserver.Com_Printf("HTTP download: Illegal file type '%s' in filelist\n",
                                    extension)
            return
        # @: game local, downloaded even when the base game has it
        game_local = path.startswith("@")
        if game_local:
            if pak:
                clientserver.Com_Printf(
                    "HTTP download: @ prefix used on a pak file '%s' in filelist\n", path)
                return
            path = path[1:]
        # no climbing out, no backslashes (not valid in a URL); plain files
        # in a directory, paks at the top
        if (".." in path or "//" in path or "\\" in path
                or (not pak and "/" not in path) or (pak and "/" in path)):
            clientserver.Com_Printf("HTTP download: Illegal path '%s' in filelist\n", path)
            return
        if pak:
            # paks are looked for here, the file system doesn't know them
            try:
                with open(f"{filesystem.FS_Gamedir()}/{path}", "rb"):
                    exists = True
            except OSError:
                exists = False
        elif game_local:
            exists = filesystem.FS_FileInGamedir(path)
        else:
            cl_download.check_or_download(path)
            return
        if not exists:
            self.queue_file(path)

    def _parse_filelist(self, handle: DownloadHandle) -> None:
        if not self.cvars.filelists.value or handle.buffer is None:
            return
        # the C reads the list as a string, up to a NUL
        text = bytes(handle.buffer).split(b"\0", 1)[0].decode("latin-1")
        for line in text.split("\n"):
            if line:
                self._check_and_queue(line)
        handle.buffer = None

    def _reverify_queue(self) -> None:
        """A pak arrived: drops the queued files it holds."""
        self.pending_count = 0
        for entry in list(self.queue):
            if entry.state == QueueState.NOT_STARTED:
                if common_h.FS_FileExists(entry.path):
                    self._remove_from_queue(entry)
                else:
                    self.pending_count += 1

    # transfers

    def _start(self, entry: QueuedFile, handle: DownloadHandle) -> None:
        if len(entry.path) > 9 and entry.path.endswith(".filelist"):
            handle.file = None  # a list: read into memory
            remote = entry.path
        else:
            remote = (f"/{self.quirks.gamedir}/{entry.path}" if self.quirks.gamedir
                      else f"/{entry.path}")
            handle.file_path = f"{filesystem.FS_Gamedir()}/{entry.path}.tmp"
            filesystem.FS_CreatePath(handle.file_path)
            try:
                handle.file = open(handle.file_path, "wb")  # closed when it's done
            except OSError:
                clientserver.Com_Printf("HTTP download: Couldn't open %s for writing\n",
                                        handle.file_path)
                self._remove_from_queue(entry)
                self.pending_count -= 1
                return

        handle.buffer = None if handle.file else bytearray()
        handle.file_size = handle.downloaded = 0
        handle.entry = entry
        if not handle.curl:
            handle.curl = pycurl.Curl()
        curl = handle.curl
        handle.url = f"{self.server}{escape_path(remote)}"[:MAX_URL - 1]
        cvars = self.cvars
        curl.setopt(pycurl.ENCODING, b"")
        curl.setopt(pycurl.WRITEFUNCTION, functools.partial(
            _write_file if handle.file else _write_buffer, handle))
        curl.setopt(pycurl.SSL_VERIFYPEER, int(cvars.verifypeer.value))
        curl.setopt(pycurl.PROXY_SSL_VERIFYPEER, int(cvars.verifypeer.value))
        curl.setopt(pycurl.PROXY, cvars.proxy.string.encode("latin-1"))
        curl.setopt(pycurl.LOW_SPEED_TIME, int(cvars.bw_limit_tmout.value))
        curl.setopt(pycurl.LOW_SPEED_LIMIT, int(cvars.bw_limit_rate.value))
        curl.setopt(pycurl.CONNECTTIMEOUT, 30)
        curl.setopt(pycurl.FOLLOWLOCATION, 1)
        curl.setopt(pycurl.MAXREDIRS, 5)
        curl.setopt(pycurl.NOPROGRESS, int(cvars.show_dw_progress.value != 1.0))
        curl.setopt(pycurl.XFERINFOFUNCTION, functools.partial(_progress, handle))
        curl.setopt(pycurl.USERAGENT, cvar.Cvar_VariableString("version").encode("latin-1"))
        curl.setopt(pycurl.REFERER, self.referer.encode("latin-1"))
        curl.setopt(pycurl.URL, handle.url.encode("latin-1"))
        # the server chooses the URL: only HTTP(S), after redirects too (no
        # file://, smb://, ...; a port fix)
        curl.setopt(pycurl.PROTOCOLS, pycurl.PROTO_HTTP | pycurl.PROTO_HTTPS)
        curl.setopt(pycurl.REDIR_PROTOCOLS, pycurl.PROTO_HTTP | pycurl.PROTO_HTTPS)

        assert self.multi is not None
        try:
            self.multi.add_handle(curl)
        except pycurl.error as err:
            clientserver.Com_Printf("HTTP download: cURL error - %s\n", err.args[-1])
            self._remove_from_queue(entry)
            handle.entry = None
            if handle.file:
                handle.file.close()
                handle.file = None
                system.Sys_Remove(handle.file_path)
            if self.pending_count:
                self.pending_count -= 1
            return
        self.handle_count += 1
        clientserver.Com_DPrintf("CL_StartHTTPDownload: Fetching %s...\n", handle.url)
        entry.state = QueueState.RUNNING

    def _start_next(self) -> None:
        for entry in self.queue:
            if entry.state == QueueState.NOT_STARTED:
                handle = next((h for h in self.handles if not h.entry), None)
                if not handle:
                    return
                self._start(entry, handle)
                if is_pak(entry.path):
                    self.downloading_pak = True
                return

    def _finished(self, handle: DownloadHandle, curl: pycurl.Curl, result: int,
                  error: str) -> None:
        """One transfer is done: keeps the file, or reacts to the error."""
        assert self.multi is not None and handle.entry is not None
        entry = handle.entry
        is_file = handle.file is not None
        if handle.file:
            handle.file.close()
            handle.file = None
        if self.pending_count:
            self.pending_count -= 1  # not if every download was aborted
        self.handle_count -= 1

        broken = result in (pycurl.E_COULDNT_RESOLVE_HOST, pycurl.E_COULDNT_CONNECT,
                            pycurl.E_COULDNT_RESOLVE_PROXY,
                            # a redirect to anything but HTTP(S)
                            pycurl.E_UNSUPPORTED_PROTOCOL)
        if result in (pycurl.E_HTTP_RETURNED_ERROR, pycurl.E_OK):
            code = curl.getinfo(pycurl.RESPONSE_CODE)
            if code == 404:
                clientserver.Com_Printf("HTTP download: %s - File Not Found\n", entry.path)
                if is_pak(entry.path):
                    self.downloading_pak = False
                if is_file:
                    system.Sys_Remove(handle.file_path)
                _remove_handle(self.multi, handle.curl)
                self._remove_from_queue(entry)
                handle.entry = None
                if is_file:
                    self.quirks.error = True  # the precacher tries UDP
                    is_file = False
            elif code == 200:
                clientserver.Com_Printf("HTTP download: %s - OK\n", entry.path)
                if not is_file and self.abort == Abort.NONE:
                    self._parse_filelist(handle)
                    self._remove_from_queue(entry)
                    handle.entry = None
            else:
                broken = True  # anything else is fatal
        elif not broken:
            clientserver.Com_Printf("HTTP download: cURL error - %s\n", error)
            if is_file:
                system.Sys_Remove(handle.file_path)
                is_file = False
            _remove_handle(self.multi, handle.curl)
            self._remove_from_queue(entry)
            handle.entry = None

        if broken:
            clientserver.Com_Printf("HTTP download: %s - Server broken, aborting\n", entry.path)
            if is_pak(entry.path):
                self.downloading_pak = False
            if is_file:
                system.Sys_Remove(handle.file_path)
                is_file = False
            _remove_handle(self.multi, handle.curl)
            # the C removes the entry first when already aborting, so as not
            # to get stuck; the same either way
            self.cancel(True)
            self._remove_from_queue(entry)
            handle.entry = None

        if is_file:
            final = f"{filesystem.FS_Gamedir()}/{entry.path}"
            system.Sys_Rename(handle.file_path, final)
            if is_pak(final):
                # it may hold files still queued
                filesystem.FS_AddPAKFromGamedir(entry.path)
                self._reverify_queue()
                self.downloading_pak = False
            self._remove_from_queue(entry)
            handle.entry = None
        _remove_handle(self.multi, handle.curl)

    def _finish_downloads(self) -> None:
        assert self.multi is not None
        while True:
            # pycurl returns every message at once: the transfers that
            # succeeded and (curl, code, message) for those that failed
            remaining, succeeded, failed = self.multi.info_read()
            messages = [(curl, pycurl.E_OK, "") for curl in succeeded] + failed
            if not messages:
                return
            for curl, result, error in messages:
                handle = next((h for h in self.handles if h.curl is curl), None)
                if handle is None:
                    clientserver.Com_Error(shared.ERR_DROP,
                                           "CL_FinishHTTPDownload: Handle not found")
                    return
                self._finished(handle, curl, result, error)
            if remaining <= 0:
                break

        if self.handle_count == 0:
            if self.abort == Abort.SOFT:
                self.abort = Abort.NONE
            elif self.abort == Abort.HARD:
                # none from this server for the rest of the connection
                self.server_retry = self.server
                self.server = ""
        # a file list or a map may have named more files
        if cl_main.cls.state == client_h.ConnectionState.CONNECTED and not self.pending():
            cl_download.request_next_download()

    def run(self) -> None:
        """Drives cURL; every frame, or it starves."""
        if not self.server:
            return
        assert self.multi is not None
        error = ""
        while True:
            try:
                code, running = self.multi.perform()
            except pycurl.error as err:
                code, running, error = err.args[0], self.handle_count, err.args[-1]
            if running < self.handle_count:
                self._finish_downloads()
                self.handle_count = running
            if code != pycurl.E_CALL_MULTI_PERFORM:
                break
        if code != pycurl.E_MULTI_OK:
            clientserver.Com_Printf("HTTP download: cURL error - %s\n", error)
            self.cancel(True)
        if (self.pending_count and self.abort == Abort.NONE
                and self.handle_count < self.cvars.max_connections.value
                and not self.downloading_pak):
            self._start_next()


# Module state until the client object holds it
http = HttpDownloads()
