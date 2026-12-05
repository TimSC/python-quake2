"""gl1's images (Yamagi's gl1_image.c): the texture units and environment,
binding, the texture filters and formats, uploading (scaled to powers of two
and mipmapped by hand without non-power-of-two textures), loading pics (the
small ones into the scraps), finding them, freeing them, and the gamma,
intensity and minimum light tables.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import OpenGL.GL as GL

from client.refresh import image_cache, ref_shared
from client.refresh.files import images as files_images
from client.refresh.files import pcx as files_pcx
from client.refresh.gl1 import gl1_draw, gl1_light, gl1_main, gl1_misc, gl1_model, gl1_scrap, qgl
from common import clientserver
from common.header import shared
from common.shared import shared as shared_c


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

images = image_cache.ImageCache(Image, MAX_GLTEXTURES)
intensity_table = bytearray(256)
gamma_table = bytearray(256)
intensity: Any = None  # gl1_intensity
palette: list[tuple[int, int, int, int]] = [(0, 0, 0, 0)] * 256  # (r, g, b, a) an entry
gl_tex_solid_format = SOLID_FORMAT
gl_tex_alpha_format = GL.GL_RGBA
gl_filter_min = GL.GL_LINEAR_MIPMAP_NEAREST
gl_filter_max = GL.GL_LINEAR

_texture_env = [-1, -1]  # each unit's, as last set
_multitexture_on = False


def set_texture_palette(packed: list[int]) -> None:
    """The shared palette of paletted textures (packed as the C's unsigneds)."""
    if gl1_main.config.paletted_texture:
        table = bytearray(768)
        for i in range(256):
            table[i * 3:i * 3 + 3] = (packed[i] & 0xFF, (packed[i] >> 8) & 0xFF,
                                      (packed[i] >> 16) & 0xFF)
        qgl.extensions.color_table(qgl.GL_SHARED_TEXTURE_PALETTE_EXT, GL.GL_RGB, 256, GL.GL_RGB,
                                   GL.GL_UNSIGNED_BYTE, bytes(table))


def select_texture(unit: int) -> None:
    state = gl1_main.state
    if not gl1_main.config.multitexture or state.current_target == unit:
        return
    state.current_tmu = unit - GL.GL_TEXTURE0
    state.current_target = unit
    qgl.extensions.active_texture(unit)
    qgl.extensions.client_active_texture(unit)


def tex_env(mode: int) -> None:
    unit = gl1_main.state.current_tmu
    if mode != _texture_env[unit]:
        GL.glTexEnvi(GL.GL_TEXTURE_ENV, GL.GL_TEXTURE_ENV_MODE, mode)
        _texture_env[unit] = mode


def bind(texture: int) -> bool:
    """Binds in the current unit; False if it was bound already."""
    if gl1_main.cvars.gl_nobind.value and gl1_draw.draw_chars:
        texture = gl1_draw.draw_chars.texnum  # for timing without binds
    state = gl1_main.state
    if state.current_textures[state.current_tmu] == texture:
        return False
    state.current_textures[state.current_tmu] = texture
    GL.glBindTexture(GL.GL_TEXTURE_2D, texture)
    return True


def mbind(unit: int, texture: int) -> None:
    """Binds in the unit."""
    if unit != gl1_main.state.current_target:
        select_texture(unit)
    if gl1_main.state.current_textures[unit - GL.GL_TEXTURE0] != texture:
        bind(texture)


def enable_multitexture(enable: bool) -> None:
    """Unit 1 (the lightmaps) on or off."""
    global _multitexture_on

    if not gl1_main.config.multitexture or enable == _multitexture_on:
        return
    _multitexture_on = enable
    select_texture(GL.GL_TEXTURE1)
    if enable and not gl1_main.cvars.r_fullbright.value:
        GL.glEnable(GL.GL_TEXTURE_2D)
        tex_env(GL.GL_REPLACE if gl1_main.cvars.r_lightmap.value else GL.GL_MODULATE)
    else:
        GL.glDisable(GL.GL_TEXTURE_2D)
        tex_env(GL.GL_REPLACE)
    select_texture(GL.GL_TEXTURE0)
    tex_env(GL.GL_REPLACE)


def reset_texture_state() -> None:
    """A new context: nothing set yet."""
    global _multitexture_on

    _multitexture_on = False
    _texture_env[:] = [-1, -1]


def _unfiltered_texture() -> None:
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, GL.GL_NEAREST)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, GL.GL_NEAREST)


