"""gl3's 2D drawing (Yamagi's gl3_draw.c): pics, characters, fills, the
cinematic frame and the post-processing quad; textured rectangles with the
same texture are batched into one draw call. And the end of the frame.

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2016-2017 Daniel Gibson;
GPL version 2 or later.
"""

import ctypes
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import OpenGL.GL as GL

from client.refresh import ref_shared
from client.refresh.files import images as files_images
from client.refresh.gl3 import gl3_image, gl3_main, gl3_sdl, gl3_shaders
from client.refresh.gl3.header import local
from common import clientserver
from common.header import shared

UINT16_MAX = 65535
FLOAT_SIZE = 4

# the palette, (r, g, b, a) an entry (as files_pcx.load_palette gives it)
palette: list[tuple[int, int, int, int]] = [(0, 0, 0, 0)] * 256
draw_chars: Any = None  # the console's characters


@dataclass(slots=True)
class DrawStats:
    """The frame's draw calls and buffer uploads (gl3_show_draw_stats)."""

    num_3d_draws: int = 0
    num_2d_draws: int = 0
    num_buffer_vertex_data: int = 0
    num_buffer_uniforms: int = 0


@dataclass(slots=True)
class _Objects:
    vbo: int = 0  # shared by both vertex arrays
    ebo: int = 0
    vao: int = 0  # for textured drawing: x, y, s, t
    vao_color: int = 0  # for flat colours: x, y


@dataclass(slots=True)
class _Batch:
    """Consecutive textured rectangles with one texture, drawn in one call."""

    vertices: list[float] = field(default_factory=list)  # x, y, s, t each
    indices: list[int] = field(default_factory=list)
    texture: int = 0


stats = DrawStats()
_objects = _Objects()
_batch = _Batch()


def init_local() -> None:
    """Loads the characters and makes the vertex arrays for 2D drawing."""
    global draw_chars

    draw_chars = files_images.find_pic("conchars", gl3_image.GL3_FindImage)
    if draw_chars is None:
        clientserver.error(shared.ERR_FATAL,
                           "GL3_Draw_InitLocal: Couldn't load pics/conchars.pcx")
    state = gl3_main.gl3state
    # the attribute pointers' offsets must be c_void_p: PyOpenGL turns an int
    # into a pointer to a temporary
    _objects.vao = GL.glGenVertexArrays(1)
    GL.glBindVertexArray(_objects.vao)
    _objects.vbo = GL.glGenBuffers(1)
    local.GL3_BindVBO(_objects.vbo)
    _objects.ebo = GL.glGenBuffers(1)
    local.GL3_UseProgram(state.si2D.shaderProgram)
    stride = 4 * FLOAT_SIZE
    GL.glEnableVertexAttribArray(local.GL3_ATTRIB_POSITION)
    GL.glVertexAttribPointer(local.GL3_ATTRIB_POSITION, 2, GL.GL_FLOAT, GL.GL_FALSE, stride,
                             ctypes.c_void_p(0))
    GL.glEnableVertexAttribArray(local.GL3_ATTRIB_TEXCOORD)
    GL.glVertexAttribPointer(local.GL3_ATTRIB_TEXCOORD, 2, GL.GL_FLOAT, GL.GL_FALSE, stride,
                             ctypes.c_void_p(2 * FLOAT_SIZE))

    _objects.vao_color = GL.glGenVertexArrays(1)
    GL.glBindVertexArray(_objects.vao_color)
    local.GL3_BindVBO(_objects.vbo)
    local.GL3_UseProgram(state.si2Dcolor.shaderProgram)
    GL.glEnableVertexAttribArray(local.GL3_ATTRIB_POSITION)
    GL.glVertexAttribPointer(local.GL3_ATTRIB_POSITION, 2, GL.GL_FLOAT, GL.GL_FALSE,
                             2 * FLOAT_SIZE, ctypes.c_void_p(0))
    local.GL3_BindVAO(0)


def shutdown_local() -> None:
    GL.glDeleteBuffers(1, [_objects.ebo])
    GL.glDeleteBuffers(1, [_objects.vbo])
    GL.glDeleteVertexArrays(1, [_objects.vao])
    GL.glDeleteVertexArrays(1, [_objects.vao_color])
    _objects.ebo = _objects.vbo = _objects.vao = _objects.vao_color = 0
    _batch.vertices.clear()
    _batch.indices.clear()


