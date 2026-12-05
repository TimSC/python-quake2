"""gl3's images (Yamagi's gl3_image.c): the texture filters, binding,
uploading, loading pics (the small ones into the scrap), finding them by
name and freeing them.

Copyright (C) 1997-2001 Id Software, Inc.; (C) 2016-2017 Daniel Gibson;
GPL version 2 or later.
"""

import functools
from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL
from OpenGL.GL.EXT.texture_filter_anisotropic import GL_TEXTURE_MAX_ANISOTROPY_EXT

from quake2.client.renderer import image_cache
from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.files import images as files_images
from quake2.client.renderer.gl3 import state as local
from quake2.engine import printing, shared

if TYPE_CHECKING:
    from quake2.client.renderer.gl3.main import Gl3Renderer

SCRAP_WIDTH = 1024
SCRAP_HEIGHT = 1024
MAX_SCRAP_PIC = 128  # the largest pic put in the scrap


def scrap_init(r: "Gl3Renderer") -> None:
    r.scrap_blocks.clear()
    r.scrap_texels[:] = 0  # transparent
    r.scrap_texture = GL.glGenTextures(1)


def _scrap_alloc(r: "Gl3Renderer", width: int, height: int, pic: Any) -> tuple[int, int] | None:
    """Copies an RGBA pic into the scrap, inside a one texel border: its place."""

    place = r.scrap_blocks.alloc(width + 2, height + 2)
    if place is None:
        return None
    x, y = place[0] + 1, place[1] + 1
    rows = np.frombuffer(bytes(pic[:width * height * 4]), dtype=np.uint8)
    r.scrap_texels[y:y + height, x * 4:(x + width) * 4] = rows.reshape(height, width * 4)
    r.scrap_dirty = True
    return x, y


def _unfiltered_texture() -> None:
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)


def _filtered_without_mipmaps(r: "Gl3Renderer") -> None:
    # gl_filter_min may be a mipmap filter; and no anisotropy without mipmaps
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, r.filter_max)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, r.filter_max)


def _anisotropy(r: "Gl3Renderer") -> None:
    if r.config.anisotropic and r.cvars.r_anisotropic.value:
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL_TEXTURE_MAX_ANISOTROPY_EXT,
                           int(max(r.cvars.r_anisotropic.value, 1.0)))


def texture_mode(r: "Gl3Renderer", name: str) -> None:
    """gl_texturemode: the filters, for every texture loaded too."""

    mode = image_cache.lookup_mode(image_cache.TEXTURE_MODES, name)
    if mode is None:
        printing.printf(f"bad filter name '{name}' (probably from gl_texturemode)\n")
        return
    r.filter_min, r.filter_max = mode
    # the anisotropy within what the driver has
    config = r.config
    if config.anisotropic:
        if r.cvars.r_anisotropic.value > config.max_anisotropy:
            r.ri.cvar_set_value("r_anisotropic", config.max_anisotropy)
    else:
        r.ri.cvar_set_value("r_anisotropic", 0.0)

    nolerp_list = r.cvars.r_nolerp_list.string
    lerp_list = r.cvars.r_lerp_list.string
    unfiltered_2d = r.cvars.r_2d_unfiltered.value != 0
    r.state.select_tmu(GL.GL_TEXTURE0)
    for image in r.images.loaded():
        nolerp = image_cache.unfiltered(image.name, image.type, unfiltered_2d, lerp_list,
                                        nolerp_list)
        if not bind(r, image.texnum):
            continue  # bound already: left as it is
        if image.type not in (ref_shared.ImageType.PIC, ref_shared.ImageType.SKY):
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, r.filter_min)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, r.filter_max)
            _anisotropy(r)
        elif nolerp:
            _unfiltered_texture()
        else:
            _filtered_without_mipmaps(r)


def bind(r: "Gl3Renderer", texture: int) -> bool:
    """Binds the texture in unit 0; False if it was bound already."""
    if r.cvars.gl_nobind.value and r.draw_chars is not None:
        texture = r.draw_chars.texnum  # for timing without binds
    state = r.state
    if state.current_texture == texture:
        return False
    state.current_texture = texture
    state.select_tmu(GL.GL_TEXTURE0)
    GL.glBindTexture(GL.GL_TEXTURE_2D, texture)
    return True


