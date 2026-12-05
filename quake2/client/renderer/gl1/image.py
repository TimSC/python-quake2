"""gl1's images (Yamagi's gl1_image.c): the texture units and environment,
binding, the texture filters and formats, uploading (scaled to powers of two
and mipmapped by hand without non-power-of-two textures), loading pics (the
small ones into the scraps), finding them, freeing them, and the gamma,
intensity and minimum light tables.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import functools
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np
import OpenGL.GL as GL

from quake2.client.renderer import image_cache
from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.files import images as files_images
from quake2.client.renderer.files import pcx as files_pcx
from quake2.client.renderer.gl1 import qgl
from quake2.client.renderer.gl1 import scrap as gl1_scrap
from quake2.engine import printing, shared, vectors

if TYPE_CHECKING:
    from quake2.client.renderer.gl1.main import Gl1Renderer


@dataclass(slots=True)
class Image:
    """A loaded image (its __init__ frees the slot, as the C's memset)."""

    name: str = ""  # its game path, with the extension
    type: ref_shared.ImageType = ref_shared.ImageType.SKIN
    width: int = 0  # the source's
    height: int = 0
    upload_width: int = 0  # after the power of two and picmip
    upload_height: int = 0
    registration_sequence: int = 0  # 0: free
    texturechain: list[Any] = field(default_factory=list)  # the world's surfaces this frame
    texnum: int = 0
    sl: float = 0.0  # 0 to 1, unless in a scrap
    tl: float = 0.0
    sh: float = 0.0
    th: float = 0.0
    scrap: bool = False
    has_alpha: bool = False
    paletted: bool = False


@dataclass(slots=True)
class Upload:
    """What an upload made: whether there's alpha, the uploaded size, and
    whether it went up paletted."""

    has_alpha: bool
    width: int
    height: int
    paletted: bool = False


# the texture numbers: the lightmaps (and their copies), the scraps, the images
TEXNUM_LIGHTMAPS = 1024
TEXNUM_SCRAPS = TEXNUM_LIGHTMAPS + 128 * 3  # MAX_LIGHTMAPS * MAX_LIGHTMAP_COPIES
TEXNUM_IMAGES = TEXNUM_SCRAPS + 4  # MAX_SCRAPS
MAX_GLTEXTURES = 1024

SOLID_FORMAT = GL.GL_RGB
ALPHA_FORMAT = GL.GL_RGBA

# gl1_texturealphamode's and gl1_texturesolidmode's names
ALPHA_MODES = {"default": GL.GL_RGBA, "GL_RGBA": GL.GL_RGBA, "GL_RGBA8": GL.GL_RGBA8,
               "GL_RGB5_A1": GL.GL_RGB5_A1, "GL_RGBA4": GL.GL_RGBA4, "GL_RGBA2": GL.GL_RGBA2}
SOLID_MODES = {"default": GL.GL_RGB, "GL_RGB": GL.GL_RGB, "GL_RGB8": GL.GL_RGB8,
               "GL_RGB5": GL.GL_RGB5, "GL_RGB4": GL.GL_RGB4, "GL_R3_G3_B2": GL.GL_R3_G3_B2}


def set_texture_palette(r: "Gl1Renderer", packed: list[int]) -> None:
    """The shared palette of paletted textures (packed as the C's unsigneds)."""
    if r.config.paletted_texture:
        table = bytearray(768)
        for i in range(256):
            table[i * 3:i * 3 + 3] = (packed[i] & 0xFF, (packed[i] >> 8) & 0xFF,
                                      (packed[i] >> 16) & 0xFF)
        r.extensions.color_table(qgl.GL_SHARED_TEXTURE_PALETTE_EXT, GL.GL_RGB, 256, GL.GL_RGB,
                                 GL.GL_UNSIGNED_BYTE, bytes(table))


def select_texture(r: "Gl1Renderer", unit: int) -> None:
    state = r.state
    if not r.config.multitexture or state.current_target == unit:
        return
    state.current_tmu = unit - GL.GL_TEXTURE0
    state.current_target = unit
    r.extensions.active_texture(unit)
    r.extensions.client_active_texture(unit)


def tex_env(r: "Gl1Renderer", mode: int) -> None:
    unit = r.state.current_tmu
    if mode != r.texture_env[unit]:
        GL.glTexEnvi(GL.GL_TEXTURE_ENV, GL.GL_TEXTURE_ENV_MODE, mode)
        r.texture_env[unit] = mode


def bind(r: "Gl1Renderer", texture: int) -> bool:
    """Binds in the current unit; False if it was bound already."""
    if r.cvars.gl_nobind.value and r.draw_chars:
        texture = r.draw_chars.texnum  # for timing without binds
    state = r.state
    if state.current_textures[state.current_tmu] == texture:
        return False
    state.current_textures[state.current_tmu] = texture
    GL.glBindTexture(GL.GL_TEXTURE_2D, texture)
    return True


def mbind(r: "Gl1Renderer", unit: int, texture: int) -> None:
    """Binds in the unit."""
    if unit != r.state.current_target:
        select_texture(r, unit)
    if r.state.current_textures[unit - GL.GL_TEXTURE0] != texture:
        bind(r, texture)


def enable_multitexture(r: "Gl1Renderer", enable: bool) -> None:
    """Unit 1 (the lightmaps) on or off."""

    if not r.config.multitexture or enable == r.multitexture_on:
        return
    r.multitexture_on = enable
    select_texture(r, GL.GL_TEXTURE1)
    if enable and not r.cvars.r_fullbright.value:
        GL.glEnable(GL.GL_TEXTURE_2D)
        tex_env(r, GL.GL_REPLACE if r.cvars.r_lightmap.value else GL.GL_MODULATE)
    else:
        GL.glDisable(GL.GL_TEXTURE_2D)
        tex_env(r, GL.GL_REPLACE)
    select_texture(r, GL.GL_TEXTURE0)
    tex_env(r, GL.GL_REPLACE)


def reset_texture_state(r: "Gl1Renderer") -> None:
    """A new context: nothing set yet."""

    r.multitexture_on = False
    r.texture_env[:] = [-1, -1]


def _unfiltered_texture() -> None:
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)


