"""gl3's 2D drawing (Yamagi's gl3_draw.c): pics, characters, fills, the
cinematic frame and the post-processing quad; textured rectangles with the
same texture are batched into one draw call. And the end of the frame.

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2016-2017 Daniel Gibson;
GPL version 2 or later.
"""

import ctypes
import functools
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL

from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.files import images as files_images
from quake2.client.renderer.gl3 import image as gl3_image
from quake2.client.renderer.gl3 import sdl, shaders
from quake2.client.renderer.gl3 import state as local
from quake2.engine import printing, shared

if TYPE_CHECKING:
    from quake2.client.renderer.gl3.main import Gl3Renderer

UINT16_MAX = 65535
FLOAT_SIZE = 4


@dataclass(slots=True)
class DrawStats:
    """The frame's draw calls and buffer uploads (gl3_show_draw_stats)."""

    num_3d_draws: int = 0
    num_2d_draws: int = 0
    num_buffer_vertex_data: int = 0
    num_buffer_uniforms: int = 0


@dataclass(slots=True)
class Objects:
    vbo: int = 0  # shared by both vertex arrays
    ebo: int = 0
    vao: int = 0  # for textured drawing: x, y, s, t
    vao_color: int = 0  # for flat colours: x, y


@dataclass(slots=True)
class Batch2D:
    """Consecutive textured rectangles with one texture, drawn in one call."""

    vertices: list[float] = field(default_factory=list)  # x, y, s, t each
    indices: list[int] = field(default_factory=list)
    texture: int = 0


def init_local(r: "Gl3Renderer") -> None:
    """Loads the characters and makes the vertex arrays for 2D drawing."""

    r.draw_chars = files_images.find_pic("conchars", functools.partial(gl3_image.find_image, r))
    if r.draw_chars is None:
        printing.error(shared.ERR_FATAL,
                       "GL3_Draw_InitLocal: Couldn't load pics/conchars.pcx")
    state = r.state
    # the attribute pointers' offsets must be c_void_p: PyOpenGL turns an int
    # into a pointer to a temporary
    r.draw_objects.vao = GL.glGenVertexArrays(1)
    GL.glBindVertexArray(r.draw_objects.vao)
    r.draw_objects.vbo = GL.glGenBuffers(1)
    state.bind_vbo(r.draw_objects.vbo)
    r.draw_objects.ebo = GL.glGenBuffers(1)
    state.use_program(state.shaders.two_d.program)
    stride = 4 * FLOAT_SIZE
    GL.glEnableVertexAttribArray(local.Attribute.POSITION)
    GL.glVertexAttribPointer(local.Attribute.POSITION, 2, GL.GL_FLOAT, GL.GL_FALSE, stride,
                             ctypes.c_void_p(0))
    GL.glEnableVertexAttribArray(local.Attribute.TEX_COORD)
    GL.glVertexAttribPointer(local.Attribute.TEX_COORD, 2, GL.GL_FLOAT, GL.GL_FALSE, stride,
                             ctypes.c_void_p(2 * FLOAT_SIZE))

    r.draw_objects.vao_color = GL.glGenVertexArrays(1)
    GL.glBindVertexArray(r.draw_objects.vao_color)
    state.bind_vbo(r.draw_objects.vbo)
    state.use_program(state.shaders.two_d_color.program)
    GL.glEnableVertexAttribArray(local.Attribute.POSITION)
    GL.glVertexAttribPointer(local.Attribute.POSITION, 2, GL.GL_FLOAT, GL.GL_FALSE,
                             2 * FLOAT_SIZE, ctypes.c_void_p(0))
    state.bind_vao(0)


def shutdown_local(r: "Gl3Renderer") -> None:
    GL.glDeleteBuffers(1, [r.draw_objects.ebo])
    GL.glDeleteBuffers(1, [r.draw_objects.vbo])
    GL.glDeleteVertexArrays(1, [r.draw_objects.vao])
    GL.glDeleteVertexArrays(1, [r.draw_objects.vao_color])
    r.draw_objects.ebo = r.draw_objects.vbo = r.draw_objects.vao = r.draw_objects.vao_color = 0
    r.batch_2d.vertices.clear()
    r.batch_2d.indices.clear()