def _filtered_without_mipmaps() -> None:
    # gl_filter_min may be a mipmap filter; and no anisotropy without mipmaps
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, gl_filter_max)
    GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, gl_filter_max)


def _anisotropy() -> None:
    if gl1_main.config.anisotropic and gl1_main.cvars.r_anisotropic.value:
        GL.glTexParameteri(GL.GL_TEXTURE_2D, qgl.GL_TEXTURE_MAX_ANISOTROPY_EXT,
                           int(shared.Q_max(gl1_main.cvars.r_anisotropic.value, 1.0)))


def texture_mode(name: str) -> None:
    """gl_texturemode: the filters, for every texture loaded and the filtered scraps."""
    global gl_filter_min, gl_filter_max

    mode = image_cache.lookup_mode(image_cache.TEXTURE_MODES, name)
    if mode is None:
        clientserver.printf(f"bad filter name '{name}'\n")
        return
    gl_filter_min, gl_filter_max = mode
    config = gl1_main.config
    if config.anisotropic:
        if gl1_main.cvars.r_anisotropic.value > config.max_anisotropy:
            gl1_main.ri.Cvar_SetValue("r_anisotropic", config.max_anisotropy)
    else:
        gl1_main.ri.Cvar_SetValue("r_anisotropic", 0.0)

    nolerp_list = gl1_main.cvars.r_nolerp_list.string
    lerp_list = gl1_main.cvars.r_lerp_list.string
    unfiltered_2d = gl1_main.cvars.r_2d_unfiltered.value != 0
    for image in images.loaded():
        nolerp = image_cache.unfiltered(image.name, image.type, unfiltered_2d, lerp_list,
                                        nolerp_list)
        if not bind(image.texnum):
            continue  # bound already: left as it is
        if image.type not in (ref_shared.ImageType.PIC, ref_shared.ImageType.SKY):
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, gl_filter_min)
            GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, gl_filter_max)
            _anisotropy()
        elif nolerp:
            _unfiltered_texture()
        else:
            _filtered_without_mipmaps()
    for scrap in range(gl1_scrap.MAX_SCRAPS_NOLERP, gl1_scrap.MAX_SCRAPS):
        bind(TEXNUM_SCRAPS + scrap)
        if unfiltered_2d:
            _unfiltered_texture()
        else:
            _filtered_without_mipmaps()


def texture_alpha_mode(name: str) -> None:
    global gl_tex_alpha_format

    mode = image_cache.lookup_mode(ALPHA_MODES, name)
    if mode is None:
        clientserver.printf("bad alpha texture mode name\n")
        return
    gl_tex_alpha_format = mode


def texture_solid_mode(name: str) -> None:
    global gl_tex_solid_format

    mode = image_cache.lookup_mode(SOLID_MODES, name)
    if mode is None:
        clientserver.printf("bad solid texture mode name\n")
        return
    gl_tex_solid_format = mode


def image_list_command() -> None:
    """imagelist: the loaded images (scrap, type, uploaded size, paletted)."""
    sequence = gl1_model.cache.registration_sequence
    clientserver.printf("------------------\n")
    texels = used = 0
    for image in images.loaded():
        scrap = "S" if image.scrap else " "
        if image.texnum <= 0:
            continue
        in_use = ""
        if image.registration_sequence == sequence:
            in_use = "*"
            used += 1
        texels += image.upload_width * image.upload_height
        kind = image_cache.TYPE_LETTERS.get(image.type, "?")
        clientserver.printf(f"{scrap}{kind} {image.upload_width:3d} {image.upload_height:3d} "
                            f"{'PAL' if image.paletted else 'RGB'}: {image.name} "
                            f"({image.width}x{image.height}) {in_use}\n")
    clientserver.printf(f"Total texel count (not counting mipmaps): {texels}\n")
    free = image_has_free_space()
    clientserver.printf(f"Used {used} of {images.max_used} / {MAX_GLTEXTURES} images"
                        f"{', has free space' if free else ''}.\n")


