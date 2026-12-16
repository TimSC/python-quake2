"""The native Vulkan renderer's parts that need no GPU: the 2D quads and
their batches, the swapchain's choices, the colours and the screenshot's
pixels, and the renderer's images."""

import struct
from dataclasses import fields
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from q2data.bsp import SurfaceFlags
from quake2.client.renderer.shared import ImageType
from quake2.client.renderer.vulkan import draw2d, native, swapchain, textures
from quake2.client.renderer.vulkan.materials import Material, MaterialKind
from quake2.client.renderer.vulkan.atmosphere import (
    SUN_PRESET_AZIMUTH_ELEVATION,
    SUN_PRESET_CURRENT_TIME,
)
from quake2.client.scene import RefDef
from quake2.shared.effects import RDF_NOWORLDMODEL
from scripts import compile_shaders

FIFO, MAILBOX, IMMEDIATE = 2, 1, 0
VK = SimpleNamespace(
    VK_PRESENT_MODE_FIFO_KHR=FIFO,
    VK_PRESENT_MODE_MAILBOX_KHR=MAILBOX,
    VK_PRESENT_MODE_IMMEDIATE_KHR=IMMEDIATE,
)


def test_native_renderer_registers_every_cvar_field() -> None:
    assert {field.name for field in fields(native.VkptCvars)} == {
        field for field, _, _, _ in native.CVARS
    }


def test_native_renderer_defaults_to_adaptive_tone_mapping_and_bloom() -> None:
    defaults = {cvar: value for _, cvar, value, _ in native.CVARS}
    # Q2RTX's tm_enable switches the tone curve; the port's rtx_tone_curve,
    # with its fixed curve's rtx_exposure and rtx_auto_exposure, retired
    assert defaults["tm_enable"] == "1"
    assert not {"rtx_tone_curve", "rtx_exposure", "rtx_auto_exposure"} & defaults.keys()
    assert defaults["bloom_enable"] == "1"


def test_a_quad_is_two_triangles_over_its_corners() -> None:
    color = (1, 2, 3, 4)
    vertices = draw2d.quad_vertices(10, 20, 30, 40, 0.0, 0.25, 0.5, 1.0, color)

    assert vertices == [
        (10, 20, 0.0, 0.25, color), (40, 20, 0.5, 0.25, color), (10, 60, 0.0, 1.0, color),
        (10, 60, 0.0, 1.0, color), (40, 20, 0.5, 0.25, color), (40, 60, 0.5, 1.0, color),
    ]


def test_quads_batch_by_texture_in_drawing_order() -> None:
    drawing = object.__new__(draw2d.Draw2D)
    drawing.begin()
    first, second = object(), object()
    drawing.quad(first, 0, 0, 1, 1)
    drawing.quad(first, 1, 0, 1, 1)
    drawing.quad(second, 2, 0, 1, 1)
    drawing.quad(first, 3, 0, 1, 1)  # after the second: a batch of its own, to keep the order

    assert [(batch.texture, len(batch.vertices)) for batch in drawing.batches] == [
        (first, 12), (second, 6), (first, 6),
    ]
    packed = draw2d.pack_vertices(drawing.batches)
    assert packed.dtype.itemsize == 20 and len(packed) == 24
    assert packed["position"][12].tolist() == [2, 0]
    assert packed["color"][0].tolist() == [255, 255, 255, 255]


def test_ungraded_quads_batch_apart() -> None:
    # Q2RTX shows its traced view without vid_gamma or the intensity, which
    # the rest of the 2D drawing keeps.
    drawing = object.__new__(draw2d.Draw2D)
    drawing.begin()
    texture = object()
    drawing.quad(texture, 0, 0, 1, 1)
    drawing.quad(texture, 1, 0, 1, 1, graded=False)
    drawing.quad(texture, 2, 0, 1, 1, graded=False)
    assert [(batch.graded, len(batch.vertices)) for batch in drawing.batches] == [
        (True, 6), (False, 12),
    ]


