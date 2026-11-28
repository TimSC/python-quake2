"""Downloading a level's files from the server (Yamagi's cl_download.c).

Before entering a level the client checks every file the level needs,
in stages (the map, models and their skins, sounds, images, player
models and skins, the sky and the textures), and downloads what it
doesn't have: over HTTP when the server offers it (``client.curl``),
first with r1q2-style URLs, then q2pro-style, and over the game
connection (UDP) when those fail. ``Precacher`` keeps where the checks
have got to, so they resume after each download.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import os
from dataclasses import dataclass
from typing import Any

from backends.unix import system
from client import cl_main, cl_parse, cl_view
from client.curl import download
from client.header import client as client_h
from common import clientserver, cmdparser, collision, cvar, filesystem, movemsg, netchan, szone
from common.header import common as common_h
from common.header import shared
from common.shared import shared as shared_c
from q2data import FormatError
from q2data import md2 as q2md2
from server import context

# the files of each player: model, weapon model, weapon skin, skin and icon
PLAYER_FILES = ("{model}/tris.md2", "{model}/weapon.md2", "{model}/weapon.pcx",
                "{model}/{skin}.pcx", "{model}/{skin}_i.pcx")
PLAYER_MULT = len(PLAYER_FILES)
# the stages after the configstrings: ENV_CNT the map's checksum, then the
# sky's six sides (each a .tga and a .pcx), then the textures
ENV_CNT = shared.CS_PLAYERSKINS + shared.MAX_CLIENTS * PLAYER_MULT
TEXTURE_CNT = ENV_CNT + 13
SKY_SIDES = ("rt", "bk", "lf", "ft", "up", "dn")
DONE = TEXTURE_CNT + 999
# file names never downloaded: code the game could load
REFUSED_EXTENSIONS = (".dll", ".dylib", ".lib", ".so", ".a")


@dataclass(slots=True)
class Precacher:
    """Where the checks for a level's files have got to."""

    check: int = 0  # a configstring index, or ENV_CNT and on
    spawncount: int = 0  # the server's, sent back with "begin"
    texture: int = 0  # the next texture to check
    model_skin: int = 0  # the next skin of the model being checked, from 1
    model: Any = None  # that model's (header, data)
    # The fallback: first HTTP with r1q2-style URLs (iteration 0); after
    # errors, HTTP with q2pro-style URLs (1); then UDP (2).
    iteration: int = 0
    force_udp: bool = False
    # one more go with HTTP after falling back to UDP
    http_second_chance: bool = True
    # continue the textures after the last one asked for (to skip one the
    # server doesn't have), rather than from the start
    dont_restart_texture_stage: bool = False
    # r1q2 has its file list at /, q2pro at /gamedir
    gamedir_for_filelist: bool = False
    # the server didn't have the file: try once more before skipping it
    second_try: bool = False

    def reset(self) -> None:
        """Starts the checks again from the map."""
        self.check = shared.CS_MODELS
        self.model = None
        self.model_skin = 0

    def start(self, spawncount: int) -> None:
        self.reset()
        self.spawncount = spawncount
        request_next_download()

    def finish_level(self) -> None:
        """The level is done: start the next one from scratch."""
        self.force_udp = False
        self.iteration = 0
        self.gamedir_for_filelist = False
        self.http_second_chance = True
        self.dont_restart_texture_stage = False


# the client's precacher (one client per process)
precacher = Precacher()


def download_path(name: str) -> str:
    """Where a downloaded file goes: players under baseq2, the rest in the game's directory."""
    if name[:7] == "players":
        return f"{common_h.BASEDIRNAME}/{name}"
    return f"{filesystem.FS_Gamedir()}/{name}"


def refused(filename: str) -> str | None:
    """Why a file name may not be downloaded, or None."""
    if filename[:1] in (".", "/") or ":" in filename or ".." in filename:
        return ("Refusing to download a path containing '..' or ':' or starting with '.' "
                f"or '/': {filename}\n")
    for extension in REFUSED_EXTENSIONS:
        if extension in filename:
            return f"Refusing to download a path containing '{extension}': {filename}\n"
    return None


