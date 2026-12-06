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
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from q2data import FormatError
from q2data import md2 as q2md2
from quake2.client import state
from quake2.engine import printing, protocol
from quake2.engine.protocol import ERR_DROP
from quake2.platform import system
from quake2.shared import text
from quake2.shared.limits import (
    CS_IMAGES,
    CS_MAPCHECKSUM,
    CS_MODELS,
    CS_PLAYERSKINS,
    CS_SKY,
    CS_SOUNDS,
    MAX_CLIENTS,
    MAX_IMAGES,
    MAX_MODELS,
    MAX_OSPATH,
    MAX_QPATH,
    MAX_SOUNDS,
)

if TYPE_CHECKING:
    from quake2.client.main import Client
    from quake2.engine.filesystem import EngineFileSystem

# the files of each player: model, weapon model, weapon skin, skin and icon
PLAYER_FILES = ("{model}/tris.md2", "{model}/weapon.md2", "{model}/weapon.pcx",
                "{model}/{skin}.pcx", "{model}/{skin}_i.pcx")
PLAYER_MULT = len(PLAYER_FILES)
# the stages after the configstrings: ENV_CNT the map's checksum, then the
# sky's six sides (each a .tga and a .pcx), then the textures
ENV_CNT = CS_PLAYERSKINS + MAX_CLIENTS * PLAYER_MULT
TEXTURE_CNT = ENV_CNT + 13
SKY_SIDES = ("rt", "bk", "lf", "ft", "up", "dn")
DONE = TEXTURE_CNT + 999
# file names never downloaded: code the game could load
REFUSED_EXTENSIONS = (".dll", ".dylib", ".lib", ".so", ".a")