def _upload_vertices(r: "Gl3Renderer", vertices: np.ndarray) -> None:
    # binding the vertex array doesn't bind its buffer: that is needed first
    r.state.bind_vbo(r.draw_objects.vbo)
    GL.glBufferData(GL.GL_ARRAY_BUFFER, vertices.nbytes, vertices, GL.GL_STREAM_DRAW)


def flush_batch(r: "Gl3Renderer") -> None:
    """Draws the batched rectangles."""
    if not r.batch_2d.vertices:
        return
    if r.scrap_dirty:
        gl3_image.scrap_upload(r)
    r.state.use_program(r.state.shaders.two_d.program)
    gl3_image.bind(r, r.batch_2d.texture)
    r.state.bind_vao(r.draw_objects.vao)
    _upload_vertices(r, np.array(r.batch_2d.vertices, dtype=np.float32))
    r.state.bind_ebo(r.draw_objects.ebo)
    indices = np.array(r.batch_2d.indices, dtype=np.uint16)
    GL.glBufferData(GL.GL_ELEMENT_ARRAY_BUFFER, indices.nbytes, indices, GL.GL_STREAM_DRAW)
    GL.glDrawElements(GL.GL_TRIANGLES, len(indices), GL.GL_UNSIGNED_SHORT, ctypes.c_void_p(0))
    r.draw_stats.num_buffer_vertex_data += 1
    r.draw_stats.num_2d_draws += 1
    r.batch_2d.texture = 0
    r.batch_2d.vertices.clear()
    r.batch_2d.indices.clear()


def _rectangle(x: float, y: float, w: float, h: float, sl: float, tl: float, sh: float,
               th: float) -> tuple[float, ...]:
    """The corners as a strip: (x, y + h) with (sl, th), then (x, y),
    (x + w, y + h) and (x + w, y)."""
    return (x, y + h, sl, th,
            x, y, sl, tl,
            x + w, y + h, sh, th,
            x + w, y, sh, tl)


def _add_rectangle(r: "Gl3Renderer", texture: int, x: float, y: float, w: float, h: float,
                   sl: float, tl: float,
                   sh: float, th: float) -> None:
    """A textured rectangle in the batch (drawn first if its texture differs)."""
    count = len(r.batch_2d.vertices) // 4
    if (r.batch_2d.texture != 0 and texture != r.batch_2d.texture) or count + 4 > UINT16_MAX:
        flush_batch(r)
        count = 0
    r.batch_2d.texture = texture
    r.batch_2d.vertices.extend(_rectangle(x, y, w, h, sl, tl, sh, th))
    r.batch_2d.indices.extend((count, count + 1, count + 2, count + 1, count + 3, count + 2))


def _draw_rectangle_now(r: "Gl3Renderer", x: float, y: float, w: float, h: float, sl: float,
                        tl: float, sh: float,
                        th: float) -> None:
    """A rectangle with the texture bound now, after the batch (in order)."""
    flush_batch(r)
    if r.scrap_dirty:
        gl3_image.scrap_upload(r)
    r.state.bind_vao(r.draw_objects.vao)
    _upload_vertices(r, np.array(_rectangle(x, y, w, h, sl, tl, sh, th), dtype=np.float32))
    GL.glDrawArrays(GL.GL_TRIANGLE_STRIP, 0, 4)
    r.draw_stats.num_buffer_vertex_data += 1
    r.draw_stats.num_2d_draws += 1


def draw_char_scaled(r: "Gl3Renderer", x: int, y: int, num: int, scale: float) -> None:
    """An 8x8 character; one above the screen's top isn't drawn (the console
    scrolls off)."""
    coords = ref_shared.char_tex_coords(r.draw_chars, num)
    if coords is None or y <= -8:
        return
    size = 8 * scale
    _add_rectangle(r, r.draw_chars.texnum, x, y, size, size, *coords)


def draw_string_scaled(r: "Gl3Renderer", x: float, y: float, text: str, factor: float) -> None:
    """In the second (highlighted) half of the characters."""
    for char in text:
        draw_char_scaled(r, x, y, ord(char) ^ 0x80, factor)
        x += 8 * factor


def find_pic(r: "Gl3Renderer", name: str) -> Any:
    return files_images.find_pic(name, functools.partial(gl3_image.find_image, r))