def _upload_vertices(vertices: np.ndarray) -> None:
    # binding the vertex array doesn't bind its buffer: that is needed first
    local.GL3_BindVBO(_objects.vbo)
    GL.glBufferData(GL.GL_ARRAY_BUFFER, vertices.nbytes, vertices, GL.GL_STREAM_DRAW)


def flush_batch() -> None:
    """Draws the batched rectangles."""
    if not _batch.vertices:
        return
    if gl3_image.gl3_scrap_dirty:
        gl3_image.GL3_Scrap_Upload()
    local.GL3_UseProgram(gl3_main.gl3state.si2D.shaderProgram)
    gl3_image.GL3_Bind(_batch.texture)
    local.GL3_BindVAO(_objects.vao)
    _upload_vertices(np.array(_batch.vertices, dtype=np.float32))
    local.GL3_BindEBO(_objects.ebo)
    indices = np.array(_batch.indices, dtype=np.uint16)
    GL.glBufferData(GL.GL_ELEMENT_ARRAY_BUFFER, indices.nbytes, indices, GL.GL_STREAM_DRAW)
    GL.glDrawElements(GL.GL_TRIANGLES, len(indices), GL.GL_UNSIGNED_SHORT, ctypes.c_void_p(0))
    stats.num_buffer_vertex_data += 1
    stats.num_2d_draws += 1
    _batch.texture = 0
    _batch.vertices.clear()
    _batch.indices.clear()


def _rectangle(x: float, y: float, w: float, h: float, sl: float, tl: float, sh: float,
               th: float) -> tuple[float, ...]:
    """The corners as a strip: (x, y + h) with (sl, th), then (x, y),
    (x + w, y + h) and (x + w, y)."""
    return (x, y + h, sl, th,
            x, y, sl, tl,
            x + w, y + h, sh, th,
            x + w, y, sh, tl)


def _add_rectangle(texture: int, x: float, y: float, w: float, h: float, sl: float, tl: float,
                   sh: float, th: float) -> None:
    """A textured rectangle in the batch (drawn first if its texture differs)."""
    count = len(_batch.vertices) // 4
    if (_batch.texture != 0 and texture != _batch.texture) or count + 4 > UINT16_MAX:
        flush_batch()
        count = 0
    _batch.texture = texture
    _batch.vertices.extend(_rectangle(x, y, w, h, sl, tl, sh, th))
    _batch.indices.extend((count, count + 1, count + 2, count + 1, count + 3, count + 2))


def _draw_rectangle_now(x: float, y: float, w: float, h: float, sl: float, tl: float, sh: float,
                        th: float) -> None:
    """A rectangle with the texture bound now, after the batch (in order)."""
    flush_batch()
    if gl3_image.gl3_scrap_dirty:
        gl3_image.GL3_Scrap_Upload()
    local.GL3_BindVAO(_objects.vao)
    _upload_vertices(np.array(_rectangle(x, y, w, h, sl, tl, sh, th), dtype=np.float32))
    GL.glDrawArrays(GL.GL_TRIANGLE_STRIP, 0, 4)
    stats.num_buffer_vertex_data += 1
    stats.num_2d_draws += 1


def draw_char_scaled(x: int, y: int, num: int, scale: float) -> None:
    """An 8x8 character; one above the screen's top isn't drawn (the console
    scrolls off)."""
    coords = ref_shared.char_tex_coords(draw_chars, num)
    if coords is None or y <= -8:
        return
    size = 8 * scale
    _add_rectangle(draw_chars.texnum, x, y, size, size, *coords)


def draw_string_scaled(x: float, y: float, text: str, factor: float) -> None:
    """In the second (highlighted) half of the characters."""
    for char in text:
        draw_char_scaled(x, y, ord(char) ^ 0x80, factor)
        x += 8 * factor


def find_pic(name: str) -> Any:
    return files_images.find_pic(name, gl3_image.GL3_FindImage)


