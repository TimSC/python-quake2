"""Cinematics and still pictures shown full screen (Yamagi's cl_cin.c and cl_image.c).

A ``.cin`` file is a run of Huffman-compressed 8-bit frames, 14 a
second, with their palette changes and sound; ``Cinematic.play`` opens
one (from ``video/``), or a still picture (``pics/``, a .pcx, .tga, .jpg
or .png), and ``run`` and ``draw`` advance and show it each frame. When
it ends, the server is told to go on (``nextserver``).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from q2data import FormatError, pictures
from q2data import cinematic as q2cinematic
from q2data import pcx as q2pcx
from quake2.client import state
from quake2.client.input import sdl2
from quake2.client.vid import vid
from quake2.engine import printing, protocol
from quake2.engine.protocol import ERR_DROP, ERR_FATAL
from quake2.platform import system
from quake2.shared import text
from quake2.shared.game_api import CVAR_ARCHIVE
from quake2.shared.limits import MAX_OSPATH

if TYPE_CHECKING:
    from quake2.client.main import Client
    from quake2.engine.filesystem import EngineFileSystem

FRAME_RATE = q2cinematic.FRAMES_PER_SECOND
STILL_EXTENSIONS = (".pcx", ".tga", ".jpg", ".png")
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
        image = q2pcx.load_pcx(data)
    except FormatError as err:
        printing.printf("%s: %s %s\n", "PCX_Decode", name, str(err))
        return None
    for warning in image.warnings:
        if warning == "possible size issues":
            printing.printf("%s: %s file has possible size issues.\n", "PCX_Decode", name)
        else:
            printing.dprintf("%s: %s %s\n", "PCX_Decode", name, warning)
    if not image.indexed:
        return StillImage(image.pixels.tobytes(), image.width, image.height, 32)
    palette = image.palette.tobytes() if image.palette is not None else None
    return StillImage(image.pixels.tobytes(), image.width, image.height, 8, palette)


def load_still(fs: "EngineFileSystem", filename: str) -> StillImage | None:
    """A picture: an 8-bit PCX with its palette, or any image as RGBA."""
    length, raw = fs.load_file(filename)
    if not raw or length <= 4:
        return None
    data = bytes(raw[:length])
    if text.file_extension(filename) == "pcx" and q2pcx.is_pcx(data):
        return _decode_pcx(filename, data)
    try:
        image = pictures.load_picture(data)
    except FormatError as err:
        printing.dprintf("%s couldn't load data from %s: %s!\n",
                                 "SCR_LoadImageWithPalette", filename, str(err))
        return None
    return StillImage(image.pixels.tobytes(), image.width, image.height, 32)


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

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        self.sound_rate = 0
        self.sound_width = 0  # bytes a sample
        self.sound_channels = 0
        self.width = 0
        self.height = 0
        self.color_bits = 8
        self.pic: bytes | None = None
        self.pic_pending: bytes | None = None
        self.reader: q2cinematic.CinematicReader | None = None
        self.restart_sound = False
        # when a key may skip it (keyboard input sets it; INT_MAX: not yet)
        self.abort_time = 0
        self.force43: Any = None  # the cin_force43 cvar (made by cl_main)

    def stop(self) -> None:
        cl = self.client.level
        cl.cinematic_time = 0  # done
        self.pic = None
        self.pic_pending = None
        if cl.cinematic_palette_active:
            vid.set_palette(None)
            cl.cinematic_palette_active = False
        if cl.cinematic_file:
            self.engine.filesystem.close_file(cl.cinematic_file)
            cl.cinematic_file = 0
        self.reader = None
        # back down to 11 kHz sound if needed
        if self.restart_sound:
            self.restart_sound = False
            self.client.snd_restart()

    def finish(self) -> None:
        """The cinematic ended or was skipped: tells the server to go on."""
        message = self.client.persistent.netchan.message
        message.write_byte(protocol.ClcOp.STRINGCMD)
        message.append_text(f"nextserver {self.client.level.server_count}\n")

    def _read_frame(self) -> bytes | None:
        """The next frame's pixels, playing its sound; None at the end."""
        cl = self.client.level
        frame = self._next_frame()
        if frame is None:
            return None
        if frame.palette is not None:
            cl.cinematic_palette = frame.palette.tobytes()
            cl.cinematic_palette_active = 0
        # 16-bit samples stay little-endian bytes, as S_RawSamples takes them
        count = q2cinematic.frame_sample_count(cl.cinematic_frame, self.sound_rate)
        self.client.sound.raw_samples(count, self.sound_rate, self.sound_width,
                                      self.sound_channels,
                                   frame.samples, self.engine.cvars.value("s_volume"))
        for warning in frame.warnings:
            printing.printf("%s", warning)
        cl.cinematic_frame += 1
        return frame.pixels.tobytes()

    def _next_frame(self) -> q2cinematic.CinematicFrame | None:
        try:
            return self.reader.next_frame()
        except FormatError as err:
            self._read_error(err)
            return None

    def _read_error(self, err: FormatError) -> None:
        """Quake II's errors for a bad cinematic: a frame size out of range
        drops to the console; the file ending mid-frame is fatal (FS_Read)."""
        if str(err) == "Bad compressed frame size":
            printing.error(ERR_DROP, "Bad compressed frame size")
        name = self.engine.filesystem.handle(self.client.level.cinematic_file).name
        printing.error(ERR_FATAL, "%s: 0 bytes read from '%s'", "FS_Read", name)

    def run(self) -> None:
        """Moves on to the frame due now."""
        cl = self.client.level
        cls = self.client.persistent
        if cl.cinematic_time <= 0:
            self.stop()
            return
        if cl.cinematic_frame == -1:
            return  # a still picture
        if cls.key_dest != state.KeyDest.GAME:
            # paused while the menu or console is up
            cl.cinematic_time = cls.realtime - cl.cinematic_frame * 1000 // FRAME_RATE
            return
        frame = int((cls.realtime - cl.cinematic_time) * float(FRAME_RATE) / 1000)
        if frame <= cl.cinematic_frame:
            return
        if frame > cl.cinematic_frame + 1:
            printing.printf("Dropped frame: %i > %i\n", frame, cl.cinematic_frame + 1)
            cl.cinematic_time = cls.realtime - cl.cinematic_frame * 1000 // FRAME_RATE
        self.pic = self.pic_pending
        self.pic_pending = self._read_frame()
        if not self.pic_pending:
            self.stop()
            self.finish()
            cl.cinematic_time = 1  # so the loading plaque has a black screen behind it
            self.client.screen.begin_loading_plaque()
            cl.cinematic_time = 0

    def _darkest_color(self) -> int:
        """The darkest of the cinematic palette's first 255 colors."""
        palette = np.frombuffer(bytes(self.client.level.cinematic_palette[:765]), dtype=np.uint8)
        return int(np.argmin(palette.reshape(255, 3).astype(int).sum(axis=1)))

    def draw(self) -> bool:
        """Draws the cinematic; True if one is showing (so the view isn't drawn)."""
        cl = self.client.level
        if cl.cinematic_time <= 0:
            return False
        if self.client.persistent.key_dest == state.KeyDest.MENU:
            # a blank screen while the menu is up
            vid.set_palette(None)
            cl.cinematic_palette_active = False
            return True
        if not cl.cinematic_palette_active:
            vid.set_palette(cl.cinematic_palette)
            cl.cinematic_palette_active = True
        if not self.pic:
            return True

        screen_width, screen_height = vid.display.width, vid.display.height
        if self.force43.value and self.height and self.width:
            x, y, w, h = letterbox(screen_width, screen_height, self.width, self.height)
        else:
            x, y, w, h = 0, 0, screen_width, screen_height
        if text.caseless_equal(vid.renderer_cvar(self.engine.cvars).string, "soft"):
            color = self._darkest_color()
            # the software renderer needs its palette back for an RGBA picture
            if self.color_bits == 32:
                vid.set_palette(None)
        else:
            color = 0
        # the borders
        if x > 0:
            vid.draw_fill(0, 0, x, screen_height, color)
        if x + w < screen_width:
            vid.draw_fill(x + w, 0, screen_width - (x + w), screen_height, color)
        if y > 0:
            vid.draw_fill(x, 0, w, y, color)
        if y + h < screen_height:
            vid.draw_fill(x, y + h, w, screen_height - (y + h), color)
        vid.draw_stretch_raw(x, y, w, h, self.width, self.height, self.pic, self.color_bits)
        return True

    def _show_still(self, name: str, extension: str) -> None:
        """A still picture: the high color ones first (r_retexturing), then the named one."""
        cl = self.client.level
        base = name[:len(name) - len(extension)]
        candidates = []
        if self.engine.cvars.get("r_retexturing", "1", CVAR_ARCHIVE).value:
            candidates = ["tga", "png", "jpg"]
        candidates.append(extension[1:])
        still = None
        palette = None
        for candidate in candidates:
            still = load_still(self.engine.filesystem, f"{base}.{candidate}"[:255])
            if still is not None:
                palette = still.palette
                break
        cl.cinematic_frame = -1
        cl.cinematic_time = 1
        self.client.screen.end_loading_plaque()
        self.client.persistent.state = state.ConnectionState.ACTIVE
        if still is None:
            self.pic = None
            printing.printf("%s not found.\n", name)
            cl.cinematic_time = 0
            return
        self.pic = still.pixels[:still.height * still.width * still.bits // 8]
        self.width, self.height, self.color_bits = still.width, still.height, still.bits
        if palette:
            cl.cinematic_palette = palette[:768]

    def play(self, name: str) -> None:
        """Starts a cinematic (``video/<name>``) or a still picture (``pics/<name>``)."""
        cl = self.client.level
        sdl2.backend.flush_queue()
        self.abort_time = INT_MAX
        # no background music
        self.client.music.stop()
        cl.cinematic_frame = 0
        dot = name.find(".")
        extension = name[dot:] if dot >= 0 else ""
        if extension in STILL_EXTENSIONS:
            self._show_still(f"pics/{name}"[:MAX_OSPATH - 1], extension)
            return

        _, cl.cinematic_file = self.engine.filesystem.open_file(f"video/{name}"[:MAX_OSPATH - 1],
                                                       False)
        if not cl.cinematic_file:
            self.finish()
            cl.cinematic_time = 0  # done
            return
        self.client.screen.end_loading_plaque()
        self.color_bits = 8
        self.client.persistent.state = state.ConnectionState.ACTIVE
        file = cl.cinematic_file
        try:
            self.reader = q2cinematic.CinematicReader(
                lambda size: self.engine.filesystem.read_chunks(size, 1, file))
        except FormatError as err:
            self._read_error(err)
            return
        header = self.reader.header
        self.width, self.height = header.width, header.height
        self.sound_rate = header.sound_rate
        self.sound_width, self.sound_channels = header.sound_width, header.sound_channels
        cl.cinematic_frame = 0
        self.pic = self._read_frame()
        cl.cinematic_time = system.milliseconds()