def test_present_modes_follow_vsync() -> None:
    assert swapchain.choose_present_mode(VK, [FIFO, MAILBOX, IMMEDIATE], True) == FIFO
    assert swapchain.choose_present_mode(VK, [FIFO, MAILBOX, IMMEDIATE], False) == IMMEDIATE
    assert swapchain.choose_present_mode(VK, [FIFO, MAILBOX], False) == MAILBOX
    assert swapchain.choose_present_mode(VK, [FIFO], False) == FIFO


def test_the_swapchain_takes_the_surfaces_size_or_the_windows_within_limits() -> None:
    def extent(width: int, height: int) -> Any:
        return SimpleNamespace(width=width, height=height)

    fixed = SimpleNamespace(currentExtent=extent(800, 600))
    assert swapchain.choose_extent(fixed, 640, 480) == (800, 600)
    free = SimpleNamespace(currentExtent=extent(0xFFFFFFFF, 0xFFFFFFFF),
                           minImageExtent=extent(1, 1), maxImageExtent=extent(1024, 512))
    assert swapchain.choose_extent(free, 2048, 300) == (1024, 300)


def test_unshaded_colours_show_as_given_through_the_2d_shader() -> None:
    gamma, intensity = 1 / 1.2, 1.5
    value = native.unshaded(0.3, gamma, intensity)
    assert (value * intensity) ** gamma == pytest.approx(0.3)


def test_screenshots_are_rgb_rows_from_bgra_or_rgba() -> None:
    pixels = np.array([[1, 2, 3, 255], [4, 5, 6, 255]], dtype=np.uint8).reshape(-1)
    assert native.screenshot_rgb(pixels, 2, 1, native.BGRA8) == bytes([3, 2, 1, 6, 5, 4])
    assert native.screenshot_rgb(pixels, 1, 2, 37) == bytes([1, 2, 3, 4, 5, 6])


def test_compiled_shaders_are_named_after_their_stage() -> None:
    shaders = compile_shaders.SHADERS
    assert compile_shaders.output_name(shaders / "world.comp") == shaders / "world.spv"
    assert compile_shaders.output_name(shaders / "draw2d.frag") == shaders / "draw2d.frag.spv"


def _renderer() -> native.VkptRenderer:
    def cvar_get(name: str, default: str, _flags: int) -> Any:
        return SimpleNamespace(name=name, string=default, value=float(default)
                               if default.replace(".", "").isdigit() else 0.0, modified=False)

    imports = SimpleNamespace(cvar_get=cvar_get, add_command=lambda *_: None,
                              cvar_set=lambda *_: None, paused_by_command=lambda: False,
                              set_hud_alpha=None)
    renderer = native.VkptRenderer(imports)  # type: ignore[arg-type]
    renderer.register_cvars()
    renderer.palette[:] = [(i, i, i, 255) for i in range(255)] + [(0, 0, 0, 0)]
    return renderer


def test_rasterized_images_keep_rgba_texels_and_the_sky_does_not() -> None:
    renderer = _renderer()
    pic = renderer.load_pic("pics/conchars.pcx", bytes([7, 255, 9, 10]), 2, 0, 2, 0, 4,
                            ImageType.PIC, 8)
    wall = renderer.load_pic("textures/e1u1/window.wal", bytes([1, 2, 3, 4]), 2, 0, 2, 0, 4,
                             ImageType.WALL, 8)
    sky = renderer.load_pic("env/unit1_rt.pcx", bytes(4), 2, 0, 2, 0, 4, ImageType.SKY, 8)

    assert pic.pixels is not None and pic.pixels.shape == (2, 2, 4)
    assert pic.pixels[0, 0].tolist() == [7, 7, 7, 255]
    assert pic.has_alpha and pic.nearest  # conchars is on r_nolerp_list
    # the walls are drawn for the translucent surfaces, which the tracer leaves out
    assert wall.pixels is not None and not wall.nearest
    assert sky.pixels is None  # the tracer draws the sky
    assert len({pic.texnum, wall.texnum, sky.texnum}) == 3 and pic.texnum
    assert (wall.width, wall.height) == (2, 2)