def pic_size(name: str) -> tuple[int, int]:
    """(-1, -1) if there's no such pic."""
    image = find_pic(name)
    return (-1, -1) if image is None else (image.width, image.height)


def _find_or_print(name: str) -> Any:
    image = find_pic(name)
    if image is None:
        clientserver.printf(f"Can't find pic: {name}\n")
    return image


def draw_stretch_pic(x: int, y: int, w: int, h: int, name: str) -> None:
    image = _find_or_print(name)
    if image is not None:
        _add_rectangle(image.texnum, x, y, w, h, image.sl, image.tl, image.sh, image.th)


def draw_pic_scaled(x: int, y: int, name: str, factor: float) -> None:
    image = _find_or_print(name)
    if image is not None:
        _add_rectangle(image.texnum, x, y, image.width * factor, image.height * factor,
                       image.sl, image.tl, image.sh, image.th)


def _set_color(rgba: tuple[float, float, float, float]) -> None:
    data = gl3_main.gl3state.uniCommonData
    data[local.UNICOMMON_COLOR:local.UNICOMMON_COLOR + 4] = rgba
    gl3_shaders.GL3_UpdateUBOCommon()


def draw_pic_scaled_col(x: int, y: int, name: str, factor: float, color: Any) -> None:
    """A pic tinted with color (only the crosshair: drawn at once, unbatched)."""
    image = _find_or_print(name)
    if image is None:
        return
    if gl3_image.gl3_scrap_dirty:
        gl3_image.GL3_Scrap_Upload()
    _set_color((color[0], color[1], color[2], 1.0))
    local.GL3_UseProgram(gl3_main.gl3state.si2Dtinted.shaderProgram)
    gl3_image.GL3_Bind(image.texnum)
    _draw_rectangle_now(x, y, image.width * factor, image.height * factor, image.sl, image.tl,
                        image.sh, image.th)
    _set_color((1, 1, 1, 1))


def draw_tile_clear(x: int, y: int, w: int, h: int, name: str) -> None:
    """Repeats a tile (64x64) over the rectangle, around a smaller view."""
    if w <= 0 or h <= 0:
        return
    image = find_pic(name)
    if image is None:
        clientserver.printf(f"GL3_Draw_TileClear(): Can't find pic: {name}\n")
        return
    if gl3_image.gl3_scrap_dirty:
        gl3_image.GL3_Scrap_Upload()
    for x2 in range(0, w, image.width):
        tile_w = w - x2 if x2 + image.width > w else image.width
        tile_sh = image.sl + (image.sh - image.sl) * (float(tile_w) / image.width)
        for y2 in range(0, h, image.height):
            tile_h = h - y2 if y2 + image.height > h else image.height
            tile_th = image.tl + (image.th - image.tl) * (float(tile_h) / image.height)
            _add_rectangle(image.texnum, x + x2, y + y2, tile_w, tile_h, image.sl, image.tl,
                           tile_sh, tile_th)


def draw_frame_buffer_object(x: int, y: int, w: int, h: int, texture: int, blend: Any) -> None:
    """The 3D view rendered to a texture, through the post-processing shader
    (the underwater warp, the screen blend)."""
    underwater = bool(gl3_main.r_newrefdef.rdflags & shared.RDF_UNDERWATER)
    state = gl3_main.gl3state
    shader = state.si2DpostProcessWater if underwater else state.si2DpostProcess
    local.GL3_UseProgram(shader.shaderProgram)
    gl3_image.GL3_Bind(texture)
    if underwater and shader.uniLmScalesOrTime != -1:
        GL.glUniform1f(shader.uniLmScalesOrTime, gl3_main.r_newrefdef.time)
    if shader.uniVblend != -1:
        GL.glUniform4fv(shader.uniVblend, 1, np.array(blend, dtype=np.float32))
    _draw_rectangle_now(x, y, w, h, 0, 1, 1, 0)