def _filtered_without_mipmaps(r: "Gl1Renderer") -> None:
    # gl_filter_min may be a mipmap filter; and no anisotropy without mipmaps
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, r.filter_max)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, r.filter_max)


def _anisotropy(r: "Gl1Renderer") -> None:
    if r.config.anisotropic and r.cvars.r_anisotropic.value:
        GL.glTexParameteri(GL.GL_TEXTURE_2D, qgl.GL_TEXTURE_MAX_ANISOTROPY_EXT,
                           int(vectors.larger(r.cvars.r_anisotropic.value, 1.0)))


def texture_mode(r: "Gl1Renderer", name: str) -> None:
    """gl_texturemode: the filters, for every texture loaded and the filtered scraps."""

    mode = image_cache.lookup_mode(image_cache.TEXTURE_MODES, name)
    if mode is None:
        printing.printf(f"bad filter name '{name}'\n")
        return
    r.filter_min, r.filter_max = mode
    config = r.config
    if config.anisotropic:
        if r.cvars.r_anisotropic.value > config.max_anisotropy:
            r.ri.cvar_set_value("r_anisotropic", config.max_anisotropy)
    else:
        r.ri.cvar_set_value("r_anisotropic", 0.0)

    nolerp_list = r.cvars.r_nolerp_list.string
    lerp_list = r.cvars.r_lerp_list.string
    unfiltered_2d = r.cvars.r_2d_unfiltered.value != 0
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
    for scrap in range(gl1_scrap.MAX_SCRAPS_NOLERP, gl1_scrap.MAX_SCRAPS):
        bind(r, TEXNUM_SCRAPS + scrap)
        if unfiltered_2d:
            _unfiltered_texture()
        else:
            _filtered_without_mipmaps(r)


def texture_alpha_mode(r: "Gl1Renderer", name: str) -> None:
    mode = image_cache.lookup_mode(ALPHA_MODES, name)
    if mode is None:
        printing.printf("bad alpha texture mode name\n")
        return
    r.tex_alpha_format = mode