def test_a_true_colour_pic_keeps_its_original_size() -> None:
    renderer = _renderer()
    rgba = np.arange(4 * 4 * 4, dtype=np.uint8).reshape(4, 4, 4)
    pic = renderer.load_pic("pics/m_main.png", rgba, 4, 2, 4, 2, rgba.nbytes, ImageType.PIC, 32)

    assert pic.pixels is not None and pic.pixels.shape == (4, 4, 4)
    assert np.array_equal(pic.pixels, rgba)
    assert (pic.width, pic.height) == (2, 2)  # drawn at the original's size


def test_ui_filtering_updates_cached_pictures_and_characters_independently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from quake2.shared.game_api import CVAR_ARCHIVE

    registered = {name: (default, flags) for _, name, default, flags in native.CVARS}
    assert registered["pt_bilerp_chars"] == ("0", CVAR_ARCHIVE)
    assert registered["pt_bilerp_pics"] == ("0", CVAR_ARCHIVE)

    renderer = _renderer()
    renderer.samplers = SimpleNamespace(nearest="nearest", linear="linear")
    renderer.device = object()
    font, picture, crosshair = [
        renderer.load_pic(f"pics/{name}.pcx", bytes(4), 2, 0, 2, 0, 4, ImageType.PIC, 8)
        for name in ("conchars", "m_main", "ch1")
    ]
    renderer.draw_chars = font
    assert [renderer._ui_sampler(image) for image in (font, picture, crosshair)] == [
        "nearest", "nearest", "nearest",
    ]

    events: list[Any] = []
    monkeypatch.setattr(renderer, "_wait_frame", lambda _: events.append("wait"))
    for image in (font, picture, crosshair):
        image.texture = SimpleNamespace(
            set_sampler=lambda sampler, name=image.name: events.append((name, sampler)),
        )
    renderer.cvars.bilerp_chars.value = 1
    renderer.cvars.bilerp_chars.modified = True
    renderer._refresh_ui_samplers(renderer.device)
    assert events == ["wait", (font.name, "linear")]

    events.clear()
    renderer.cvars.bilerp_pics.value = 1
    renderer.cvars.bilerp_pics.modified = True
    renderer._refresh_ui_samplers(renderer.device)
    renderer._refresh_ui_samplers(renderer.device)
    assert events == ["wait", (picture.name, "linear"), (crosshair.name, "nearest")]


def test_mipmaps_halve_down_to_one_texel_averaging_blocks() -> None:
    assert textures.mip_levels(8, 2) == 4 and textures.mip_levels(1, 1) == 1
    pixels = np.zeros((2, 8, 4), dtype=np.uint8)
    pixels[0, 0] = 255
    pixels[:, 4:] = 100

    chain = textures.mip_chain(pixels, textures.mip_levels(8, 2))
    assert [level.shape[:2] for level in chain] == [(2, 8), (1, 4), (1, 2), (1, 1)]
    assert chain[1][0, 0].tolist() == [64] * 4  # (255 + 0 + 0 + 0) / 4, rounded
    assert chain[1][0, 2].tolist() == [100] * 4
    # a level one texel high halves across only: (64, 0, 100, 100), (32, 100), (66)
    assert chain[3][0, 0].tolist() == [66] * 4