def _filtered(filename: str) -> bool:
    """Whether to skip a file: refused, in cl_nodownload_list, or already here."""
    reason = refused(filename)
    if reason:
        clientserver.Com_Printf("%s", reason)
        return True
    for token in cl_main.client.cvars.nodownload_list.string.split(" "):
        if not token:
            continue
        clientserver.Com_Printf("Token: %s\n", token)
        if shared_c.Q_strcasestr(filename, token):
            clientserver.Com_Printf("Filename is filtered by cl_nodownload_list: %s\n", filename)
            return True
    # it exists, no need to download
    return common_h.FS_FileExists(filename)


def _request_download(name: str) -> None:
    """Asks the server for a file over the game connection, resuming a partial one."""
    cls = cl_main.cls
    cls.download_name = name
    # downloaded to a temporary name, renamed when done, so an interrupted
    # download leaves no runt file
    cls.download_temp_name = shared_c.COM_StripExtension(name) + ".tmp"
    try:
        partial = open(download_path(cls.download_temp_name), "r+b")
    except OSError:
        partial = None
    movemsg.MSG_WriteByte(cls.netchan.message, common_h.clc_ops_e.clc_stringcmd.value)
    if partial is not None:
        partial.seek(0, os.SEEK_END)
        cls.download = partial
        # where the server should start
        clientserver.Com_Printf("Resuming %s\n", name)
        movemsg.MSG_WriteString(cls.netchan.message, f"download {name} {partial.tell()}")
    else:
        clientserver.Com_Printf("Downloading %s\n", name)
        movemsg.MSG_WriteString(cls.netchan.message, f"download {name}")
    cls.download_number += 1
    cls.force_packet = True


def check_or_download(filename: str) -> bool:
    """True if the file is here (or is being fetched over HTTP); otherwise starts a
    download over the game connection and returns False."""
    # backslashes to slashes, mostly for Unix
    filename = filename.replace("\\", "/")
    if _filtered(filename):
        return True
    if not precacher.force_udp:
        if download.http.queue_file(filename, precacher.gamedir_for_filelist):
            # True keeps the checks feeding files: the HTTP connections
            # take many requests at once
            return True
    else:
        # Either a 404 forced UDP, for this one file (later files try HTTP
        # again), or another error, which aborted all HTTP downloads.
        precacher.force_udp = False
        # An r1q2 server missing a single file sends us on to q2pro URLs,
        # which all fail there, and then to UDP. So r1q2 gets one more go,
        # but only one, or r1q2 -> q2pro -> UDP would go round for ever.
        if precacher.http_second_chance:
            precacher.iteration = 0
            precacher.http_second_chance = False
    _request_download(filename)
    return False


def _model_skins(name: str) -> tuple[Any, bytes] | None:
    """An alias model's header and data, for its skins; None for others or bad ones."""
    _, data = filesystem.FS_LoadFile(name)
    if data is None:
        return None
    data = bytes(data)
    if data[:4] != q2md2.MD2_IDENT:
        return None
    try:
        return q2md2.read_header(data), data
    except FormatError:
        return None


def _check_models() -> bool:
    """The models, and the skins inside them; False when a download started."""
    p = precacher
    configstrings = cl_main.cl.configstrings
    if not context.server.cvars.allow_download_models.value:
        return True
    end = shared.CS_MODELS + shared.MAX_MODELS
    while p.check < end and configstrings[p.check]:
        name = configstrings[p.check]
        if name[0] in "*#":
            # inline brush models and weapon models
            p.check += 1
            continue
        if p.model_skin == 0:
            p.model_skin = 1
            if not check_or_download(name):
                return False
        # wait for the models to download before checking their skins
        if download.http.pending():
            return False
        if p.model is None:
            p.model = _model_skins(name)
            if p.model is None:
                # not an alias model, or couldn't load it
                p.model_skin = 0
                p.check += 1
                continue
        header, data = p.model
        while p.model_skin - 1 < header.num_skins:
            start = header.ofs_skins + (p.model_skin - 1) * q2md2.SKIN_NAME_SIZE
            skin = data[start:start + q2md2.SKIN_NAME_SIZE].split(b"\0")[0].decode("latin-1")
            p.model_skin += 1
            if not check_or_download(skin):
                return False
        p.model = None
        p.model_skin = 0
        p.check += 1
    return True


def _check_named(first: int, count: int, path: str, skip: str = "") -> bool:
    """The sounds or images: configstrings from ``first + 1`` (0 is blank)."""
    p = precacher
    configstrings = cl_main.cl.configstrings
    if p.check == first:
        p.check += 1
    while p.check < first + count and configstrings[p.check]:
        name = configstrings[p.check]
        p.check += 1
        if skip and name[0] == skip:
            continue
        if not check_or_download(path.format(name)):
            return False
    return True