def bind_lightmap(r: "Gl3Renderer", number: int) -> None:
    """A lightmap block's textures (one a light style) in units 1 to 4."""
    if number < 0 or number >= local.MAX_LIGHTMAPS:
        printing.printf(f"WARNING: Invalid lightmapnum {number} used!\n")
        return
    state = r.state
    if state.current_lightmap == number:
        return
    state.current_lightmap = number
    for i in range(local.MAX_LIGHTMAPS_PER_SURFACE):
        state.select_tmu(GL.GL_TEXTURE1 + i)  # GL_TEXTURE2 is GL_TEXTURE1 + 1, ...
        GL.glBindTexture(GL.GL_TEXTURE_2D, state.lightmap_texture_ids[number][i])


def upload_32(r: "Gl3Renderer", data: Any, width: int, height: int, mipmap: bool) -> bool:
    """RGBA texels into the bound texture; whether any is translucent."""
    count = width * height
    if isinstance(data, np.ndarray):
        pixels = data.reshape(-1)[:count * 4]
    else:
        pixels = np.frombuffer(data, dtype=np.uint8, count=count * 4)
    has_alpha = bool(np.any(pixels[3::4] != 255))
    texture_format = local.TEX_ALPHA_FORMAT if has_alpha else local.TEX_SOLID_FORMAT
    GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, texture_format, width, height, 0, GL.GL_RGBA,
                    GL.GL_UNSIGNED_BYTE, pixels)
    if mipmap:
        GL.glGenerateMipmap(GL.GL_TEXTURE_2D)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, r.filter_min)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, r.filter_max)
        _anisotropy(r)
    else:
        _filtered_without_mipmaps(r)
    return has_alpha


def upload_8(r: "Gl3Renderer", data: Any, width: int, height: int, mipmap: bool) -> bool:
    """Palette indices, as RGBA; whether any is translucent."""
    rgba = files_images.palette_to_rgba(data, width, height, r.palette)
    if rgba is None:
        return False
    return upload_32(r, rgba, width, height, mipmap)


def scrap_upload(r: "Gl3Renderer") -> None:
    """The scrap's texture, unfiltered with r_2D_unfiltered."""

    bind(r, r.scrap_texture)
    upload_32(r, r.scrap_texels, SCRAP_WIDTH, SCRAP_HEIGHT, False)
    if r.cvars.r_2d_unfiltered.value != 0:
        _unfiltered_texture()
    else:
        _filtered_without_mipmaps(r)
    r.scrap_dirty = False


def _load_into_scrap(r: "Gl3Renderer", image: Any, name: str, pic: Any, width: int, height: int,
                     bits: int) -> bool:
    """The pic into the scrap; False if there's no room."""
    if bits == 8:
        pic = files_images.palette_to_rgba(pic, width, height, r.palette)
        if pic is None:
            r.ri.error(shared.ERR_FATAL,
                       f"Error: Couldn't convert texture '{name}' to 32bit?!\n")
    elif bits != 32:
        r.ri.error(shared.ERR_FATAL, f"Error: texture '{name}' has {bits} bits "
                   "per pixel, only 8 and 32 supported!\n")
    place = _scrap_alloc(r, width, height, pic)
    if place is None:
        return False
    x, y = place
    image.texnum = r.scrap_texture
    image.scrap = True
    image.has_alpha = True
    image.sl = float(x) / SCRAP_WIDTH
    image.sh = float(x + image.width) / SCRAP_WIDTH
    image.tl = float(y) / SCRAP_HEIGHT
    image.th = float(y + image.height) / SCRAP_HEIGHT
    return True