def _light_scale_texture(pic: Any, width: int, height: int, only_gamma: bool) -> None:
    """The texels' colours through the intensity (unless only_gamma) and gamma
    tables, in place."""
    count = width * height
    rgb = np.frombuffer(pic, dtype=np.uint8, count=count * 4).reshape(count, 4)[:, :3]
    table = np.frombuffer(bytes(gamma_table), dtype=np.uint8)
    if not only_gamma:
        table = table[np.frombuffer(bytes(intensity_table), dtype=np.uint8)]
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


def _paletted(pic: Any, width: int, height: int) -> bytes:
    """RGBA texels as the 8 bit palette's (through the 16 to 8 bit table)."""
    out = bytearray(width * height)
    table = gl1_main.state.table_16_to_8
    for i in range(width * height):
        r, g, b = (pic[i * 4] >> 3) & 31, (pic[i * 4 + 1] >> 2) & 63, (pic[i * 4 + 2] >> 3) & 31
        out[i] = table[r | (g << 5) | (b << 11)]
    return bytes(out)


def _has_alpha(data: Any, count: int) -> bool:
    return bool(count and np.any(np.frombuffer(data, dtype=np.uint8, count=count * 4)[3::4]
                                 != 255))


def _upload_native(data: Any, width: int, height: int, mipmap: bool) -> Upload:
    """With non-power-of-two textures: as it is, the driver making the mipmaps."""
    count = width * height
    _light_scale_texture(data, width, height, not mipmap)
    has_alpha = _has_alpha(data, count)
    texture_format = gl_tex_alpha_format if has_alpha else gl_tex_solid_format
    GL.glTexParameteri(GL.GL_TEXTURE_2D, qgl.GL_GENERATE_MIPMAP, mipmap)
    GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, texture_format, width, height, 0, GL.GL_RGBA,
                    GL.GL_UNSIGNED_BYTE, bytes(data[:count * 4]))
    GL.glTexParameteri(GL.GL_TEXTURE_2D, qgl.GL_GENERATE_MIPMAP, False)
    return Upload(has_alpha, width, height)


def _scaled_size(size: int, mipmap: bool) -> int:
    """The power of two (rounded down with gl1_round_down, smaller by
    gl1_picmip) a texture is uploaded at, 1 to 256."""
    scaled = shared_c.NextPow2(size)
    if gl1_main.cvars.gl1_round_down.value and scaled > size and mipmap:
        scaled >>= 1
    if mipmap:
        scaled >>= int(gl1_main.cvars.gl1_picmip.value)
    return min(max(scaled, 1), 256)


def _upload_soft(data: Any, width: int, height: int, mipmap: bool) -> Upload:
    """Without them: resized to powers of two, mipmapped here; paletted where
    the driver can and the texture is solid (gl1_palettedtexture)."""
    scaled_width = _scaled_size(width, mipmap)
    scaled_height = _scaled_size(height, mipmap)
    count = width * height
    has_alpha = _has_alpha(data, count)
    texture_format = gl_tex_alpha_format if has_alpha else gl_tex_solid_format
    paletted = bool(qgl.extensions.color_table and gl1_main.cvars.r_palettedtextures.value
                    and not has_alpha)

    def upload(level: int, pic: Any, w: int, h: int) -> None:
        if paletted:
            GL.glTexImage2D(GL.GL_TEXTURE_2D, level, qgl.GL_COLOR_INDEX8_EXT, w, h, 0,
                            GL.GL_COLOR_INDEX, GL.GL_UNSIGNED_BYTE, _paletted(pic, w, h))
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
    _light_scale_texture(scaled, scaled_width, scaled_height, not mipmap)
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