def pic_size(r: "Gl3Renderer", name: str) -> tuple[int, int]:
    """(-1, -1) if there's no such pic."""
    image = find_pic(r, name)
    return (-1, -1) if image is None else (image.width, image.height)


def _find_or_print(r: "Gl3Renderer", name: str) -> Any:
    image = find_pic(r, name)
    if image is None:
        printing.printf(f"Can't find pic: {name}\n")
    return image


def draw_stretch_pic(r: "Gl3Renderer", x: int, y: int, w: int, h: int, name: str) -> None:
    image = _find_or_print(r, name)
    if image is not None:
        _add_rectangle(r, image.texnum, x, y, w, h, image.sl, image.tl, image.sh, image.th)


def draw_pic_scaled(r: "Gl3Renderer", x: int, y: int, name: str, factor: float) -> None:
    image = _find_or_print(r, name)
    if image is not None:
        _add_rectangle(r, image.texnum, x, y, image.width * factor, image.height * factor,
                       image.sl, image.tl, image.sh, image.th)


def _set_color(r: "Gl3Renderer", rgba: tuple[float, float, float, float]) -> None:
    data = r.state.uni_common
    data[local.UNI_COMMON_COLOR:local.UNI_COMMON_COLOR + 4] = rgba
    shaders.update_ubo_common(r)


def draw_pic_scaled_col(r: "Gl3Renderer", x: int, y: int, name: str, factor: float,
                        color: Any) -> None:
    """A pic tinted with color (only the crosshair: drawn at once, unbatched)."""
    image = _find_or_print(r, name)
    if image is None:
        return
    if r.scrap_dirty:
        gl3_image.scrap_upload(r)
    _set_color(r, (color[0], color[1], color[2], 1.0))
    r.state.use_program(r.state.shaders.two_d_tinted.program)
    gl3_image.bind(r, image.texnum)
    _draw_rectangle_now(r, x, y, image.width * factor, image.height * factor, image.sl, image.tl,
                        image.sh, image.th)
    _set_color(r, (1, 1, 1, 1))


def draw_tile_clear(r: "Gl3Renderer", x: int, y: int, w: int, h: int, name: str) -> None:
    """Repeats a tile (64x64) over the rectangle, around a smaller view."""
    if w <= 0 or h <= 0:
        return
    image = find_pic(r, name)
    if image is None:
        printing.printf(f"GL3_Draw_TileClear(): Can't find pic: {name}\n")
        return
    if r.scrap_dirty:
        gl3_image.scrap_upload(r)
    for x2 in range(0, w, image.width):
        tile_w = w - x2 if x2 + image.width > w else image.width
        tile_sh = image.sl + (image.sh - image.sl) * (float(tile_w) / image.width)
        for y2 in range(0, h, image.height):
            tile_h = h - y2 if y2 + image.height > h else image.height
            tile_th = image.tl + (image.th - image.tl) * (float(tile_h) / image.height)
            _add_rectangle(r, image.texnum, x + x2, y + y2, tile_w, tile_h, image.sl, image.tl,
                           tile_sh, tile_th)


def draw_frame_buffer_object(r: "Gl3Renderer", x: int, y: int, w: int, h: int, texture: int,
                             blend: Any) -> None:
    """The 3D view rendered to a texture, through the post-processing shader
    (the underwater warp, the screen blend)."""
    underwater = bool(r.view.refdef.rdflags & shared.RDF_UNDERWATER)
    state = r.state
    shader = state.shaders.post_process_water if underwater else state.shaders.post_process
    state.use_program(shader.program)
    gl3_image.bind(r, texture)
    if underwater and shader.uni_lm_scales_or_time != -1:
        GL.glUniform1f(shader.uni_lm_scales_or_time, r.view.refdef.time)
    if shader.uni_vblend != -1:
        GL.glUniform4fv(shader.uni_vblend, 1, np.array(blend, dtype=np.float32))
    _draw_rectangle_now(r, x, y, w, h, 0, 1, 1, 0)