@dataclass(slots=True)
class Precacher:
    """Where the checks for a level's files have got to."""

    client: "Client" = field(repr=False, compare=False)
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
        self.check = CS_MODELS
        self.model = None
        self.model_skin = 0

    def start(self, spawncount: int) -> None:
        self.reset()
        self.spawncount = spawncount
        self.request_next_download()

    def finish_level(self) -> None:
        """The level is done: start the next one from scratch."""
        self.force_udp = False
        self.iteration = 0
        self.gamedir_for_filelist = False
        self.http_second_chance = True
        self.dont_restart_texture_stage = False

    def _filtered(self, filename: str) -> bool:
        """Whether to skip a file: refused, in cl_nodownload_list, or already here."""
        reason = refused(filename)
        if reason:
            printing.printf("%s", reason)
            return True
        for token in self.client.cvars.nodownload_list.string.split(" "):
            if not token:
                continue
            printing.printf("Token: %s\n", token)
            if text.find_caseless(filename, token):
                printing.printf("Filename is filtered by cl_nodownload_list: %s\n", filename)
                return True
        # it exists, no need to download
        return self.client.engine.filesystem.file_exists(filename)

    def _request_download(self, name: str) -> None:
        """Asks the server for a file over the game connection, resuming a partial one."""
        cls = self.client.persistent
        cls.download_name = name
        # downloaded to a temporary name, renamed when done, so an interrupted
        # download leaves no runt file
        cls.download_temp_name = text.strip_extension(name) + ".tmp"
        try:
            partial = open(download_path(self.client.engine.filesystem, cls.download_temp_name),
                           "r+b")
        except OSError:
            partial = None
        cls.netchan.message.write_byte(protocol.ClcOp.STRINGCMD)
        if partial is not None:
            partial.seek(0, os.SEEK_END)
            cls.download = partial
            # where the server should start
            printing.printf("Resuming %s\n", name)
            cls.netchan.message.write_string(f"download {name} {partial.tell()}")
        else:
            printing.printf("Downloading %s\n", name)
            cls.netchan.message.write_string(f"download {name}")
        cls.download_number += 1
        cls.force_packet = True

    def check_or_download(self, filename: str) -> bool:
        """True if the file is here (or is being fetched over HTTP); otherwise starts a
        download over the game connection and returns False."""
        # backslashes to slashes, mostly for Unix
        filename = filename.replace("\\", "/")
        if self._filtered(filename):
            return True
        if not self.force_udp:
            if self.client.http_downloads.queue_file(filename, self.gamedir_for_filelist):
                # True keeps the checks feeding files: the HTTP connections
                # take many requests at once
                return True
        else:
            # Either a 404 forced UDP, for this one file (later files try HTTP
            # again), or another error, which aborted all HTTP downloads.
            self.force_udp = False
            # An r1q2 server missing a single file sends us on to q2pro URLs,
            # which all fail there, and then to UDP. So r1q2 gets one more go,
            # but only one, or r1q2 -> q2pro -> UDP would go round for ever.
            if self.http_second_chance:
                self.iteration = 0
                self.http_second_chance = False
        self._request_download(filename)
        return False

    def _check_models(self) -> bool:
        """The models, and the skins inside them; False when a download started."""
        p = self
        configstrings = self.client.level.configstrings
        if not self.client.engine.server.cvars.allow_download_models.value:
            return True
        end = CS_MODELS + MAX_MODELS
        while p.check < end and configstrings[p.check]:
            name = configstrings[p.check]
            if name[0] in "*#":
                # inline brush models and weapon models
                p.check += 1
                continue
            if p.model_skin == 0:
                p.model_skin = 1
                if not self.check_or_download(name):
                    return False
            # wait for the models to download before checking their skins
            if self.client.http_downloads.pending():
                return False
            if p.model is None:
                p.model = _model_skins(self.client.engine.filesystem, name)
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
                if not self.check_or_download(skin):
                    return False
            p.model = None
            p.model_skin = 0
            p.check += 1
        return True

    def _check_named(self, first: int, count: int, path: str, skip: str = "") -> bool:
        """The sounds or images: configstrings from ``first + 1`` (0 is blank)."""
        p = self
        configstrings = self.client.level.configstrings
        if p.check == first:
            p.check += 1
        while p.check < first + count and configstrings[p.check]:
            name = configstrings[p.check]
            p.check += 1
            if skip and name[0] == skip:
                continue
            if not self.check_or_download(path.format(name)):
                return False
        return True

    def _check_player_files(self) -> bool:
        """Each player's model, weapon model and skin, and skin and icon."""
        p = self
        configstrings = self.client.level.configstrings
        end = CS_PLAYERSKINS + MAX_CLIENTS * PLAYER_MULT
        while p.check < end:
            player, first = divmod(p.check - CS_PLAYERSKINS, PLAYER_MULT)
            next_player = CS_PLAYERSKINS + (player + 1) * PLAYER_MULT
            userinfo = configstrings[CS_PLAYERSKINS + player]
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
                if not self.check_or_download(name):
                    p.check = CS_PLAYERSKINS + player * PLAYER_MULT + n + 1
                    return False
            p.check = next_player
        return True

    def _check_configstrings(self) -> bool:
        """The files the configstrings name; False when a download started."""
        p = self
        cvars = self.client.engine.server.cvars
        cl = self.client.level
        if p.check == CS_MODELS:
            # the map
            p.check = CS_MODELS + 2  # 0 isn't used
            if cvars.allow_download_maps.value and not self.check_or_download(
                    cl.configstrings[CS_MODELS + 1]):
                return False
        if CS_MODELS <= p.check < CS_MODELS + MAX_MODELS:
            if not self._check_models():
                return False
            p.check = CS_SOUNDS
        if CS_SOUNDS <= p.check < CS_SOUNDS + MAX_SOUNDS:
            if cvars.allow_download_sounds.value and not self._check_named(
                    CS_SOUNDS, MAX_SOUNDS, "sound/{}", skip="*"):
                return False
            p.check = CS_IMAGES
        if CS_IMAGES <= p.check < CS_IMAGES + MAX_IMAGES:
            if not self._check_named(CS_IMAGES, MAX_IMAGES, "pics/{}.pcx"):
                return False
            p.check = CS_PLAYERSKINS
        if CS_PLAYERSKINS <= p.check < ENV_CNT and cvars.allow_download_players.value:
            return self._check_player_files()
        return True

    def _check_map_files(self) -> bool:
        """The sky's sides and the map's textures; False when a download started."""
        p = self
        cvars = self.client.engine.server.cvars
        allowed = cvars.allow_download.value and cvars.allow_download_maps.value
        if ENV_CNT < p.check < TEXTURE_CNT:
            if allowed:
                sky = self.client.level.configstrings[CS_SKY]
                while p.check < TEXTURE_CNT:
                    n = p.check - ENV_CNT - 1
                    p.check += 1
                    extension = "pcx" if n & 1 else "tga"
                    if not self.check_or_download(f"env/{sky}{SKY_SIDES[n // 2]}.{extension}"):
                        return False
            p.check = TEXTURE_CNT
        if p.check == TEXTURE_CNT:
            p.check = TEXTURE_CNT + 1
            p.texture = 0
        if p.check == TEXTURE_CNT + 1:
            if allowed:
                while p.texture < self.client.engine.collision.numtexinfo:
                    name = self.client.engine.collision.surfaces[p.texture].rname
                    p.texture += 1
                    if not self.check_or_download(f"textures/{name}.wal"):
                        return False
            p.check = DONE
        return True

    def _set_url_style(self) -> None:
        """The HTTP quirks for the fallback's iteration."""
        gamedir = self.client.level.gamedir[:MAX_QPATH - 1]
        if self.iteration == 0:
            # r1q2-style URLs
            self.client.http_downloads.quirks.gamedir = gamedir
        elif self.iteration == 1:
            # q2pro-style URLs, and another try with the file list
            self.client.http_downloads.quirks.gamedir = gamedir or protocol.BASEDIRNAME
            self.client.http_downloads.quirks.filelist = True
            self.gamedir_for_filelist = True
        elif self.iteration == 2:
            # UDP
            self.force_udp = True

    def request_next_download(self) -> None:
        """Checks the level's files from where the checks left off; when all are here, loads
        the level and tells the server to begin."""
        p = self
        cl = self.client.level
        cls = self.client.persistent
        self._set_url_style()
        if cls.state != state.ConnectionState.CONNECTED:
            return
        if not self.client.engine.server.cvars.allow_download.value and p.check < ENV_CNT:
            p.check = ENV_CNT
        if not self._check_configstrings():
            return
        if self.client.http_downloads.pending():
            return
        if self.client.http_downloads.quirks.error:
            # there were download errors: start over, the next way
            self.client.http_downloads.quirks.error = False
            p.iteration += 1
            p.reset()
            self.request_next_download()
            return

        # the configstrings' files are here
        if not p.dont_restart_texture_stage:
            p.check = ENV_CNT + 1
        collision = self.client.engine.collision
        _, map_checksum = collision.load_map(cl.configstrings[CS_MODELS + 1], True)
        # the server's is a signed int
        if map_checksum != text.parse_int(cl.configstrings[CS_MAPCHECKSUM]) & 0xFFFFFFFF:
            printing.error(ERR_DROP,
                           "Local map version differs from server: %s != '%s'\n",
                           map_checksum, cl.configstrings[CS_MAPCHECKSUM])
            return
        if not self._check_map_files() or self.client.http_downloads.pending():
            return

        p.finish_level()
        self.client.http_downloads.quirks.filelist = True
        self.client.parser.register_sounds()
        self.client.view.prep_refresh()
        # so ClientUserinfoChanged runs on a reconnect, and the skin is sent on
        self.client.engine.cvars.userinfo_modified = True
        cls.netchan.message.write_byte(protocol.ClcOp.STRINGCMD)
        cls.netchan.message.write_string(f"begin {p.spawncount}\n")
        cls.force_packet = True

    def download_command(self) -> None:
        """download <filename>: asks the server for a file."""
        if self.client.engine.commands.argc() != 2:
            printing.printf("Usage: download <filename>\n")
            return
        filename = self.client.engine.commands.arg(1)[:MAX_OSPATH - 1]
        if self._filtered(filename):
            return
        cls = self.client.persistent
        cls.download_name = filename
        printing.printf("Downloading %s\n", filename)
        cls.download_temp_name = text.strip_extension(filename) + ".tmp"
        cls.netchan.message.write_byte(protocol.ClcOp.STRINGCMD)
        cls.netchan.message.write_string(f"download {filename}")
        cls.download_number += 1

    def parse_download(self) -> None:
        """Reads svc_download: a block of the file being downloaded."""
        msg = self.client.engine.net_message
        cls = self.client.persistent
        p = self
        size = msg.read_short()
        percent = msg.read_byte()
        if size == -1:
            printing.printf("Server does not have this file.\n")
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
            self.request_next_download()
            return
        p.second_try = False

        if not cls.download:
            name = download_path(self.client.engine.filesystem, cls.download_temp_name)
            self.client.engine.filesystem.create_path(name)
            try:
                cls.download = open(name, "wb")
            except OSError:
                msg.readcount += size
                printing.printf("Failed to open %s\n", cls.download_temp_name)
                self.request_next_download()
                return
        cls.download.write(msg.data[msg.readcount:msg.readcount + size])
        msg.readcount += size

        if percent != 100:
            # ask for the next block
            cls.download_percent = percent
            cls.netchan.message.write_byte(protocol.ClcOp.STRINGCMD)
            cls.netchan.message.append_text("nextdl")
            cls.force_packet = True
            return
        cls.download.close()
        if not system.rename(download_path(self.client.engine.filesystem, cls.download_temp_name),
                             download_path(self.client.engine.filesystem, cls.download_name)):
            printing.printf("failed to rename.\n")
        cls.download = None
        cls.download_percent = 0
        # the next file, if any
        self.request_next_download()


def download_path(fs: "EngineFileSystem", name: str) -> str:
    """Where a downloaded file goes: players under baseq2, the rest in the game's directory."""
    if name[:7] == "players":
        return f"{protocol.BASEDIRNAME}/{name}"
    return f"{fs.gamedir}/{name}"


def refused(filename: str) -> str | None:
    """Why a file name may not be downloaded, or None."""
    if filename[:1] in (".", "/") or ":" in filename or ".." in filename:
        return ("Refusing to download a path containing '..' or ':' or starting with '.' "
                f"or '/': {filename}\n")
    for extension in REFUSED_EXTENSIONS:
        if extension in filename:
            return f"Refusing to download a path containing '{extension}': {filename}\n"
    return None


def _model_skins(fs: "EngineFileSystem", name: str) -> tuple[Any, bytes] | None:
    """An alias model's header and data, for its skins; None for others or bad ones."""
    _, data = fs.load_file(name)
    if data is None:
        return None
    data = bytes(data)
    if data[:4] != q2md2.MD2_IDENT:
        return None
    try:
        return q2md2.read_header(data), data
    except FormatError:
        return None