def test_srgb_mipmaps_average_colour_as_linear_light() -> None:
    pixels = np.zeros((2, 2, 4), dtype=np.uint8)
    pixels[0, 0] = 255
    pixels[1, 1, :3] = 100

    chain = textures.mip_chain(pixels, 2, srgb=True)
    # A quarter of white is 0.25 linear, sRGB 137 (not the byte mean, 64,
    # nor 100's own share); alpha averages as stored.
    colour = (1.0 + ((100 / 255 + 0.055) / 1.055) ** 2.4) / 4
    expected = round((1.055 * colour ** (1 / 2.4) - 0.055) * 255)
    assert chain[1][0, 0].tolist() == [expected] * 3 + [64]
    flat = np.full((2, 2, 4), 100, dtype=np.uint8)
    assert textures.mip_chain(flat, 2, srgb=True)[1][0, 0].tolist() == [100] * 4


def _drawing() -> draw2d.Draw2D:
    drawing = object.__new__(draw2d.Draw2D)
    drawing.begin()
    return drawing


def test_a_view_under_water_is_drawn_off_screen_and_warped_into_its_place() -> None:
    drawing = _drawing()
    hud, scene_texture, weapon = object(), object(), object()
    drawing.quad(hud, 0, 0, 8, 8)
    start = drawing.mark()
    drawing.quad(scene_texture, 10, 20, 320, 200)
    drawing.view(lambda *_: None, 0)
    blend = (0.0, 0.1, 0.2, 0.3)

    assert drawing.warp(start, (640, 400), 10, 20, 320, 200, 1.5, blend)
    assert [getattr(item, "texture", None) for item in drawing.offscreen[:1]] == [scene_texture]
    assert len(drawing.offscreen) == 2  # the traced view's quad, then the raster view
    warp = drawing.batches[-1]
    assert isinstance(warp, draw2d.Warp)
    assert warp.coords == pytest.approx((10 / 640, 20 / 400, 330 / 640, 220 / 400))
    assert warp.quad.vertices[0][:4] == (10, 20, 10 / 640, 20 / 400)
    constants = struct.unpack("<16f", draw2d.warp_constants(640, 400, warp))
    assert constants[4:13] == pytest.approx((*warp.coords, *blend, 1.5))

    # one a frame: another view is drawn as it is
    second = drawing.mark()
    drawing.quad(weapon, 0, 0, 1, 1)
    assert not drawing.warp(second, (640, 400), 0, 0, 1, 1, 0.0, blend)
    assert drawing.batches[-1].texture is weapon  # type: ignore[union-attr]