def _draw_color_rectangle(r: "Gl3Renderer", x: float, y: float, w: float, h: float,
                          rgba: tuple[float, float, float, float]) -> None:
    flush_batch(r)  # what is batched comes first
    data = r.state.uni_common
    for i in range(4):
        data[local.UNI_COMMON_COLOR + i] = rgba[i]
    shaders.update_ubo_common(r)
    r.state.use_program(r.state.shaders.two_d_color.program)
    r.state.bind_vao(r.draw_objects.vao_color)
    _upload_vertices(r, np.array((x, y + h, x, y, x + w, y + h, x + w, y), dtype=np.float32))
    GL.glDrawArrays(GL.GL_TRIANGLE_STRIP, 0, 4)
    r.draw_stats.num_buffer_vertex_data += 1
    r.draw_stats.num_2d_draws += 1


def draw_fill(r: "Gl3Renderer", x: int, y: int, w: int, h: int, c: int) -> None:
    """A rectangle in palette colour c."""
    if c < 0 or c > 255:
        printing.error(shared.ERR_FATAL, "Draw_Fill: bad color")
    color = r.palette[c]
    _draw_color_rectangle(r, x, y, w, h, (color[0] * (1.0 / 255.0), color[1] * (1.0 / 255.0),
                                          color[2] * (1.0 / 255.0), 1.0))


def draw_flash(r: "Gl3Renderer", color: Any, x: float, y: float, w: float, h: float) -> None:
    """The screen blend (gl1's R_Flash), drawn in 2D after the view."""
    if r.cvars.gl_polyblend.value == 0:
        return
    flush_batch(r)  # without blending, as before
    GL.glEnable(GL.GL_BLEND)
    _draw_color_rectangle(r, x, y, w, h, (color[0], color[1], color[2], color[3]))
    GL.glDisable(GL.GL_BLEND)


def draw_fade_screen(r: "Gl3Renderer") -> None:
    draw_flash(r, (0, 0, 0, 0.6), 0, 0, r.vid.width, r.vid.height)


def draw_stretch_raw(r: "Gl3Renderer", x: int, y: int, w: int, h: int, cols: int, rows: int,
                     data: Any,
                     bits: int = 8) -> None:
    """A cinematic frame (8 bits through the cinematic palette, or 32 bit RGBA),
    in a texture made for it (only one a frame, for videos)."""
    gl3_image.bind(r, 0)
    if bits == 32:
        pixels = np.frombuffer(bytes(data[:cols * rows * 4]), dtype=np.uint8)
    else:
        # as bytes: given the uint32 array, PyOpenGL would make each a byte
        indices = np.frombuffer(bytes(data[:cols * rows]), dtype=np.uint8)
        pixels = r.raw_palette[indices].view(np.uint8)
    r.state.use_program(r.state.shaders.two_d.program)
    texture = GL.glGenTextures(1)
    r.state.select_tmu(GL.GL_TEXTURE0)
    GL.glBindTexture(GL.GL_TEXTURE_2D, texture)
    GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, local.TEX_SOLID_FORMAT, cols, rows, 0, GL.GL_RGBA,
                    GL.GL_UNSIGNED_BYTE, pixels)
    # gl_filter_min may be a mipmap filter, which a texture without mipmaps can't use
    texture_filter = (r.filter_max if r.cvars.r_videos_unfiltered.value == 0
                      else GL.GL_NEAREST)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, texture_filter)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, texture_filter)
    _draw_rectangle_now(r, x, y, w, h, 0.0, 0.0, 1.0, 1.0)
    GL.glDeleteTextures(1, [texture])
    gl3_image.bind(r, 0)


def end_frame(r: "Gl3Renderer") -> None:
    """Draws what is batched (and the draw stats, gl3_show_draw_stats), and
    shows the frame."""
    flush_batch(r)
    # the stats are taken and cleared first, so the next frame's include
    # the stats' own drawing
    last = (r.draw_stats.num_3d_draws, r.draw_stats.num_2d_draws,
            r.draw_stats.num_buffer_vertex_data,
            r.draw_stats.num_buffer_uniforms)
    r.draw_stats.num_3d_draws = r.draw_stats.num_2d_draws = 0
    r.draw_stats.num_buffer_vertex_data = r.draw_stats.num_buffer_uniforms = 0
    if r.cvars.gl3_show_draw_stats.value:
        text = (f"3D drawcalls: {last[0]} - 2D drawcalls: {last[1]} - buffer vtx data: "
                f"{last[2]} - buffer uniforms: {last[3]}")[:127]
        draw_string_scaled(r, 10, 5, text, 2.0)
        flush_batch(r)
    sdl.swap_window(r)