def texture_solid_mode(r: "Gl1Renderer", name: str) -> None:
    mode = image_cache.lookup_mode(SOLID_MODES, name)
    if mode is None:
        printing.printf("bad solid texture mode name\n")
        return
    r.tex_solid_format = mode


def image_list_command(r: "Gl1Renderer") -> None:
    """imagelist: the loaded images (scrap, type, uploaded size, paletted)."""
    sequence = r.models.registration_sequence
    printing.printf("------------------\n")
    texels = used = 0
    for image in r.images.loaded():
        scrap = "S" if image.scrap else " "
        if image.texnum <= 0:
            continue
        in_use = ""
        if image.registration_sequence == sequence:
            in_use = "*"
            used += 1
        texels += image.upload_width * image.upload_height
        kind = image_cache.TYPE_LETTERS.get(image.type, "?")
        printing.printf(f"{scrap}{kind} {image.upload_width:3d} {image.upload_height:3d} "
                        f"{'PAL' if image.paletted else 'RGB'}: {image.name} "
                        f"({image.width}x{image.height}) {in_use}\n")
    printing.printf(f"Total texel count (not counting mipmaps): {texels}\n")
    free = image_has_free_space(r)
    printing.printf(f"Used {used} of {r.images.max_used} / {MAX_GLTEXTURES} images"
                    f"{', has free space' if free else ''}.\n")


def _light_scale_texture(r: "Gl1Renderer", pic: Any, width: int, height: int,
                         only_gamma: bool) -> None:
    """The texels' colours through the intensity (unless only_gamma) and gamma
    tables, in place."""
    count = width * height
    rgb = np.frombuffer(pic, dtype=np.uint8, count=count * 4).reshape(count, 4)[:, :3]
    table = np.frombuffer(bytes(r.gamma_table), dtype=np.uint8)
    if not only_gamma:
        table = table[np.frombuffer(bytes(r.intensity_table), dtype=np.uint8)]
    rgb[:] = table[rgb]


def _mip_map(pic: bytearray, width: int, height: int) -> None:
    """Quarters the RGBA texture in place: each texel the average of four
    (rounded down)."""
    if width & 1:
        # a 1 texel wide level: the C's loop reads across the rows' ends
        width <<= 2
        height >>= 1
        at = out = 0
        for _ in range(height):
            for _ in range(0, width, 8):
                for k in range(4):
                    pic[out + k] = (pic[at + k] + pic[at + 4 + k] + pic[at + width + k]
                                    + pic[at + width + 4 + k]) >> 2
                out += 4
                at += 8
            at += width
        return
    # each output texel before its inputs: from the original values it is the same
    src = np.frombuffer(pic, dtype=np.uint8, count=width * height * 4).reshape(
        height, width, 4).astype(np.uint16)
    rows = (height >> 1) * 2
    half = (src[0:rows:2, 0:width:2] + src[0:rows:2, 1:width:2] + src[1:rows:2, 0:width:2]
            + src[1:rows:2, 1:width:2]) >> 2
    pic[0:half.size] = half.astype(np.uint8).tobytes()


def _paletted(r: "Gl1Renderer", pic: Any, width: int, height: int) -> bytes:
    """RGBA texels as the 8 bit palette's (through the 16 to 8 bit table)."""
    out = bytearray(width * height)
    table = r.state.table_16_to_8
    for i in range(width * height):
        red = (pic[i * 4] >> 3) & 31
        green = (pic[i * 4 + 1] >> 2) & 63
        blue = (pic[i * 4 + 2] >> 3) & 31
        out[i] = table[red | (green << 5) | (blue << 11)]
    return bytes(out)


def _has_alpha(data: Any, count: int) -> bool:
    return bool(count and np.any(np.frombuffer(data, dtype=np.uint8, count=count * 4)[3::4]
                                 != 255))


