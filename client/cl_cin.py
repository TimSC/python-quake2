"""Cinematics and still pictures shown full screen (Yamagi's cl_cin.c and cl_image.c).

A ``.cin`` file is a run of Huffman-compressed 8-bit frames, 14 a
second, with their palette changes and sound; ``Cinematic.play`` opens
one (from ``video/``), or a still picture (``pics/``, a .pcx, .tga, .jpg
or .png), and ``run`` and ``draw`` advance and show it each frame. When
it ends, the server is told to go on (``nextserver``).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass
from typing import Any

import numpy as np

from backends.unix import system
from client import cl_main, cl_screen
from client.header import client as client_h
from client.input import sdl2
from client.sound import ogg
from client.sound import sound as sound_c
from client.vid import vid
from common import clientserver, cvar, filesystem, movemsg, szone
from common.header import common as common_h
from common.header import shared
from common.shared import shared as shared_c
from q2data import FormatError
from q2data import cinematic as q2cinematic
from q2data import images as q2images

FRAME_RATE = 14  # cinematic frames a second
MAX_COMPRESSED = 0x20000
PCX_IDENT = (0x05 << 8) + 0x0A
STILL_EXTENSIONS = (".pcx", ".tga", ".jpg", ".png")
# the frame commands
PALETTE_CHANGE = 1
LAST_FRAME = 2
INT_MAX = 2147483647


@dataclass(slots=True)
class StillImage:
    pixels: bytes
    width: int
    height: int
    bits: int  # 8 (palette indices) or 32 (RGBA)
    palette: bytes | None = None  # a PCX's own 768-byte palette


def _decode_pcx(name: str, data: bytes) -> StillImage | None:
    try:
        image = q2images.load_pcx(data)
    except FormatError as err:
        clientserver.Com_Printf("%s: %s %s\n", "PCX_Decode", name, str(err))
        return None
    for warning in image.warnings:
        if warning == "possible size issues":
            clientserver.Com_Printf("%s: %s file has possible size issues.\n", "PCX_Decode", name)
        else:
            clientserver.Com_DPrintf("%s: %s %s\n", "PCX_Decode", name, warning)
    if not image.indexed:
        return StillImage(image.pixels.tobytes(), image.width, image.height, 32)
    palette = image.palette.tobytes() if image.palette is not None else None
    return StillImage(image.pixels.tobytes(), image.width, image.height, 8, palette)


def load_still(filename: str) -> StillImage | None:
    """A picture: an 8-bit PCX with its palette, or any image as RGBA."""
    length, raw = filesystem.FS_LoadFile(filename)
    if not raw or length <= 4:
        return None
    data = bytes(raw[:length])
    ident = shared_c.LittleSShort(data[0:2])
    if shared_c.COM_FileExtension(filename) == "pcx" and ident == PCX_IDENT:
        return _decode_pcx(filename, data)
    try:
        image = q2images.load_rgba(data)
    except FormatError as err:
        clientserver.Com_DPrintf("%s couldn't load data from %s: %s!\n",
                                 "SCR_LoadImageWithPalette", filename, str(err))
        return None
    return StillImage(image.pixels.tobytes(), image.width, image.height, 32)


def _read_long(file: Any) -> int:
    return shared_c.LittleLong(filesystem.FS_Read(4, file))


def letterbox(screen_width: int, screen_height: int, width: int,
              height: int) -> tuple[int, int, int, int]:
    """Where a picture goes keeping its aspect (cin_force43): x, y, width, height.

    The width is a multiple of 4, as the renderers want.
    """
    w = min(int(screen_height * width / height), screen_width) & ~3
    h = int(w * height / width)
    return int((screen_width - w) / 2), int((screen_height - h) / 2), w, h


class Cinematic:
    """The cinematic or still picture being shown."""

    def __init__(self) -> None:
        self.sound_rate = 0
        self.sound_width = 0  # bytes a sample
        self.sound_channels = 0
        self.width = 0
        self.height = 0
        self.color_bits = 8
        self.pic: bytes | None = None
        self.pic_pending: bytes | None = None
        self.huffman: q2cinematic.HuffmanTables | None = None
        self.restart_sound = False
        # when a key may skip it (keyboard input sets it; INT_MAX: not yet)
        self.abort_time = 0
        self.force43: Any = None  # the cin_force43 cvar (made by cl_main)

    def stop(self) -> None:
        cl = cl_main.cl
        cl.cinematic_time = 0  # done
        self.pic = None
        self.pic_pending = None
        if cl.cinematic_palette_active:
            vid.R_SetPalette(None)
            cl.cinematic_palette_active = False
        if cl.cinematic_file:
            filesystem.FS_FCloseFile(cl.cinematic_file)
            cl.cinematic_file = 0
        self.huffman = None
        # back down to 11 kHz sound if needed
        if self.restart_sound:
            self.restart_sound = False
            cl_main.snd_restart()

    @staticmethod
    def finish() -> None:
        """The cinematic ended or was skipped: tells the server to go on."""
        message = cl_main.cls.netchan.message
        movemsg.MSG_WriteByte(message, common_h.clc_ops_e.clc_stringcmd.value)
        szone.SZ_Print(message, f"nextserver {cl_main.cl.server_count}\n")

    def decompress(self, data: bytes) -> bytes:
        """A frame's pixels, from its Huffman-compressed data."""
        pixels, warnings = self.huffman.decompress(data)
        for warning in warnings:
            clientserver.Com_Printf("%s", warning)
        return pixels

    def _read_frame(self) -> bytes | None:
        """The next frame's pixels, playing its sound; None at the end."""
        cl = cl_main.cl
        file = cl.cinematic_file
        command = filesystem.FS_FRead(4, 1, file)
        if len(command) == 0:
            # one more chance
            command = filesystem.FS_FRead(4, 1, file)
        if len(command) != 4:
            return None
        command = shared_c.LittleLong(command)
        if command == LAST_FRAME:
            return None
        if command == PALETTE_CHANGE:
            cl.cinematic_palette = filesystem.FS_Read(768, file)
            cl.cinematic_palette_active = 0

        size = _read_long(file)
        if size > MAX_COMPRESSED or size < 1:
            clientserver.Com_Error(shared.ERR_DROP, "Bad compressed frame size")
        compressed = filesystem.FS_Read(size, file)

        # the frame's sound
        start = int(cl.cinematic_frame * self.sound_rate / FRAME_RATE)
        end = int((cl.cinematic_frame + 1) * self.sound_rate / FRAME_RATE)
        count = end - start
        samples = filesystem.FS_Read(count * self.sound_width * self.sound_channels, file)
        # 16-bit samples stay little-endian bytes, as S_RawSamples takes them
        sound_c.S_RawSamples(count, self.sound_rate, self.sound_width, self.sound_channels,
                             samples, cvar.Cvar_VariableValue("s_volume"))

        pixels = self.decompress(bytes(compressed[:size]))
        cl.cinematic_frame += 1
        return pixels

    def run(self) -> None:
        """Moves on to the frame due now."""
        cl = cl_main.cl
        cls = cl_main.cls
        if cl.cinematic_time <= 0:
            self.stop()
            return
        if cl.cinematic_frame == -1:
            return  # a still picture
        if cls.key_dest != client_h.KeyDest.GAME:
            # paused while the menu or console is up
            cl.cinematic_time = cls.realtime - cl.cinematic_frame * 1000 // FRAME_RATE
            return
        frame = int((cls.realtime - cl.cinematic_time) * float(FRAME_RATE) / 1000)
        if frame <= cl.cinematic_frame:
            return
        if frame > cl.cinematic_frame + 1:
            clientserver.Com_Printf("Dropped frame: %i > %i\n", frame, cl.cinematic_frame + 1)
            cl.cinematic_time = cls.realtime - cl.cinematic_frame * 1000 // FRAME_RATE
        self.pic = self.pic_pending
        self.pic_pending = self._read_frame()
        if not self.pic_pending:
            self.stop()
            self.finish()
            cl.cinematic_time = 1  # so the loading plaque has a black screen behind it
            cl_screen.begin_loading_plaque()
            cl.cinematic_time = 0

    @staticmethod
    def _darkest_color() -> int:
        """The darkest of the cinematic palette's first 255 colors."""
        palette = np.frombuffer(bytes(cl_main.cl.cinematic_palette[:765]), dtype=np.uint8)
        return int(np.argmin(palette.reshape(255, 3).astype(int).sum(axis=1)))

    def draw(self) -> bool:
        """Draws the cinematic; True if one is showing (so the view isn't drawn)."""
        cl = cl_main.cl
        if cl.cinematic_time <= 0:
            return False
        if cl_main.cls.key_dest == client_h.KeyDest.MENU:
            # a blank screen while the menu is up
            vid.R_SetPalette(None)
            cl.cinematic_palette_active = False
            return True
        if not cl.cinematic_palette_active:
            vid.R_SetPalette(cl.cinematic_palette)
            cl.cinematic_palette_active = True
        if not self.pic:
            return True

        screen_width, screen_height = vid.viddef.width, vid.viddef.height
        if self.force43.value and self.height and self.width:
            x, y, w, h = letterbox(screen_width, screen_height, self.width, self.height)
        else:
            x, y, w, h = 0, 0, screen_width, screen_height
        if not vid.vid_renderer:
            vid.vid_renderer = cvar.Cvar_Get("vid.vid_renderer", "gl1", shared.CVAR_ARCHIVE)
        if shared_c.Q_stricmp(vid.vid_renderer.string, "soft") == 0:
            color = self._darkest_color()
            # the software renderer needs its palette back for an RGBA picture
            if self.color_bits == 32:
                vid.R_SetPalette(None)
        else:
            color = 0
        # the borders
        if x > 0:
            vid.Draw_Fill(0, 0, x, screen_height, color)
        if x + w < screen_width:
            vid.Draw_Fill(x + w, 0, screen_width - (x + w), screen_height, color)
        if y > 0:
            vid.Draw_Fill(x, 0, w, y, color)
        if y + h < screen_height:
            vid.Draw_Fill(x, y + h, w, screen_height - (y + h), color)
        vid.Draw_StretchRaw(x, y, w, h, self.width, self.height, self.pic, self.color_bits)
        return True

    def _show_still(self, name: str, extension: str) -> None:
        """A still picture: the high color ones first (r_retexturing), then the named one."""
        cl = cl_main.cl
        base = name[:len(name) - len(extension)]
        candidates = []
        if cvar.Cvar_Get("r_retexturing", "1", shared.CVAR_ARCHIVE).value:
            candidates = ["tga", "png", "jpg"]
        candidates.append(extension[1:])
        still = None
        palette = None
        for candidate in candidates:
            still = load_still(f"{base}.{candidate}"[:255])
            if still is not None:
                palette = still.palette
                break
        cl.cinematic_frame = -1
        cl.cinematic_time = 1
        cl_screen.end_loading_plaque()
        cl_main.cls.state = client_h.ConnectionState.ACTIVE
        if still is None:
            self.pic = None
            clientserver.Com_Printf("%s not found.\n", name)
            cl.cinematic_time = 0
            return
        self.pic = still.pixels[:still.height * still.width * still.bits // 8]
        self.width, self.height, self.color_bits = still.width, still.height, still.bits
        if palette:
            cl.cinematic_palette = palette[:768]

    def play(self, name: str) -> None:
        """Starts a cinematic (``video/<name>``) or a still picture (``pics/<name>``)."""
        cl = cl_main.cl
        sdl2.flush_queue()
        self.abort_time = INT_MAX
        # no background music
        ogg.OGG_Stop()
        cl.cinematic_frame = 0
        dot = name.find(".")
        extension = name[dot:] if dot >= 0 else ""
        if extension in STILL_EXTENSIONS:
            self._show_still(f"pics/{name}"[:shared.MAX_OSPATH - 1], extension)
            return

        _, cl.cinematic_file = filesystem.FS_FOpenFile(f"video/{name}"[:shared.MAX_OSPATH - 1],
                                                       False)
        if not cl.cinematic_file:
            self.finish()
            cl.cinematic_time = 0  # done
            return
        cl_screen.end_loading_plaque()
        self.color_bits = 8
        cl_main.cls.state = client_h.ConnectionState.ACTIVE
        file = cl.cinematic_file
        self.width = _read_long(file)
        self.height = _read_long(file)
        self.sound_rate = _read_long(file)
        self.sound_width = _read_long(file)
        self.sound_channels = _read_long(file)
        counts = filesystem.FS_Read(q2cinematic.COUNTS_SIZE, file)
        self.huffman = q2cinematic.HuffmanTables(np.frombuffer(
            bytes(counts).ljust(q2cinematic.COUNTS_SIZE, b"\0"), dtype=np.uint8))
        cl.cinematic_frame = 0
        self.pic = self._read_frame()
        cl.cinematic_time = system.Sys_Milliseconds()


# the client's cinematic (one client per process)
cinematic = Cinematic()