def upload_32(data: Any, width: int, height: int, mipmap: bool) -> Upload:
    """RGBA texels into the bound texture, with its filters."""
    if gl1_main.cvars.r_scale8bittextures.value:
        files_images.smooth_color_image(data, width * height, width)
    if gl1_main.config.npot_textures:
        result = _upload_native(data, width, height, mipmap)
    else:
        result = _upload_soft(data, width, height, mipmap)
    if mipmap:
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MIN_FILTER, gl_filter_min)
        GL.glTexParameteri(GL.GL_TEXTURE_2D, GL.GL_TEXTURE_MAG_FILTER, gl_filter_max)
        _anisotropy()
    else:
        _filtered_without_mipmaps()
    return result


def _upload_8(data: Any, width: int, height: int, mipmap: bool, is_sky: bool) -> Upload:
    """Palette indices: paletted for the sky where the driver can, else as RGBA."""
    if gl1_main.config.paletted_texture and is_sky:
        GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, qgl.GL_COLOR_INDEX8_EXT, width, height, 0,
                        GL.GL_COLOR_INDEX, GL.GL_UNSIGNED_BYTE, bytes(data[:width * height]))
        _filtered_without_mipmaps()
        return Upload(False, width, height)  # (the C keeps the last upload's size)
    rgba = files_images.palette_to_rgba(data, width, height, palette)
    if rgba is None:
        return Upload(False, width, height)
    return upload_32(rgba, width, height, mipmap)


def _load_into_scrap(image: Any, name: str, pic: Any, width: int, height: int, bits: int,
                     nolerp: bool) -> bool:
    """The pic into a scrap (the first ones for unfiltered pics); False if there's no room."""
    first = 0 if nolerp else gl1_scrap.MAX_SCRAPS_NOLERP
    found = None
    if bits == 32:
        found = gl1_scrap.scraps.alloc(width, height, pic, first)
    elif bits == 8:
        rgba = files_images.palette_to_rgba(pic, width, height, palette)
        if rgba is not None:
            found = gl1_scrap.scraps.alloc(width, height, rgba, first)
    else:
        clientserver.error(shared.ERR_FATAL, f"Error: texture '{name}' has {bits} bits per "
                           "pixel, only 8 and 32 supported!\n")
    if found is None:
        return False
    scrap, x, y = found
    if nolerp and scrap >= gl1_scrap.MAX_SCRAPS_NOLERP:
        clientserver.printf(f"{name}: Nolerp image stored to lerp\n")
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


def load_pic(name: str, pic: Any, width: int, real_width: int, height: int, real_height: int,
             data_size: int, kind: ref_shared.ImageType, bits: int) -> Any:
    """An image from 8 bit (palette) or 32 bit (RGBA) texels; real_width and
    real_height are the original's size, for a high resolution replacement."""
    nolerp_list = gl1_main.cvars.r_nolerp_list.string if gl1_main.cvars.r_nolerp_list is not None \
        else None
    nolerp = image_cache.unfiltered(name, kind, gl1_main.cvars.r_2d_unfiltered.value != 0.0,
                                    gl1_main.cvars.r_lerp_list.string, nolerp_list)
    slot, image = images.free_slot("R_LoadPic: MAX_GLTEXTURES")
    if len(name) >= shared.MAX_QPATH:
        clientserver.error(shared.ERR_DROP, f'R_LoadPic: "{name}" is too long')
        return None
    image.name = name
    image.registration_sequence = gl1_model.cache.registration_sequence
    image.width = width
    image.height = height
    image.type = kind
    if kind == ref_shared.ImageType.SKIN and bits == 8:
        files_images.flood_fill_skin(pic, width, height, palette)
    if bits == 8:
        image_cache.whiten_crosshair(name, pic, width, height, palette)

    in_scrap = (kind == ref_shared.ImageType.PIC and width <= gl1_scrap.BLOCK_WIDTH
                and height <= gl1_scrap.BLOCK_HEIGHT
                and _load_into_scrap(image, name, pic, width, height, bits, nolerp))
    if not in_scrap:
        image.scrap = False
        image.texnum = TEXNUM_IMAGES + slot
        bind(image.texnum)
        mipmap = kind not in (ref_shared.ImageType.PIC, ref_shared.ImageType.SKY)
        is_sky = kind == ref_shared.ImageType.SKY
        if bits == 8 and gl1_main.cvars.r_scale8bittextures.value:
            # 8 bit images scaled up (three times for filtered ones at 720 lines)
            scale = 3 if not nolerp and gl1_main.vid.height >= 240 * 3 else 2
            if height == 0:
                clientserver.error(shared.ERR_DROP, "R_LoadPic: invalid dimensions")
                return None
            scaled = bytearray(width * height * scale * scale)
            if scale == 3:
                files_images.scale3x(pic, scaled, width, height)
            else:
                files_images.scale2x(pic, scaled, width, height)
            result = _upload_8(scaled, width * scale, height * scale, mipmap, is_sky)
        elif bits == 8:
            result = _upload_8(pic, width, height, mipmap, is_sky)
        else:
            result = upload_32(pic, width, height, mipmap)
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
            clientserver.dprintf(
                f"Warning, image '{name}' has hi-res replacement smaller than the original! "
                f"({image.width} x {image.height}) < ({real_width} x {real_height})\n")
    return image