def _check_player_files() -> bool:
    """Each player's model, weapon model and skin, and skin and icon."""
    p = precacher
    configstrings = cl_main.cl.configstrings
    end = shared.CS_PLAYERSKINS + shared.MAX_CLIENTS * PLAYER_MULT
    while p.check < end:
        player, first = divmod(p.check - shared.CS_PLAYERSKINS, PLAYER_MULT)
        next_player = shared.CS_PLAYERSKINS + (player + 1) * PLAYER_MULT
        userinfo = configstrings[shared.CS_PLAYERSKINS + player]
        if not userinfo:
            p.check = next_player
            continue
        # "name\model/skin"
        model = userinfo[userinfo.find("\\") + 1:]
        cut = model.find("/")
        if cut == -1:
            cut = model.find("\\")
        model, skin = (model[:cut], model[cut + 1:]) if cut != -1 else (model, "")
        for n in range(first, PLAYER_MULT):
            name = "players/" + PLAYER_FILES[n].format(model=model, skin=skin)
            if not check_or_download(name):
                p.check = shared.CS_PLAYERSKINS + player * PLAYER_MULT + n + 1
                return False
        p.check = next_player
    return True


def _check_configstrings() -> bool:
    """The files the configstrings name; False when a download started."""
    p = precacher
    cvars = context.server.cvars
    cl = cl_main.cl
    if p.check == shared.CS_MODELS:
        # the map
        p.check = shared.CS_MODELS + 2  # 0 isn't used
        if cvars.allow_download_maps.value and not check_or_download(
                cl.configstrings[shared.CS_MODELS + 1]):
            return False
    if shared.CS_MODELS <= p.check < shared.CS_MODELS + shared.MAX_MODELS:
        if not _check_models():
            return False
        p.check = shared.CS_SOUNDS
    if shared.CS_SOUNDS <= p.check < shared.CS_SOUNDS + shared.MAX_SOUNDS:
        if cvars.allow_download_sounds.value and not _check_named(
                shared.CS_SOUNDS, shared.MAX_SOUNDS, "sound/{}", skip="*"):
            return False
        p.check = shared.CS_IMAGES
    if shared.CS_IMAGES <= p.check < shared.CS_IMAGES + shared.MAX_IMAGES:
        if not _check_named(shared.CS_IMAGES, shared.MAX_IMAGES, "pics/{}.pcx"):
            return False
        p.check = shared.CS_PLAYERSKINS
    if shared.CS_PLAYERSKINS <= p.check < ENV_CNT and cvars.allow_download_players.value:
        return _check_player_files()
    return True


def _check_map_files() -> bool:
    """The sky's sides and the map's textures; False when a download started."""
    p = precacher
    cvars = context.server.cvars
    allowed = cvars.allow_download.value and cvars.allow_download_maps.value
    if ENV_CNT < p.check < TEXTURE_CNT:
        if allowed:
            sky = cl_main.cl.configstrings[shared.CS_SKY]
            while p.check < TEXTURE_CNT:
                n = p.check - ENV_CNT - 1
                p.check += 1
                extension = "pcx" if n & 1 else "tga"
                if not check_or_download(f"env/{sky}{SKY_SIDES[n // 2]}.{extension}"):
                    return False
        p.check = TEXTURE_CNT
    if p.check == TEXTURE_CNT:
        p.check = TEXTURE_CNT + 1
        p.texture = 0
    if p.check == TEXTURE_CNT + 1:
        if allowed:
            while p.texture < collision.numtexinfo:
                name = collision.map_surfaces[p.texture].rname
                p.texture += 1
                if not check_or_download(f"textures/{name}.wal"):
                    return False
        p.check = DONE
    return True


def _set_url_style() -> None:
    """The HTTP quirks for the fallback's iteration."""
    gamedir = cl_main.cl.gamedir[:shared.MAX_QPATH - 1]
    if precacher.iteration == 0:
        # r1q2-style URLs
        download.http.quirks.gamedir = gamedir
    elif precacher.iteration == 1:
        # q2pro-style URLs, and another try with the file list
        download.http.quirks.gamedir = gamedir or common_h.BASEDIRNAME
        download.http.quirks.filelist = True
        precacher.gamedir_for_filelist = True
    elif precacher.iteration == 2:
        # UDP
        precacher.force_udp = True