def _draw_color_rectangle(x: float, y: float, w: float, h: float,
                          rgba: tuple[float, float, float, float]) -> None:
    flush_batch()  # what is batched comes first
    data = gl3_main.gl3state.uniCommonData
    for i in range(4):
        data[local.UNICOMMON_COLOR + i] = rgba[i]
    gl3_shaders.GL3_UpdateUBOCommon()
    local.GL3_UseProgram(gl3_main.gl3state.si2Dcolor.shaderProgram)
    local.GL3_BindVAO(_objects.vao_color)
    _upload_vertices(np.array((x, y + h, x, y, x + w, y + h, x + w, y), dtype=np.float32))
    GL.glDrawArrays(GL.GL_TRIANGLE_STRIP, 0, 4)
    stats.num_buffer_vertex_data += 1
    stats.num_2d_draws += 1


def draw_fill(x: int, y: int, w: int, h: int, c: int) -> None:
    """A rectangle in palette colour c."""
    if c < 0 or c > 255:
        clientserver.error(shared.ERR_FATAL, "Draw_Fill: bad color")
    color = palette[c]
    _draw_color_rectangle(x, y, w, h, (color[0] * (1.0 / 255.0), color[1] * (1.0 / 255.0),
                                       color[2] * (1.0 / 255.0), 1.0))


def draw_flash(color: Any, x: float, y: float, w: float, h: float) -> None:
    """The screen blend (gl1's R_Flash), drawn in 2D after the view."""
    if gl3_main.gl_polyblend.value == 0:
        return
    flush_batch()  # without blending, as before
    GL.glEnable(GL.GL_BLEND)
    _draw_color_rectangle(x, y, w, h, (color[0], color[1], color[2], color[3]))
    GL.glDisable(GL.GL_BLEND)


def draw_fade_screen() -> None:
    draw_flash((0, 0, 0, 0.6), 0, 0, gl3_main.vid.width, gl3_main.vid.height)


def draw_stretch_raw(x: int, y: int, w: int, h: int, cols: int, rows: int, data: Any,
                     bits: int = 8) -> None:
    """A cinematic frame (8 bits through the cinematic palette, or 32 bit RGBA),
    in a texture made for it (only one a frame, for videos)."""
    gl3_image.GL3_Bind(0)
    if bits == 32:
        pixels = np.frombuffer(bytes(data[:cols * rows * 4]), dtype=np.uint8)
    else:
        # as bytes: given the uint32 array, PyOpenGL would make each a byte
        indices = np.frombuffer(bytes(data[:cols * rows]), dtype=np.uint8)
        pixels = gl3_main.gl3_rawpalette[indices].view(np.uint8)
    local.GL3_UseProgram(gl3_main.gl3state.si2D.shaderProgram)
    texture = GL.glGenTextures(1)
    local.GL3_SelectTMU(GL.GL_TEXTURE0)
    GL.glBindTexture(GL.GL_TEXTURE_2D, texture)
    GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, local.gl3_tex_solid_format, cols, rows, 0, GL.GL_RGBA,
                    GL.GL_UNSIGNED_BYTE, pixels)
    # gl_filter_min may be a mipmap filter, which a texture without mipmaps can't use
    texture_filter = (gl3_image.gl_filter_max if gl3_main.r_videos_unfiltered.value == 0
                      else GL.GL_NEAREST)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, texture_filter)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, texture_filter)
    _draw_rectangle_now(x, y, w, h, 0.0, 0.0, 1.0, 1.0)
    GL.glDeleteTextures(1, [texture])
    gl3_image.GL3_Bind(0)


def end_frame() -> None:
    """Draws what is batched (and the draw stats, gl3_show_draw_stats), and
    shows the frame."""
    flush_batch()
    # the stats are taken and cleared first, so the next frame's include
    # the stats' own drawing
    last = (stats.num_3d_draws, stats.num_2d_draws, stats.num_buffer_vertex_data,
            stats.num_buffer_uniforms)
    stats.num_3d_draws = stats.num_2d_draws = 0
    stats.num_buffer_vertex_data = stats.num_buffer_uniforms = 0
    if gl3_main.gl3_show_draw_stats.value:
        text = (f"3D drawcalls: {last[0]} - 2D drawcalls: {last[1]} - buffer vtx data: "
                f"{last[2]} - buffer uniforms: {last[3]}")[:127]
        draw_string_scaled(10, 5, text, 2.0)
        flush_batch()
    gl3_sdl.swap_window()