def load_pic(r: "Gl3Renderer", name: str, pic: Any, width: int, real_width: int, height: int,
             real_height: int,
             data_size: int, kind: ref_shared.ImageType, bits: int) -> Any:
    """An image from 8 bit (palette) or 32 bit (RGBA) texels; real_width and
    real_height are the original's size, for a high resolution replacement."""
    unfiltered_2d = r.cvars.r_2d_unfiltered.value != 0.0
    nolerp_list = r.cvars.r_nolerp_list.string if r.cvars.r_nolerp_list is not None \
        else None
    nolerp = image_cache.unfiltered(name, kind, unfiltered_2d, r.cvars.r_lerp_list.string,
                                    nolerp_list)
    _, image = r.images.free_slot("MAX_GLTEXTURES")
    if len(name) >= shared.MAX_QPATH:
        printing.error(shared.ERR_DROP, f'GL3_LoadPic: "{name}" is too long')
        return None
    image.name = name
    image.registration_sequence = r.models.registration_sequence
    image.width = width
    image.height = height
    image.type = kind

    if bits == 8:
        pic = bytearray(pic[:width * height])  # changed in place below
        if kind == ref_shared.ImageType.SKIN:
            files_images.flood_fill_skin(pic, width, height, r.palette)
        image_cache.whiten_crosshair(name, pic, width, height, r.palette)

    # small pics in the scrap (when filtered as the scrap is)
    in_scrap = (nolerp == unfiltered_2d and kind == ref_shared.ImageType.PIC
                and width <= MAX_SCRAP_PIC and height <= MAX_SCRAP_PIC
                and _load_into_scrap(r, image, name, pic, width, height, bits))
    if not in_scrap:
        image.is_lava = "lava" in name
        image.scrap = False
        image.texnum = GL.glGenTextures(1)
        r.state.select_tmu(GL.GL_TEXTURE0)
        bind(r, image.texnum)
        mipmap = kind not in (ref_shared.ImageType.PIC, ref_shared.ImageType.SKY)
        if bits == 8 and r.cvars.r_scale8bittextures.value:
            # 8 bit images scaled up (three times for filtered ones at 720 lines)
            scale = 3 if not nolerp and r.vid.height >= 240 * 3 else 2
            scaled = bytearray(width * height * scale * scale)
            if scale == 3:
                files_images.scale3x(pic, scaled, width, height)
            else:
                files_images.scale2x(pic, scaled, width, height)
            image.has_alpha = upload_8(r, scaled, width * scale, height * scale, mipmap)
        elif bits == 8:
            image.has_alpha = upload_8(r, pic, width, height, mipmap)
        else:
            image.has_alpha = upload_32(r, pic, width, height, mipmap)
        image.sl, image.sh, image.tl, image.th = 0, 1, 0, 1
        if nolerp:
            _unfiltered_texture()

    if real_width and real_height:
        if real_width <= image.width and real_height <= image.height:
            image.width = real_width
            image.height = real_height
        else:
            printing.dprintf(
                f"Warning, image '{name}' has hi-res replacement smaller than the original! "
                f"({image.width} x {image.height}) < ({real_width} x {real_height})\n")
    return image


def find_image(r: "Gl3Renderer", name: str | None, kind: ref_shared.ImageType) -> Any:
    """The image of a name, loaded if it isn't (None if it can't be)."""
    def load(full_name: str, base: str, ext: str) -> Any:
        return files_images.load_image(full_name, base, ext, kind,
                                       r.cvars.r_retexturing.value, functools.partial(load_pic, r))

    return r.images.find(name, kind, r.models.registration_sequence, load,
                         bool(r.cvars.r_validation.value), "GL3_FindImage")


def register_skin(r: "Gl3Renderer", name: str) -> Any:
    return find_image(r, name, ref_shared.ImageType.SKIN)


def _delete_texture(image: Any) -> None:
    GL.glDeleteTextures(1, [image.texnum])


def free_unused_images(r: "Gl3Renderer") -> None:
    """Frees what the level didn't register (not the pics, the missing
    texture or the particles')."""
    r.images.free_unused(r.models.registration_sequence,
                         [r.notexture, r.particle_texture], _delete_texture)


def image_has_free_space(r: "Gl3Renderer") -> bool:
    return r.images.has_free_space(r.models.registration_sequence)


def shutdown_images(r: "Gl3Renderer") -> None:
    r.images.shutdown(_delete_texture)
    GL.glDeleteTextures(1, [r.scrap_texture])


def image_list_command(r: "Gl3Renderer") -> None:
    """imagelist: the loaded images (scrap, type, lava, size, alpha, power of two)."""
    sequence = r.models.registration_sequence
    printing.printf("------------------\n")
    texels = used = 0
    for image in r.images.loaded():
        if image.texnum == 0:
            continue
        in_use = ""
        if image.registration_sequence == sequence:
            in_use = "*"
            used += 1
        w, h = image.width, image.height
        npot = image_cache.is_npot(w) or image_cache.is_npot(h)
        texels += w * h
        kind = image_cache.TYPE_LETTERS.get(image.type, "?")
        scrap = "S" if image.scrap else " "
        lava = "L" if image.is_lava else " "
        texture_format = "RGBA" if image.has_alpha else "RGB "
        printing.printf(f"{scrap}{kind}{lava} {w:3} {h:3} {texture_format} "
                        f"{'NPOT' if npot else ' POT'}: {image.name} {in_use}\n")
    printing.printf(f"Total texel count (not counting mipmaps): {texels}\n")
    free = image_has_free_space(r)
    printing.printf(f"Used {used} of {r.images.max_used} images"
                    f"{', has free space' if free else ''}.\n")
