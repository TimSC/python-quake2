"""gl1's 2D drawing (Yamagi's gl1_draw.c): pics, characters, tiles, fills,
the fade and the cinematic frame. Most go through the draw buffer; the rest
are drawn at once, after what is buffered.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL

from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.files import images as files_images
from quake2.client.renderer.gl1 import buffer as gl1_buffer
from quake2.client.renderer.gl1 import image as gl1_image
from quake2.client.renderer.gl1 import scrap
from quake2.engine import printing
from quake2.shared import shared

if TYPE_CHECKING:
    pass


def _draw_quad_now(x: float, y: float, w: float, h: float,
                   tex_coords: tuple[float, float, float, float] | None) -> None:
    """A rectangle drawn at once (textured with the bound texture, unless
    tex_coords is None)."""
    vertices = np.array([x, y, x + w, y, x + w, y + h, x, y + h], dtype=np.float32)
    GL.glEnableClientState(GL.GL_VERTEX_ARRAY)
    GL.glVertexPointer(2, GL.GL_FLOAT, 0, vertices)
    if tex_coords is not None:
        sl, tl, sh, th = tex_coords
        tex = np.array([sl, tl, sh, tl, sh, th, sl, th], dtype=np.float32)
        GL.glEnableClientState(GL.GL_TEXTURE_COORD_ARRAY)
        GL.glTexCoordPointer(2, GL.GL_FLOAT, 0, tex)
    GL.glDrawArrays(GL.GL_TRIANGLE_FAN, 0, 4)
    GL.glDisableClientState(GL.GL_VERTEX_ARRAY)
    if tex_coords is not None:
        GL.glDisableClientState(GL.GL_TEXTURE_COORD_ARRAY)


def _resample_256(indices: np.ndarray, palette: np.ndarray, cols: int, rows: int,
                  hscale: float) -> np.ndarray:
    """The frame squeezed into 256x256 RGBA, for GL without non-power-of-two
    textures: rows by hscale, each row's 256 columns at the C's fixed point
    steps; rows past the frame stay 0 (reading past its end fails, where the
    C reads on)."""
    out = np.zeros((256, 256), dtype=np.uint32)
    step = cols * 0x10000 // 256
    columns = ((step >> 1) + np.arange(256) * step) >> 16
    for i in range(256):
        row = int(i * hscale)
        if row > rows:
            break
        out[i] = palette[indices[cols * row + columns]]
    return out


class Drawing:
    """The renderer's methods: 2D drawing: pictures, characters, fills and raw images."""

    def init_local(self) -> None:
        self.draw_chars = files_images.find_pic("conchars", self.find_image)
        if not self.draw_chars:
            printing.error(shared.ERR_FATAL, "Draw_InitLocal: Couldn't load pics/conchars.pcx")

    def _update_scraps(self) -> None:
        """Uploads the scraps that changed. 2D isn't filtered by default
        (r_2D_unfiltered), nor are the first scraps; the others are, with
        gl_filter_max (gl_filter_min may be a mipmap filter, and the scraps
        have no mipmaps)."""
        unfiltered = self.cvars.r_2d_unfiltered.value != 0.0
        for texnum in range(scrap.MAX_SCRAPS):
            texels = self.scraps.take_upload(texnum)
            if texels is None:
                continue
            self.bind(gl1_image.TEXNUM_SCRAPS + texnum)
            self.upload_32(bytearray(texels), scrap.SCRAP_WIDTH, scrap.SCRAP_HEIGHT,
                           False)
            if unfiltered or texnum < scrap.MAX_SCRAPS_NOLERP:
                texture_filter = GL.GL_NEAREST
            else:
                texture_filter = self.filter_max
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, texture_filter)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, texture_filter)

    def _buffer_quad(self, image: Any, x: float, y: float, right: float, bottom: float,
                     sl: float,
                     tl: float, sh: float, th: float) -> None:
        if image.scrap:
            self._update_scraps()
        buffer = self.buffer
        buffer.update(gl1_buffer.BufferType.TWO_D, image.texnum, 0, 0, 1)
        buffer.add_2d_quad(x, y, right, bottom, sl, tl, sh, th)

    def draw_char_scaled(self, x: int, y: int, num: int, scale: float) -> None:
        """An 8x8 character; one above the screen's top isn't drawn (the console
        scrolls off)."""
        coords = ref_shared.char_tex_coords(self.draw_chars, num)
        if coords is None or y <= -8:
            return
        size = 8 * scale
        self._buffer_quad(self.draw_chars, x, y, x + size, y + size, *coords)

    def find_pic(self, name: str) -> Any:
        return files_images.find_pic(name, self.find_image)

    def pic_size(self, name: str) -> tuple[int, int]:
        """(-1, -1) if there's no such pic."""
        image = self.find_pic(name)
        return (-1, -1) if not image else (image.width, image.height)

    def draw_stretch_pic(self, x: int, y: int, w: int, h: int, name: str) -> None:
        image = self.find_pic(name)
        if not image:
            printing.printf(f"RDraw_StretchPic(): Can't find pic: {name}\n")
            return
        self._buffer_quad(image, x, y, x + w, y + h, image.sl, image.tl, image.sh, image.th)

    def draw_pic_scaled(self, x: int, y: int, name: str, factor: float) -> None:
        """Pics in the scraps are buffered; the others are drawn at once."""
        image = self.find_pic(name)
        if not image:
            printing.printf(f"Can't find pic: {name}\n")
            return
        w, h = image.width * factor, image.height * factor
        coords = (image.sl, image.tl, image.sh, image.th)
        if gl1_image.TEXNUM_SCRAPS <= image.texnum < gl1_image.TEXNUM_IMAGES:
            self._buffer_quad(image, x, y, x + w, y + h, *coords)
            return
        if image.scrap:
            self._update_scraps()
        self.buffer.apply()  # in order
        self.bind(image.texnum)
        _draw_quad_now(x, y, w, h, coords)

    def draw_pic_scaled_col(self, x: int, y: int, name: str, factor: float,
                            color: Any) -> None:
        """A pic tinted with color, drawn at once."""
        image = self.find_pic(name)
        if not image:
            printing.printf(f"Can't find pic: {name}\n")
            return
        if image.scrap:
            self._update_scraps()
        self.buffer.apply()
        self.tex_env(GL.GL_MODULATE)
        GL.glColor4f(color[0], color[1], color[2], 1)
        self.bind(image.texnum)
        _draw_quad_now(x, y, image.width * factor, image.height * factor,
                       (image.sl, image.tl, image.sh, image.th))
        GL.glColor4f(1, 1, 1, 1)
        self.tex_env(GL.GL_REPLACE)

    def draw_tile_clear(self, x: int, y: int, w: int, h: int, name: str) -> None:
        """Repeats a tile (64x64) over the rectangle, around a smaller view."""
        image = self.find_pic(name)
        if not image:
            printing.printf(f"RDraw_TileClear(): Can't find pic: {name}\n")
            return
        if image.scrap:
            self._update_scraps()
        buffer = self.buffer
        buffer.update(gl1_buffer.BufferType.TWO_D, image.texnum, 0, 0, 1)
        for x2 in range(0, w, image.width):
            next_x = min(x + x2 + image.width, x + w)
            tile_sh = image.sl + (image.sh - image.sl) * ((next_x - (x + x2)) / image.width)
            for y2 in range(0, h, image.height):
                next_y = min(y + y2 + image.height, y + h)
                tile_th = image.tl + (image.th - image.tl) * ((next_y - (y + y2)) / image.height)
                buffer.add_2d_quad(x + x2, y + y2, next_x, next_y, image.sl, image.tl, tile_sh,
                                   tile_th)

    def draw_fill(self, x: int, y: int, w: int, h: int, c: int) -> None:
        """A rectangle in palette colour c."""
        if c < 0 or c > 255:
            printing.error(shared.ERR_FATAL, "RDraw_Fill: bad color")
            return
        GL.glDisable(GL.GL_TEXTURE_2D)
        color = self.palette[c]
        GL.glColor4f(color[0] / 255.0, color[1] / 255.0, color[2] / 255.0, 1)
        _draw_quad_now(x, y, w, h, None)
        GL.glColor4f(1, 1, 1, 1)
        GL.glEnable(GL.GL_TEXTURE_2D)

    def draw_fade_screen(self) -> None:
        self.buffer.apply()  # what is to be faded
        GL.glEnable(GL.GL_BLEND)
        GL.glDisable(GL.GL_TEXTURE_2D)
        GL.glColor4f(0, 0, 0, 0.8)
        _draw_quad_now(0, 0, self.vid.width, self.vid.height, None)
        GL.glColor4f(1, 1, 1, 1)
        GL.glEnable(GL.GL_TEXTURE_2D)
        GL.glDisable(GL.GL_BLEND)

    def draw_stretch_raw(self, x: int, y: int, w: int, h: int, cols: int, rows: int,
                         data: Any,
                         bits: int = 8) -> None:
        """A cinematic frame (8 bits through the cinematic palette, or 32 bit RGBA)."""
        self.bind(0)
        config = self.config
        full = config.npot_textures or rows <= 256 or bits == 32
        if full:
            tex = (0.0, 0.0, 1.0, 1.0)
            hscale = 1.0
        else:
            # in a 256x256 texture, rows scaled by hscale; half a texel in from the edges
            hscale = rows / 256.0
            bottom = rows * hscale / 256 - 1.0 / 512.0
            tex = (1.0 / 512.0, 1.0 / 512.0, 511.0 / 512.0, bottom)

        if config.paletted_texture and bits != 32:
            # GL_EXT_paletted_texture: no current driver has it, so it isn't ported
            raise NotImplementedError("paletted textures")
        solid = self.tex_solid_format
        if bits == 32:
            GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, solid, cols, rows, 0, GL.GL_RGBA,
                            GL.GL_UNSIGNED_BYTE, bytes(data))
        else:
            raw_palette = np.array(self.raw_palette, dtype=np.uint32)
            indices = np.frombuffer(bytes(data), dtype=np.uint8)
            if full:
                # the frame as it is: 320x240 text in videos stays readable
                image = raw_palette[indices[:cols * rows]]
                GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, solid, cols, rows, 0, GL.GL_RGBA,
                                GL.GL_UNSIGNED_BYTE, image.view(np.uint8))
            else:
                image = _resample_256(indices, raw_palette, cols, rows, hscale)
                GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, solid, 256, 256, 0, GL.GL_RGBA,
                                GL.GL_UNSIGNED_BYTE, image.view(np.uint8))

        # gl_filter_min may be a mipmap filter, which a texture without mipmaps can't use
        texture_filter = (self.filter_max if self.cvars.r_videos_unfiltered.value == 0
                          else GL.GL_NEAREST)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, texture_filter)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, texture_filter)
        _draw_quad_now(x, y, w, h, tex)