def request_next_download() -> None:
    """Checks the level's files from where the checks left off; when all are here, loads
    the level and tells the server to begin."""
    p = precacher
    cl = cl_main.cl
    cls = cl_main.cls
    _set_url_style()
    if cls.state != client_h.ConnectionState.CONNECTED:
        return
    if not context.server.cvars.allow_download.value and p.check < ENV_CNT:
        p.check = ENV_CNT
    if not _check_configstrings():
        return
    if download.http.pending():
        return
    if download.http.quirks.error:
        # there were download errors: start over, the next way
        download.http.quirks.error = False
        p.iteration += 1
        p.reset()
        request_next_download()
        return

    # the configstrings' files are here
    if not p.dont_restart_texture_stage:
        p.check = ENV_CNT + 1
    _, map_checksum = collision.CM_LoadMap(cl.configstrings[shared.CS_MODELS + 1], True)
    # the server's is a signed int
    if map_checksum != shared_c.atoi(cl.configstrings[shared.CS_MAPCHECKSUM]) & 0xFFFFFFFF:
        clientserver.Com_Error(shared.ERR_DROP,
                               "Local map version differs from server: %s != '%s'\n",
                               map_checksum, cl.configstrings[shared.CS_MAPCHECKSUM])
        return
    if not _check_map_files() or download.http.pending():
        return

    p.finish_level()
    download.http.quirks.filelist = True
    cl_parse.register_sounds()
    cl_view.prep_refresh()
    # so ClientUserinfoChanged runs on a reconnect, and the skin is sent on
    cvar.registry.userinfo_modified = True
    movemsg.MSG_WriteByte(cls.netchan.message, common_h.clc_ops_e.clc_stringcmd.value)
    movemsg.MSG_WriteString(cls.netchan.message, f"begin {p.spawncount}\n")
    cls.force_packet = True


def download_command() -> None:
    """download <filename>: asks the server for a file."""
    if cmdparser.Cmd_Argc() != 2:
        clientserver.Com_Printf("Usage: download <filename>\n")
        return
    filename = cmdparser.Cmd_Argv(1)[:shared.MAX_OSPATH - 1]
    if _filtered(filename):
        return
    cls = cl_main.cls
    cls.download_name = filename
    clientserver.Com_Printf("Downloading %s\n", filename)
    cls.download_temp_name = shared_c.COM_StripExtension(filename) + ".tmp"
    movemsg.MSG_WriteByte(cls.netchan.message, common_h.clc_ops_e.clc_stringcmd.value)
    movemsg.MSG_WriteString(cls.netchan.message, f"download {filename}")
    cls.download_number += 1


def parse_download() -> None:
    """Reads svc_download: a block of the file being downloaded."""
    msg = netchan.net_message
    cls = cl_main.cls
    p = precacher
    size = movemsg.MSG_ReadShort(msg)
    percent = movemsg.MSG_ReadByte(msg)
    if size == -1:
        clientserver.Com_Printf("Server does not have this file.\n")
        if cls.download:
            # a resume the server refused
            cls.download.close()
            cls.download = None
        if p.second_try:
            p.check += 1
            p.dont_restart_texture_stage = True
            p.second_try = False
        else:
            p.second_try = True
        request_next_download()
        return
    p.second_try = False

    if not cls.download:
        name = download_path(cls.download_temp_name)
        filesystem.FS_CreatePath(name)
        try:
            cls.download = open(name, "wb")
        except OSError:
            msg.readcount += size
            clientserver.Com_Printf("Failed to open %s\n", cls.download_temp_name)
            request_next_download()
            return
    cls.download.write(msg.data[msg.readcount:msg.readcount + size])
    msg.readcount += size

    if percent != 100:
        # ask for the next block
        cls.download_percent = percent
        movemsg.MSG_WriteByte(cls.netchan.message, common_h.clc_ops_e.clc_stringcmd.value)
        szone.SZ_Print(cls.netchan.message, "nextdl")
        cls.force_packet = True
        return
    cls.download.close()
    if system.Sys_Rename(download_path(cls.download_temp_name), download_path(cls.download_name)):
        clientserver.Com_Printf("failed to rename.\n")
    cls.download = None
    cls.download_percent = 0
    # the next file, if any
    request_next_download()