def _fills(renderer: native.VkptRenderer, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    fills: list[Any] = []
    monkeypatch.setattr(renderer, "_fill", lambda *args: fills.append(args[4]))
    return fills


@pytest.mark.parametrize("polyblend", [0.0, 1.0])
def test_the_screen_blend_follows_gl_polyblend(polyblend: float,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    renderer = _renderer()
    renderer.cvars.gl_polyblend.value = polyblend
    fills = _fills(renderer, monkeypatch)
    refdef = RefDef(width=320, height=200, rdflags=RDF_NOWORLDMODEL)
    refdef.blend[:] = (1.0, 0.0, 0.0, 0.5)

    renderer.render_frame(refdef)
    blends = [fill for fill in fills if fill == (1.0, 0.0, 0.0, 0.5)]
    assert len(blends) == int(polyblend)


def test_the_tone_curve_takes_over_the_screen_blend(monkeypatch: pytest.MonkeyPatch) -> None:
    # Q2RTX mixes the blend into the traced view's HDR before its tone
    # curve, so the traced view draws no blend over it
    renderer = _renderer()
    renderer.view.world_model = object()  # type: ignore[assignment]
    renderer.tracer = object()  # type: ignore[assignment]
    fills = _fills(renderer, monkeypatch)
    monkeypatch.setattr(renderer, "_trace", lambda refdef: object())
    monkeypatch.setattr(renderer, "_raster", lambda refdef, fill: None)
    monkeypatch.setattr(renderer, "set_light_level", lambda refdef: None)
    refdef = RefDef(width=320, height=200)
    refdef.blend[:] = (0.5, 0.3, 0.2, 0.4)

    renderer.render_frame(refdef)
    assert fills == []
    # tm_blend_enable 0 leaves the tone curve no blend
    assert renderer._screen_blend(refdef) == pytest.approx((0.5, 0.3, 0.2, 0.4))
    renderer.cvars.blend_enable.value = 0
    assert renderer._screen_blend(refdef) == (0.0, 0.0, 0.0, 0.0)


def test_sun_direction_follows_the_preset() -> None:
    renderer = _renderer()
    # The fixed presets take their direction from the table, not the clock.
    for preset, expected in SUN_PRESET_AZIMUTH_ELEVATION.items():
        renderer.cvars.sun_preset.value = preset
        assert renderer._sun_direction() == expected
    # sun_preset 0 falls back to the manually entered direction.
    renderer.cvars.sun_preset.value = 0
    assert renderer._sun_direction() == (345.0, 45.0)  # sun_azimuth, sun_elevation


def test_sun_direction_from_the_clock_is_a_valid_direction() -> None:
    renderer = _renderer()
    renderer.cvars.sun_preset.value = SUN_PRESET_CURRENT_TIME
    azimuth, elevation = renderer._sun_direction()
    assert -180.0 <= azimuth <= 180.0 and -90.0 <= elevation <= 90.0


def test_the_media_pack_is_mounted_only_when_rtx_media_is_set() -> None:
    renderer = _renderer()
    calls: list[str] = []

    def add_pack(path: str) -> Any:
        calls.append(path)
        return object()

    renderer.ri.add_pack = add_pack
    renderer._mount_media_pack()  # rtx_media is empty: nothing is mounted
    assert calls == [] and renderer.media_search is None

    renderer.media_pack.string = "/data/q2rtx_media.pkz"
    renderer._mount_media_pack()
    assert calls == ["/data/q2rtx_media.pkz"] and renderer.media_search is not None


def test_the_media_pack_is_unmounted_again() -> None:
    renderer = _renderer()
    removed: list[Any] = []
    renderer.ri.remove_pack = removed.append
    handle = object()
    renderer.media_search = handle
    renderer._unmount_media_pack()
    assert removed == [handle] and renderer.media_search is None


def test_surface_is_translucent_follows_the_resolved_material_kind() -> None:
    # The raster pass draws the surfaces Q2RTX's transparent pass does: the
    # water, slime, glass and transparent kinds, and -- with no material
    # definition for the texture -- the transparent flag alone.
    renderer = _renderer()
    renderer.model_materials = {
        "textures/e1u1/bluwter": Material(kind=MaterialKind.WATER),
        "textures/e1u1/floor1_1": Material(kind=MaterialKind.REGULAR, is_light=True),
    }

    def surface(name: str, flags: int) -> Any:
        return SimpleNamespace(
            texinfo=SimpleNamespace(flags=flags, image=SimpleNamespace(name=name)),
        )

    warp, trans = SurfaceFlags.WARP, SurfaceFlags.TRANS33 | SurfaceFlags.TRANS66
    assert renderer.surface_is_translucent(surface("textures/e1u1/bluwter.wal", warp))
    assert not renderer.surface_is_translucent(surface("textures/e1u1/bluwter.wal", 0))
    # A light material's transparent surface stays traced, not drawn here.
    assert not renderer.surface_is_translucent(surface("textures/e1u1/floor1_1.wal", trans))
    # No material definition: the transparent flag decides, as before.
    assert renderer.surface_is_translucent(surface("textures/none.wal", trans))
    assert not renderer.surface_is_translucent(surface("textures/none.wal", 0))


def test_native_renderer_registers_q2rtx_denoiser_cvars_with_its_defaults() -> None:
    from quake2.client.renderer.vulkan.world import Denoiser

    registered = {cvar: (value, flags) for _, cvar, value, flags in native.CVARS}
    assert registered["flt_enable"] == ("1", 0)
    for setting in fields(Denoiser):
        value, flags = registered[f"flt_{setting.name}"]
        assert float(value) == setting.default
        assert flags == 0
    # flt_enable replaces the preview's rtx_denoise in vkpt.
    assert "rtx_denoise" not in registered


def test_native_renderer_registers_q2rtx_reflection_and_refraction_cvars() -> None:
    registered = {cvar: (value, flags) for _, cvar, value, flags in native.CVARS}
    assert registered["pt_reflect_refract"] == ("2", 0)
    assert registered["pt_water_density"] == ("0.5", 0)


def test_native_renderer_registers_q2rtx_bounce_and_specular_cvars() -> None:
    from quake2.shared.game_api import CVAR_ARCHIVE

    registered = {cvar: (value, flags) for _, cvar, value, flags in native.CVARS}
    assert registered["pt_num_bounce_rays"] == ("1", CVAR_ARCHIVE)
    assert registered["pt_sun_bounce_range"] == ("2000", 0)
    assert registered["pt_direct_roughness_threshold"] == ("0.18", 0)
    assert registered["pt_fake_roughness_threshold"] == ("0.20", 0)
    assert registered["pt_specular_anti_flicker"] == ("2", 0)
    assert registered["pt_sun_specular"] == ("1.0", 0)
    assert registered["pt_specular_mis"] == ("1", 0)
    assert registered["pt_ndf_trim"] == ("0.9", 0)
    assert registered["pt_toksvig"] == ("1", 0)
    # Q2RTX's switches for taking the lighting apart (world.LightingSwitches)
    assert registered["pt_direct_polygon_lights"] == ("1", 0)
    assert registered["pt_direct_dyn_lights"] == ("1", 0)
    assert registered["pt_direct_sun_light"] == ("1", 0)
    assert registered["pt_indirect_polygon_lights"] == ("1", 0)
    assert registered["pt_indirect_dyn_lights"] == ("1", 0)
    assert registered["pt_roughness_override"] == ("-1", 0)
    assert registered["pt_metallic_override"] == ("-1", 0)
    assert registered["pt_bump_scale"] == ("1.0", 0)
    # the auto exposure's limits (world.ToneCurve)
    assert registered["tm_min_luminance"] == ("0.0002", 0)
    assert registered["tm_max_luminance"] == ("1.0", 0)
    assert registered["tm_enable"] == ("1", 0)
    assert registered["pt_cameras"] == ("1", 0)
    assert registered["gr_enable"] == ("1", 0)
    assert registered["gr_intensity"] == ("2.0", 0)
    assert registered["gr_eccentricity"] == ("0.75", 0)


def test_the_physical_sky_clips_its_light_near_the_sun_as_q2rtxs_remove_sun(
    monkeypatch: Any,
) -> None:
    # Q2RTX's env_map(remove_sun) holds the sky its light samples and
    # indirect rays see under (1 - cos) * 200, before pt_env_scale; the
    # port's cube is baked already scaled, so the clip is scaled with it.
    renderer = _renderer()
    calls: list[dict[str, Any]] = []
    renderer.tracer = SimpleNamespace(  # type: ignore[assignment]
        sky_capacity=1, set_sky=lambda *args, **kwargs: calls.append(kwargs))
    faces = (np.zeros((1, 1, 4), dtype=np.uint8),) * 6
    monkeypatch.setattr(renderer, "_bake_atmosphere", lambda *_: (faces, (1.0, 1.0, 1.0)))
    monkeypatch.setattr(renderer, "_bake_space", lambda *_: (faces, (1.0, 1.0, 1.0)))
    monkeypatch.setattr(native, "sky_luminance", lambda _faces: 1.0)
    cvars = renderer.cvars
    cvars.physical_sky.value = 1
    cvars.physical_sky_brightness.value = 1.0
    renderer._frame_sun(0.0)
    assert calls[-1]["sun_clip"] == pytest.approx(200.0 * 2.0 ** -1.0)

    cvars.physical_sky_space.value = 1
    renderer._frame_sun(0.0)
    assert calls[-1]["sun_clip"] == pytest.approx(200.0 * 0.3)


def test_with_the_physical_sky_off_the_sky_box_is_q2rtxs_static_environment() -> None:
    # Q2RTX's ENVIRONMENT_STATIC: the sky box times pt_envmap_brightness and
    # pt_env_scale, desaturated by pt_envmap_desaturate, and its sky lights
    # weighed by half its mean stored colour's luminance times pt_env_scale.
    from quake2.client.renderer.vulkan.world import StaticSky

    renderer = _renderer()
    renderer.tracer = SimpleNamespace(  # type: ignore[assignment]
        sky_capacity=1, set_sky=lambda *args, **kwargs: None,
        static_sky=StaticSky(), sky_light_mass=0.0)
    face = np.zeros((2, 2, 4), dtype=np.uint8)
    face[..., :3] = (255, 0, 0)
    renderer.sky_box = (face,) * 6, 0.0, (0.0, 0.0, 1.0)
    cvars = renderer.cvars
    cvars.physical_sky.value = 0
    cvars.physical_sky_brightness.value = 0.0
    cvars.envmap_brightness.value = 0.5
    cvars.envmap_desaturate.value = 0.1
    assert renderer._frame_sun(0.0) is None
    tracer = renderer.tracer
    assert tracer.static_sky == StaticSky(pytest.approx(0.5 * 0.25), pytest.approx(0.1))
    assert tracer.sky_light_mass == pytest.approx(0.2126 * 0.25 * 0.5)


@pytest.mark.parametrize(("paused", "accumulation", "photo"),
                         [(True, 1, True), (True, 0, False), (False, 1, False)])
def test_the_pause_command_starts_q2rtxs_photo_mode(paused: bool, accumulation: float,
                                                     photo: bool) -> None:
    # Q2RTX's cl_paused 2 with pt_accumulation_rendering
    renderer = _renderer()
    renderer.ri.paused_by_command = lambda: paused
    renderer.cvars.accumulation.value = accumulation
    mode = renderer._reference_mode(RefDef(width=320, height=200), None)
    assert (mode is not None) == photo


@pytest.mark.parametrize(("accumulation", "accumulated", "hud_alpha"),
                         [(1, 1, 1.0), (1, 5 + 128 + 25, 0.5), (1, 5 + 128 + 60, 0.0),
                          (2, 1, 0.0), (0, 1, None)])
def test_the_photo_mode_fades_or_hides_the_hud(accumulation: float, accumulated: int,
                                               hud_alpha: float | None) -> None:
    # Q2RTX's SCR_SetHudAlpha: with pt_accumulation_rendering 1 the HUD
    # fades with the progress line, over 50 frames once the frames are
    # averaged; with 2 it is hidden at once
    renderer = _renderer()
    alphas: list[float] = []
    renderer.ri.set_hud_alpha = alphas.append
    renderer.cvars.accumulation.value = accumulation
    renderer.cvars.accumulation_frames.value = 128
    renderer.reference_mode = native.ReferenceMode(1.0, 4, 0.0)
    renderer.photo_mode.accumulated = accumulated
    renderer._draw_photo_progress(RefDef(width=320, height=200))
    assert alphas == ([] if hud_alpha is None else [hud_alpha])


def test_the_alpha_scale_fades_the_2d_drawing_until_the_next_frame() -> None:
    renderer = _renderer()
    renderer.set_alpha_scale(0.5)
    assert renderer._faded((10, 20, 30, 255)) == (10, 20, 30, 128)
    renderer.begin_frame(0.0)
    assert renderer._faded((10, 20, 30, 255)) == (10, 20, 30, 255)