def _upload_native(r: "Gl1Renderer", data: Any, width: int, height: int, mipmap: bool) -> Upload:
    """With non-power-of-two textures: as it is, the driver making the mipmaps."""
    count = width * height
    _light_scale_texture(r, data, width, height, not mipmap)
    has_alpha = _has_alpha(data, count)
    texture_format = r.tex_alpha_format if has_alpha else r.tex_solid_format
    GL.glTexParameteri(GL.GL_TEXTURE_2D, qgl.GL_GENERATE_MIPMAP, mipmap)
    GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, texture_format, width, height, 0, GL.GL_RGBA,
                    GL.GL_UNSIGNED_BYTE, bytes(data[:count * 4]))
    GL.glTexParameteri(GL.GL_TEXTURE_2D, qgl.GL_GENERATE_MIPMAP, False)
    return Upload(has_alpha, width, height)


def _scaled_size(r: "Gl1Renderer", size: int, mipmap: bool) -> int:
    """The power of two (rounded down with gl1_round_down, smaller by
    gl1_picmip) a texture is uploaded at, 1 to 256."""
    scaled = vectors.next_pow2(size)
    if r.cvars.gl1_round_down.value and scaled > size and mipmap:
        scaled >>= 1
    if mipmap:
        scaled >>= int(r.cvars.gl1_picmip.value)
    return min(max(scaled, 1), 256)


def _upload_soft(r: "Gl1Renderer", data: Any, width: int, height: int, mipmap: bool) -> Upload:
    """Without them: resized to powers of two, mipmapped here; paletted where
    the driver can and the texture is solid (gl1_palettedtexture)."""
    scaled_width = _scaled_size(r, width, mipmap)
    scaled_height = _scaled_size(r, height, mipmap)
    count = width * height
    has_alpha = _has_alpha(data, count)
    texture_format = r.tex_alpha_format if has_alpha else r.tex_solid_format
    paletted = bool(r.extensions.color_table and r.cvars.r_palettedtextures.value
                    and not has_alpha)

    def upload(level: int, pic: Any, w: int, h: int) -> None:
        if paletted:
            GL.glTexImage2D(GL.GL_TEXTURE_2D, level, qgl.GL_COLOR_INDEX8_EXT, w, h, 0,
                            GL.GL_COLOR_INDEX, GL.GL_UNSIGNED_BYTE, _paletted(r, pic, w, h))
        else:
            GL.glTexImage2D(GL.GL_TEXTURE_2D, level, texture_format, w, h, 0, GL.GL_RGBA,
                            GL.GL_UNSIGNED_BYTE, bytes(pic[:w * h * 4]))

    scaled = bytearray(256 * 256 * 4)
    if (scaled_width, scaled_height) == (width, height):
        if not mipmap:
            # as it is (not even through the gamma)
            upload(0, data, width, height)
            return Upload(has_alpha, scaled_width, scaled_height, paletted)
        scaled[:count * 4] = data[:count * 4]
    else:
        files_images.resize(data, width, height, scaled, scaled_width, scaled_height)
    _light_scale_texture(r, scaled, scaled_width, scaled_height, not mipmap)
    upload(0, scaled, scaled_width, scaled_height)
    result = Upload(has_alpha, scaled_width, scaled_height, paletted)
    if mipmap:
        level = 0
        while scaled_width > 1 or scaled_height > 1:
            _mip_map(scaled, scaled_width, scaled_height)
            scaled_width = max(scaled_width >> 1, 1)
            scaled_height = max(scaled_height >> 1, 1)
            level += 1
            upload(level, scaled, scaled_width, scaled_height)
    return result


def upload_32(r: "Gl1Renderer", data: Any, width: int, height: int, mipmap: bool) -> Upload:
    """RGBA texels into the bound texture, with its filters."""
    if r.cvars.r_scale8bittextures.value:
        files_images.smooth_color_image(data, width * height, width)
    if r.config.npot_textures:
        result = _upload_native(r, data, width, height, mipmap)
    else:
        result = _upload_soft(r, data, width, height, mipmap)
    if mipmap:
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, r.filter_min)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, r.filter_max)
        _anisotropy(r)
    else:
        _filtered_without_mipmaps(r)
    return result