def find_image(name: str | None, kind: ref_shared.ImageType) -> Any:
    """The image of a name, loaded if it isn't (None if it can't be)."""
    def load(full_name: str, base: str, ext: str) -> Any:
        return files_images.load_image(full_name, base, ext, kind,
                                       gl1_main.cvars.r_retexturing.value, load_pic)

    return images.find(name, kind, gl1_model.cache.registration_sequence, load,
                       gl1_main.cvars.r_validation.value > 0, "R_FindImage")


def register_skin(name: str) -> Any:
    return find_image(name, ref_shared.ImageType.SKIN)


def _delete_texture(image: Any) -> None:
    GL.glDeleteTextures(1, [image.texnum])


def free_unused_images() -> None:
    """Frees what the level didn't register (not the pics, the missing
    texture or the particles')."""
    images.free_unused(gl1_model.cache.registration_sequence,
                       [gl1_misc.notexture, gl1_misc.particle_texture], _delete_texture)


def image_has_free_space() -> bool:
    return images.has_free_space(gl1_model.cache.registration_sequence)


def init_images() -> None:
    """The scraps, the palette, and the intensity, gamma and minimum light tables."""
    global intensity

    # without GL1_GAMMATABLE (Yamagi's SDL2 build) the gamma is the hardware ramp's
    gamma = shared.Q_max(1.0, 0.1)
    gl1_scrap.scraps.clear()
    gl1_model.cache.registration_sequence = 1
    images.max_used = 0
    intensity = gl1_main.ri.Cvar_Get("gl1_intensity", "2", shared.CVAR_ARCHIVE)
    if intensity.value <= 1:
        gl1_main.ri.Cvar_Set("gl1_intensity", "1")
    state = gl1_main.state
    state.sw_gamma = gamma
    state.inverse_intensity = gamma / intensity.value
    palette[:] = files_pcx.load_palette()
    if gl1_main.config.paletted_texture:
        _, state.table_16_to_8 = gl1_main.ri.FS_LoadFile("pics/16to8.dat")
        if not state.table_16_to_8:
            clientserver.error(shared.ERR_FATAL, "R_InitImages: Couldn't load pics/16to8.pcx")

    if gamma == 1:
        gamma_table[:] = bytes(range(256))
    else:
        exponent = 1.0 / gamma
        for i in range(256):
            value = math.pow((i + 0.5) / 255.5, exponent) * 255.0 + 0.5
            gamma_table[i] = int(shared.Q_clamp(value, 0, 255))
    for i in range(256):
        intensity_table[i] = min(int(i * intensity.value), 255)

    # the minimum light level (gl1_minlight), for the lightmaps (a
    # vid_restart applies it to those loaded)
    least = shared.Q_clamp(gl1_main.cvars.gl1_minlight.value, 0, 255)
    state.minlight_set = least != 0
    for i in range(256):
        if state.minlight_set:
            value = shared.Q_clamp((255.0 - least) * i / 255.0 + least, 0, 255)
            gl1_light.minlight[i] = int(value)
        else:
            gl1_light.minlight[i] = i


def shutdown_images() -> None:
    images.shutdown(_delete_texture)