def _upload_8(r: "Gl1Renderer", data: Any, width: int, height: int, mipmap: bool,
              is_sky: bool) -> Upload:
    """Palette indices: paletted for the sky where the driver can, else as RGBA."""
    if r.config.paletted_texture and is_sky:
        GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, qgl.GL_COLOR_INDEX8_EXT, width, height, 0,
                        GL.GL_COLOR_INDEX, GL.GL_UNSIGNED_BYTE, bytes(data[:width * height]))
        _filtered_without_mipmaps(r)
        return Upload(False, width, height)  # (the C keeps the last upload's size)
    rgba = files_images.palette_to_rgba(data, width, height, r.palette)
    if rgba is None:
        return Upload(False, width, height)
    return upload_32(r, rgba, width, height, mipmap)


def _load_into_scrap(r: "Gl1Renderer", image: Any, name: str, pic: Any, width: int, height: int,
                     bits: int,
                     nolerp: bool) -> bool:
    """The pic into a scrap (the first ones for unfiltered pics); False if there's no room."""
    first = 0 if nolerp else gl1_scrap.MAX_SCRAPS_NOLERP
    found = None
    if bits == 32:
        found = r.scraps.alloc(width, height, pic, first)
    elif bits == 8:
        rgba = files_images.palette_to_rgba(pic, width, height, r.palette)
        if rgba is not None:
            found = r.scraps.alloc(width, height, rgba, first)
    else:
        printing.error(shared.ERR_FATAL, f"Error: texture '{name}' has {bits} bits per "
                       "pixel, only 8 and 32 supported!\n")
    if found is None:
        return False
    scrap, x, y = found
    if nolerp and scrap >= gl1_scrap.MAX_SCRAPS_NOLERP:
        printing.printf(f"{name}: Nolerp image stored to lerp\n")
    image.texnum = TEXNUM_SCRAPS + scrap
    image.scrap = True
    image.has_alpha = True
    image.sl = x / gl1_scrap.SCRAP_WIDTH
    image.sh = (x + width) / gl1_scrap.SCRAP_WIDTH
    image.tl = y / gl1_scrap.SCRAP_HEIGHT
    image.th = (y + height) / gl1_scrap.SCRAP_HEIGHT
    image.upload_width = width
    image.upload_height = height
    return True


def load_pic(r: "Gl1Renderer", name: str, pic: Any, width: int, real_width: int, height: int,
             real_height: int,
             data_size: int, kind: ref_shared.ImageType, bits: int) -> Any:
    """An image from 8 bit (palette) or 32 bit (RGBA) texels; real_width and
    real_height are the original's size, for a high resolution replacement."""
    nolerp_list = r.cvars.r_nolerp_list.string if r.cvars.r_nolerp_list is not None \
        else None
    nolerp = image_cache.unfiltered(name, kind, r.cvars.r_2d_unfiltered.value != 0.0,
                                    r.cvars.r_lerp_list.string, nolerp_list)
    slot, image = r.images.free_slot("R_LoadPic: MAX_GLTEXTURES")
    if len(name) >= shared.MAX_QPATH:
        printing.error(shared.ERR_DROP, f'R_LoadPic: "{name}" is too long')
        return None
    image.name = name
    image.registration_sequence = r.models.registration_sequence
    image.width = width
    image.height = height
    image.type = kind
    if kind == ref_shared.ImageType.SKIN and bits == 8:
        files_images.flood_fill_skin(pic, width, height, r.palette)
    if bits == 8:
        image_cache.whiten_crosshair(name, pic, width, height, r.palette)

    in_scrap = (kind == ref_shared.ImageType.PIC and width <= gl1_scrap.BLOCK_WIDTH
                and height <= gl1_scrap.BLOCK_HEIGHT
                and _load_into_scrap(r, image, name, pic, width, height, bits, nolerp))
    if not in_scrap:
        image.scrap = False
        image.texnum = TEXNUM_IMAGES + slot
        bind(r, image.texnum)
        mipmap = kind not in (ref_shared.ImageType.PIC, ref_shared.ImageType.SKY)
        is_sky = kind == ref_shared.ImageType.SKY
        if bits == 8 and r.cvars.r_scale8bittextures.value:
            # 8 bit images scaled up (three times for filtered ones at 720 lines)
            scale = 3 if not nolerp and r.vid.height >= 240 * 3 else 2
            if height == 0:
                printing.error(shared.ERR_DROP, "R_LoadPic: invalid dimensions")
                return None
            scaled = bytearray(width * height * scale * scale)
            if scale == 3:
                files_images.scale3x(pic, scaled, width, height)
            else:
                files_images.scale2x(pic, scaled, width, height)
            result = _upload_8(r, scaled, width * scale, height * scale, mipmap, is_sky)
        elif bits == 8:
            result = _upload_8(r, pic, width, height, mipmap, is_sky)
        else:
            result = upload_32(r, pic, width, height, mipmap)
        image.has_alpha = result.has_alpha
        image.upload_width, image.upload_height = result.width, result.height
        image.paletted = result.paletted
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


def find_image(r: "Gl1Renderer", name: str | None, kind: ref_shared.ImageType) -> Any:
    """The image of a name, loaded if it isn't (None if it can't be)."""
    def load(full_name: str, base: str, ext: str) -> Any:
        return files_images.load_image(full_name, base, ext, kind,
                                       r.cvars.r_retexturing.value, functools.partial(load_pic, r))

    return r.images.find(name, kind, r.models.registration_sequence, load,
                         r.cvars.r_validation.value > 0, "R_FindImage")


def register_skin(r: "Gl1Renderer", name: str) -> Any:
    return find_image(r, name, ref_shared.ImageType.SKIN)


def _delete_texture(image: Any) -> None:
    GL.glDeleteTextures(1, [image.texnum])


def free_unused_images(r: "Gl1Renderer") -> None:
    """Frees what the level didn't register (not the pics, the missing
    texture or the particles')."""
    r.images.free_unused(r.models.registration_sequence,
                         [r.notexture, r.particle_texture], _delete_texture)


def image_has_free_space(r: "Gl1Renderer") -> bool:
    return r.images.has_free_space(r.models.registration_sequence)


def init_images(r: "Gl1Renderer") -> None:
    """The scraps, the palette, and the intensity, gamma and minimum light tables."""

    # without GL1_GAMMATABLE (Yamagi's SDL2 build) the gamma is the hardware ramp's
    gamma = vectors.larger(1.0, 0.1)
    r.scraps.clear()
    r.models.registration_sequence = 1
    r.images.max_used = 0
    r.intensity = r.ri.cvar_get("gl1_intensity", "2", shared.CVAR_ARCHIVE)
    if r.intensity.value <= 1:
        r.ri.cvar_set("gl1_intensity", "1")
    state = r.state
    state.sw_gamma = gamma
    state.inverse_intensity = gamma / r.intensity.value
    r.palette[:] = files_pcx.load_palette()
    if r.config.paletted_texture:
        _, state.table_16_to_8 = r.ri.load_file("pics/16to8.dat")
        if not state.table_16_to_8:
            printing.error(shared.ERR_FATAL, "R_InitImages: Couldn't load pics/16to8.pcx")

    if gamma == 1:
        r.gamma_table[:] = bytes(range(256))
    else:
        exponent = 1.0 / gamma
        for i in range(256):
            value = math.pow((i + 0.5) / 255.5, exponent) * 255.0 + 0.5
            r.gamma_table[i] = int(vectors.clamp(value, 0, 255))
    for i in range(256):
        r.intensity_table[i] = min(int(i * r.intensity.value), 255)

    # the minimum light level (gl1_minlight), for the lightmaps (a
    # vid_restart applies it to those loaded)
    least = vectors.clamp(r.cvars.gl1_minlight.value, 0, 255)
    state.minlight_set = least != 0
    for i in range(256):
        if state.minlight_set:
            value = vectors.clamp((255.0 - least) * i / 255.0 + least, 0, 255)
            r.minlight[i] = int(value)
        else:
            r.minlight[i] = i


def shutdown_images(r: "Gl1Renderer") -> None:
    r.images.shutdown(_delete_texture)
