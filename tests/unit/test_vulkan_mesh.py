"""The tracing mesh uses the BSP's oriented edges and world model."""

import re
from pathlib import Path

import numpy as np
import pytest

from q2data.bsp import SurfaceFlags
from quake2.client.renderer.vulkan.materials import Material, MaterialKind
from quake2.client.renderer.vulkan.mesh import face_ring, world_mesh
from tests.q2data.builders import TEXTURE, box_room
from tests.unit.media_pack import bright_pack


def test_world_mesh_triangulates_signed_edges_with_bsp_normals() -> None:
    bsp = box_room()
    ring = face_ring(bsp, 0)

    # Reverse the face's first edge in place, leaving its sign: the ring the
    # mesh fans follows the edge's direction.
    edge = int(bsp.surf_edges[int(bsp.faces[0]["first_edge"])])
    bsp.edges["v"][edge] = bsp.edges["v"][edge][::-1]
    flipped = face_ring(bsp, 0)
    assert flipped != ring

    mesh = world_mesh(bsp)

    assert mesh.indices.shape == (12, 3)
    # A face's fan runs (p0, p[i + 2], p[i + 1]) of its ring, the reverse of the
    # ring's own order, so a triangle's normal is the face's normal: the light
    # lists look a surface up by the point a little along it.
    np.testing.assert_array_equal(mesh.indices[0], [flipped[0], flipped[2], flipped[1]])
    np.testing.assert_array_equal(mesh.indices[1], [flipped[0], flipped[3], flipped[2]])
    np.testing.assert_array_equal(mesh.normals[:2], [[-1, 0, 0], [-1, 0, 0]])
    np.testing.assert_array_equal(mesh.material_indices, np.repeat(np.arange(6), 2))
    # Each triangle remembers its BSP face, for the security cameras' picks.
    np.testing.assert_array_equal(mesh.faces, np.repeat(np.arange(6), 2))


def test_world_mesh_excludes_sky_surfaces_and_brush_models() -> None:
    bsp = box_room()
    bsp.texinfo["flags"][1] = SurfaceFlags.SKY
    bsp.models["num_faces"][0] = 5

    mesh = world_mesh(bsp)

    assert mesh.indices.shape == (8, 3)
    np.testing.assert_array_equal(mesh.material_indices, [0, 0, 2, 2, 3, 3, 4, 4])


def test_world_mesh_keeps_nodraw_surfaces_unless_asked_to_drop_them() -> None:
    # Q2RTX traces the SURF_NODRAW surfaces by default; its pt_enable_nodraw
    # cvar removes them.
    bsp = box_room()
    bsp.texinfo["flags"][0] = SurfaceFlags.NODRAW
    bsp.models["num_faces"][0] = 5

    kept = world_mesh(bsp)
    dropped = world_mesh(bsp, drop_nodraw=True)

    assert kept.indices.shape == (10, 3)
    np.testing.assert_array_equal(kept.material_indices, [0, 0, 1, 1, 2, 2, 3, 3, 4, 4])
    assert dropped.indices.shape == (8, 3)
    np.testing.assert_array_equal(dropped.material_indices, [1, 1, 2, 2, 3, 3, 4, 4])


def test_trace_frame_matches_shader_layout() -> None:
    from quake2.client.renderer.vulkan.world import (
        FRAME_BYTES,
        LIGHTING_ROW,
        LightingSwitches,
        PreviewCamera,
        _frame_data,
    )
    from quake2.client.scene import DynamicLight

    camera = PreviewCamera((1.0, 2.0, 3.0), (0.0, 0.0, 0.0))
    light = DynamicLight(np.array([4.0, 5.0, 6.0]), np.array([1.0, 0.5, 0.0]), 200.0)

    frame = _frame_data(camera, 320, 240, [light], preview_lamp=False)

    assert frame.nbytes == FRAME_BYTES
    np.testing.assert_array_equal(
        frame[:6],
        [
            [1, 2, 3, 320],
            [1, 0, 0, 240],
            [0, -1, 0, 1],
            [0, 0, 0.75, 0],
            # Q2RTX sphere light: radius 10, colour scaled by intensity / 25.
            [4, 5, 6, 10],
            [8, 4, 0, 0],
        ],
    )
    # and the lighting switches at Q2RTX's defaults
    switches = np.zeros_like(frame)
    LightingSwitches().write(switches)
    np.testing.assert_array_equal(frame[LIGHTING_ROW:LIGHTING_ROW + 2],
                                  switches[LIGHTING_ROW:LIGHTING_ROW + 2])
    assert not frame[6:LIGHTING_ROW].any()


def test_emissive_polygon_sampling_uses_area_and_emission() -> None:
    # The per-cluster lists end with the level-wide run instances sample: the
    # indices of every light polygon, in light order.
    from quake2.client.renderer.vulkan import light_lists

    mesh = world_mesh(box_room())
    radiance = np.zeros(len(mesh.indices), np.float32)
    radiance[0] = 1.0
    radiance[2] = 3.0

    lists = light_lists.build_light_lists(
        box_room(), mesh.positions, mesh.indices, radiance, 7
    )

    start, end = int(lists.offsets[-2]), int(lists.offsets[-1])
    np.testing.assert_array_equal(lists.lights[start:end], [0, 1])
    # Each light polygon is the emissive triangle, with the emitter's surface
    # index (triangle times the stride) and radiance in the tail row.
    np.testing.assert_array_equal(
        lists.polygons[:, :3, :3], mesh.positions[mesh.indices[[0, 2]]]
    )
    np.testing.assert_array_equal(lists.polygons[:, 3, 0], [0, 14])
    np.testing.assert_array_equal(lists.polygons[:, 3, 1], [1.0, 3.0])
    # World lights carry no baked colour: the shader reads the emitter surface.
    assert not lists.polygons[:, :3, 3].any()


def test_trace_size_preserves_view_aspect_at_configured_scale() -> None:
    from quake2.client.renderer.vulkan.world import trace_size

    assert trace_size(1280, 720, 75) == (960, 540)
    assert trace_size(641, 401, 50) == (321, 201)
    assert trace_size(640, 400, 150) == (640, 400)
    assert trace_size(640, 400, 0) == (160, 100)


def test_temporal_history_rejects_camera_cuts_and_live_light_changes() -> None:
    from quake2.client.renderer.vulkan.world import (
        HistoryMode,
        PreviewCamera,
        _frame_data,
        _history_mode,
    )
    from quake2.client.scene import DynamicLight

    def frame(x: float = 0, yaw: float = 0, light: bool = False) -> np.ndarray:
        lights = [DynamicLight(intensity=128)] if light else []
        return _frame_data(PreviewCamera((x, 0, 0), (0, yaw, 0)), 640, 400, lights)

    previous = frame()
    assert _history_mode(previous, previous, True) == HistoryMode.STATIC
    assert _history_mode(previous, previous, True, instances_changed=True) == HistoryMode.REPROJECT
    assert _history_mode(previous, previous, False, instances_changed=True) == HistoryMode.RESET
    assert _history_mode(frame(8, 5), previous, True) == HistoryMode.REPROJECT
    assert _history_mode(frame(8, 5), previous, False) == HistoryMode.RESET
    assert _history_mode(frame(1000), previous, True) == HistoryMode.RESET
    assert _history_mode(frame(yaw=180), previous, True) == HistoryMode.RESET
    assert _history_mode(frame(light=True), previous, True) == HistoryMode.RESET


def test_inline_model_mesh_uses_its_own_face_range() -> None:
    bsp = box_room()
    bsp.models = np.repeat(bsp.models, 2)
    bsp.models["first_face"] = [1, 0]
    bsp.models["num_faces"] = [5, 1]

    world = world_mesh(bsp)
    brush = world_mesh(bsp, 1)

    assert len(world.indices) == 10
    np.testing.assert_array_equal(brush.material_indices, [0, 0])
    np.testing.assert_array_equal(brush.normals, [[-1, 0, 0], [-1, 0, 0]])
    assert (brush.positions[brush.indices, 0] == 128).all()


def test_temporal_history_resets_when_reflections_are_toggled() -> None:
    from quake2.client.renderer.vulkan.world import (
        MATERIAL_ROW,
        SKY_ROW,
        HistoryMode,
        PreviewCamera,
        _frame_data,
        _history_mode,
    )

    camera = PreviewCamera((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
    previous = _frame_data(camera, 640, 400, [])
    current = previous.copy()
    current[MATERIAL_ROW, 1] = 1
    assert _history_mode(current, previous, True) == HistoryMode.RESET

    current = previous.copy()
    current[SKY_ROW, 3] = 0.125
    assert _history_mode(current, previous, True) == HistoryMode.RESET


def test_sun_changes_reset_lighting_history_but_exposure_does_not() -> None:
    from quake2.client.renderer.vulkan.world import (
        DISPLAY_ROW,
        SUN_ROW,
        HistoryMode,
        PreviewCamera,
        SunLight,
        _frame_data,
        _history_mode,
    )

    camera = PreviewCamera((0, 0, 0), (0, 0, 0))
    previous = _frame_data(camera, 640, 400, [])
    current = previous.copy()
    current[DISPLAY_ROW, 0] = 1
    assert _history_mode(current, previous, True) == HistoryMode.STATIC

    SunLight(90, 30, 12, (2, 1, 0), 0.5).write(current)
    np.testing.assert_allclose(current[SUN_ROW], [0, np.sqrt(0.75), 0.5, np.cos(np.pi / 36)],
                               atol=1e-7)
    np.testing.assert_array_equal(current[SUN_ROW + 1], [2, 1, 0, 0.5])
    assert _history_mode(current, previous, True) == HistoryMode.RESET

    # a set sun shines no more, but keeps its direction for the sky's sun
    # clip (Q2RTX's sun_direction_envmap)
    current = previous.copy()
    SunLight(90, -30, 1, (2, 1, 0)).write(current)
    np.testing.assert_allclose(current[SUN_ROW], [0, np.sqrt(0.75), -0.5, 0], atol=1e-7)
    np.testing.assert_array_equal(current[SUN_ROW + 1], previous[SUN_ROW + 1])

    # from orbit the sun doesn't set; and it turns with the sky
    SunLight(90, -30, 1, (2, 1, 0), orbit=True).write(current, (0, 0, 1), np.pi / 2)
    np.testing.assert_allclose(current[SUN_ROW, :3], [-np.sqrt(0.75), 0, -0.5], atol=1e-7)


def test_bloom_switches_underwater_and_fades_out_when_resurfacing() -> None:
    from quake2.client.renderer.vulkan.world import Bloom, BloomTransition

    transition = BloomTransition()
    dry = Bloom(0.002, 0.03)
    wet = Bloom(0.2, 0.04)
    assert transition.sample(dry, wet, 0.0, False) == dry
    assert transition.sample(dry, wet, 0.4, True) == Bloom(0.2, 0.03)
    assert transition.sample(dry, wet, 0.7, True) == Bloom(0.2, 0.03)
    resurfaced = transition.sample(dry, wet, 0.8, False)
    np.testing.assert_allclose(
        [resurfaced.intensity, resurfaced.sigma],
        [0.7 * wet.intensity + 0.3 * dry.intensity, 0.7 * wet.sigma + 0.3 * dry.sigma],
    )
    assert transition.sample(dry, wet, 1.3, False) == dry


def test_tone_curve_parameters_are_postprocess_state() -> None:
    from quake2.client.renderer.vulkan.world import (
        TONE_ROW,
        HistoryMode,
        PreviewCamera,
        ToneCurve,
        _frame_data,
        _history_mode,
    )

    camera = PreviewCamera((0, 0, 0), (0, 0, 0))
    before = _frame_data(camera, 640, 480, [])
    after = before.copy()
    settings = ToneCurve(display_range=64, knee=2, white_point=0, reinhard_mix=-1)
    settings.write(after, -1.0)

    np.testing.assert_allclose(after[TONE_ROW], [32, -12, 12, -1])
    np.testing.assert_allclose(after[TONE_ROW + 1], [-1, 0.999, 1.001, 0])
    assert _history_mode(after, before, True) == HistoryMode.STATIC


def test_the_screen_blend_is_capped_as_q2rtxs() -> None:
    from quake2.client.renderer.vulkan.world import BLEND_ROW, PreviewCamera, ToneCurve, _frame_data

    frame = _frame_data(PreviewCamera((0, 0, 0), (0, 0, 0)), 640, 480, [])
    # the underwater blend's alpha of 0.4 is held to tm_blend_max_alpha
    ToneCurve(blend=(0.5, 0.3, 0.2, 0.4), blend_distance=0.0).write(frame, 0.0)
    np.testing.assert_allclose(frame[BLEND_ROW], [0.5, 0.3, 0.2, 0.2])
    np.testing.assert_allclose(frame[BLEND_ROW + 1], [1, 0, 4, 0.1])


def test_the_exposure_limits_are_q2rtxs_in_stops() -> None:
    from quake2.client.renderer.vulkan.world import (
        LUMINANCE_ROW,
        PreviewCamera,
        ToneCurve,
        _frame_data,
    )

    frame = _frame_data(PreviewCamera((0, 0, 0), (0, 0, 0)), 640, 480, [])
    # tm_min_luminance 0.0002 and tm_max_luminance 1, the clamp the tone
    # curve's meter had before they were cvars
    ToneCurve().write(frame, 0.0)
    np.testing.assert_allclose(frame[LUMINANCE_ROW, :2], [np.log2(0.0002), 0.0], rtol=1e-6)
    # equal limits fix the exposure; a maximum below the minimum is the minimum
    ToneCurve(min_luminance=0.01, max_luminance=0.01).write(frame, 0.0)
    np.testing.assert_allclose(frame[LUMINANCE_ROW, :2], [np.log2(0.01)] * 2, rtol=1e-6)
    ToneCurve(min_luminance=0.25, max_luminance=0.0).write(frame, 0.0)
    np.testing.assert_allclose(frame[LUMINANCE_ROW, :2], [-2.0, -2.0])

    shader = (Path(__file__).parents[2]
              / "quake2/client/renderer/vulkan/shaders/tone_curve.comp").read_text()
    assert "tone_limits.x, tone_limits.y)" in shader


def test_tm_enable_0_shows_q2rtxs_hdr_image_unmapped() -> None:
    from quake2.client.renderer.vulkan.world import (
        LUMINANCE_ROW,
        PreviewCamera,
        ToneCurve,
        _frame_data,
    )

    frame = _frame_data(PreviewCamera((0, 0, 0), (0, 0, 0)), 640, 480, [])
    ToneCurve().write(frame, 0.0)
    assert frame[LUMINANCE_ROW, 2] == 1.0
    ToneCurve(enabled=False).write(frame, 0.0)
    assert frame[LUMINANCE_ROW, 2] == 0.0

    shader = (Path(__file__).parents[2]
              / "quake2/client/renderer/vulkan/shaders/tone_curve.comp").read_text()
    # Q2RTX's HDR image holds the light times STORAGE_SCALE_HDR, which its
    # swapchain shows as sRGB when tone mapping is off
    assert "if (tone_limits.z == 0.0) {" in shader
    assert "store_display(index, color * 128.0);" in shader


def test_the_ir_goggles_turn_the_picture_red_as_q2rtxs() -> None:
    from quake2.client.renderer.vulkan.world import TONE_ROW, PreviewCamera, ToneCurve, _frame_data

    frame = _frame_data(PreviewCamera((0, 0, 0), (0, 0, 0)), 640, 480, [])
    ToneCurve().write(frame, 0.0)
    assert frame[TONE_ROW + 2, 3] == 0.0
    # main.c's fs_colorize: red at 0.8, in tone_curve.comp's tone_adapt.w
    ToneCurve(ir_goggles=True).write(frame, 0.0)
    assert frame[TONE_ROW + 2, 3] == pytest.approx(0.8)
    shader = (Path(__file__).parents[2]
              / "quake2/client/renderer/vulkan/shaders/tone_curve.comp").read_text()
    assert "color = mix(color, red, tone_adapt.w);" in shader


def test_world_mesh_leaves_water_kind_surfaces_to_the_translucent_pass() -> None:
    # Q2RTX draws water, slime, glass and transparent surfaces in its
    # transparent pass instead of the traced mesh (filter_static_opaque).
    bsp = box_room()
    bsp.texinfo["flags"][0] = SurfaceFlags.WARP
    materials = {f"textures/{TEXTURE}": Material(kind=MaterialKind.WATER)}

    mesh = world_mesh(bsp, materials=materials)

    # Face 0's water keeps its kind (the WARP flag); the others demote to
    # REGULAR without it and are traced, as collect_surfaces demotes them.
    np.testing.assert_array_equal(mesh.material_indices, [1, 1, 2, 2, 3, 3, 4, 4, 5, 5])


def test_world_mesh_without_materials_excludes_transparent_flag_surfaces() -> None:
    # Without material definitions every surface keeps Q2RTX's REGULAR
    # default, and the transparent flag alone decides, as before kinds.
    bsp = box_room()
    bsp.texinfo["flags"][2] = SurfaceFlags.TRANS66

    mesh = world_mesh(bsp)

    np.testing.assert_array_equal(mesh.material_indices, [0, 0, 1, 1, 3, 3, 4, 4, 5, 5])


def test_world_mesh_keeps_tracing_a_light_material_on_a_transparent_surface() -> None:
    # Q2RTX's TRANSPARENT kind skips light materials: their transparent
    # surfaces stay traced instead of joining the transparent pass.
    bsp = box_room()
    bsp.texinfo["flags"][2] = SurfaceFlags.TRANS66
    materials = {f"textures/{TEXTURE}": Material(kind=MaterialKind.REGULAR, is_light=True)}

    mesh = world_mesh(bsp, materials=materials)

    np.testing.assert_array_equal(mesh.material_indices, [0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5])


def test_denoiser_settings_fill_the_filter_rows_in_the_shaders_order() -> None:
    import re
    from dataclasses import astuple, fields
    from pathlib import Path

    from quake2.client.renderer.vulkan.world import (
        FILTER_ROW,
        FILTER_ROWS,
        Denoiser,
        PreviewCamera,
        _frame_data,
    )

    frame = _frame_data(PreviewCamera((0, 0, 0), (0, 0, 0)), 64, 64, [])
    settings = Denoiser(antilag_hf=5.0, fixed_albedo=0.5)
    settings.write(frame)
    values = frame[FILTER_ROW:FILTER_ROW + FILTER_ROWS].reshape(-1)
    np.testing.assert_array_equal(values[:len(fields(Denoiser))],
                                  np.asarray(astuple(settings), dtype="<f4"))

    # asvgf.comp unpacks the rows by name: each flt_* from its own component.
    shader = (Path(__file__).parents[2]
              / "quake2/client/renderer/vulkan/shaders/asvgf.comp").read_text()
    unpacked = re.findall(r"flt_(\w+) = filter_settings\[(\d)\]\.([xyzw]);", shader)
    assert [name for name, _, _ in unpacked] == [field.name for field in fields(Denoiser)]
    assert [4 * int(row) + "xyzw".index(axis) for _, row, axis in unpacked] == list(
        range(len(unpacked)))


def test_the_weapon_gradient_and_overlay_scales_are_q2rtxs() -> None:
    from pathlib import Path

    from quake2.client.renderer.vulkan.world import Denoiser

    # global_ubo.h's flt_grad_weapon and flt_scale_overlay
    assert Denoiser().grad_weapon == 0.25
    assert Denoiser().scale_overlay == 1.0
    shaders = Path(__file__).parents[2] / "quake2/client/renderer/vulkan/shaders"
    assert "gradients.y *= filter_settings[7].x;" in (shaders / "world.comp").read_text()
    assert "transparent *= flt_scale_overlay;" in (shaders / "asvgf.comp").read_text()


def test_denoiser_frame_rows_agree_between_the_shaders_and_the_tracer() -> None:

    from quake2.client.renderer.vulkan.world import DENOISE_FRAME_BYTES_PER_PIXEL

    shaders = Path(__file__).parents[2] / "quake2/client/renderer/vulkan/shaders"
    for name in ("asvgf.comp", "world.comp"):
        rows = re.search(r"FRAME_ROWS = (\d+)u?;", (shaders / name).read_text())
        assert rows is not None
        assert int(rows.group(1)) * 16 == DENOISE_FRAME_BYTES_PER_PIXEL


def test_denoiser_passes_run_in_q2rtx_order() -> None:
    from quake2.client.renderer.vulkan.world import DENOISE_PASSES

    # None is world.comp's gradient shading; the rest are asvgf.comp's.
    assert [stage.variant for stage in DENOISE_PASSES] == [
        0, None, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 15, 12, 16, 13, 17, 14, 18, 19, 20, 21,
    ]
    full_resolution = [stage.variant for stage in DENOISE_PASSES if not stage.low_resolution]
    assert full_resolution == [9, 15, 16, 17, 18, 19, 20, 21]
    shader = (Path(__file__).parents[2]
              / "quake2/client/renderer/vulkan/shaders/asvgf.comp").read_text()
    assert re.search(r"const int INTERLEAVE = 19;", shader)
    assert re.search(r"const int TAA = 20;", shader)
    assert re.search(r"const int COMPOSITE = 21;", shader)


def test_flt_enable_0_composites_the_fields_unfiltered_before_the_taa() -> None:
    from quake2.client.renderer.vulkan.world import (
        DENOISE_PASSES,
        FILTERED_PASSES,
        UNFILTERED_PASSES,
    )

    # Q2RTX's main.c: vkpt_compositing in place of vkpt_asvgf_filter (and
    # no gradient samples), then vkpt_interleave and vkpt_taa
    assert [DENOISE_PASSES[index].variant for index in UNFILTERED_PASSES] == [21, 19, 20]
    assert [DENOISE_PASSES[index].variant for index in FILTERED_PASSES][-2:] == [19, 20]
    assert 21 not in [DENOISE_PASSES[index].variant for index in FILTERED_PASSES]


def test_checkerboard_fields_cover_the_screen_once() -> None:
    from quake2.client.renderer.vulkan.world import (
        checker_to_flat,
        flat_to_checker,
    )

    width, height = 6, 4
    for swap in (0, 1):
        flat = {checker_to_flat(x, y, width, swap) for x in range(width) for y in range(height)}
        assert flat == {(x, y) for x in range(width) for y in range(height)}
        for x in range(width):
            for y in range(height):
                assert checker_to_flat(*flat_to_checker(x, y, width, swap), width, swap) == (x, y)
    # A-SVGF keeps the even field on the left, as Q2RTX does.
    assert flat_to_checker(2, 0, width, 0) == (1, 0)
    assert flat_to_checker(2, 0, width, 1) == (4, 0)


def test_checkerboard_mapping_matches_the_shaders() -> None:
    shaders = Path(__file__).parents[2] / "quake2/client/renderer/vulkan/shaders"
    for name in ("asvgf.comp", "world.comp"):
        text = (shaders / name).read_text()
        # Q2RTX's pt_swap_checkerboard, as world.py's checker_to_flat
        assert re.search(r"bool even = right_half == (FIELD_SWAP|field_swap);", text)
    asvgf = (shaders / "asvgf.comp").read_text()
    assert "bool even = (pixel.x & 1) == (pixel.y & 1);" in asvgf
    assert "(even != field_swap ? 0 : size.x / 2)" in asvgf
    assert "bool left = even != (fill.depth.z != 0.0);" in (
        shaders / "depthfill.frag").read_text()


def test_denoiser_history_survives_lighting_changes_but_not_cuts() -> None:
    from quake2.client.renderer.vulkan.world import (
        MATERIAL_ROW,
        STYLE_ROW,
        PreviewCamera,
        _denoise_history_valid,
        _frame_data,
    )
    from quake2.client.scene import DynamicLight

    def frame(x: float = 0, yaw: float = 0, light: bool = False) -> np.ndarray:
        lights = [DynamicLight(intensity=128)] if light else []
        return _frame_data(PreviewCamera((x, 0, 0), (0, yaw, 0)), 640, 400, lights)

    previous = frame()
    # Q2RTX's gradients find changed lights, so the history stays.
    assert _denoise_history_valid(frame(light=True), previous)
    styled = previous.copy()
    styled[STYLE_ROW, 1] = 0.5
    assert _denoise_history_valid(styled, previous)
    assert _denoise_history_valid(frame(8, 5), previous)
    assert not _denoise_history_valid(frame(1000), previous)
    assert not _denoise_history_valid(frame(yaw=180), previous)
    reflections = previous.copy()
    reflections[MATERIAL_ROW, 1] = 1
    assert not _denoise_history_valid(reflections, previous)


def test_world_mesh_gives_the_transparent_surfaces_apart_with_their_codes() -> None:
    from quake2.client.renderer.vulkan.mesh import TRANSPARENCY_FLOWING, Transparency

    bsp = box_room()
    flags = bsp.texinfo["flags"]
    flags[0] = SurfaceFlags.WARP | SurfaceFlags.FLOWING
    flags[1] = SurfaceFlags.TRANS33
    flags[2] = SurfaceFlags.TRANS66
    flags[3] = SurfaceFlags.TRANS33 | SurfaceFlags.TRANS66
    water = {f"textures/{TEXTURE}".lower(): Material(kind=MaterialKind.WATER)}

    # Without materials every surface is REGULAR: the warp is no water, and
    # a transparency flag makes a TRANSPARENT wall (TRANS33 when both).
    opaque = world_mesh(bsp)
    transparent = world_mesh(bsp, transparent=True)
    np.testing.assert_array_equal(opaque.material_indices, [0, 0, 4, 4, 5, 5])
    np.testing.assert_array_equal(transparent.material_indices, [1, 1, 2, 2, 3, 3])
    np.testing.assert_array_equal(
        transparent.transparency,
        np.repeat([Transparency.TRANS33, Transparency.TRANS66, Transparency.TRANS33], 2),
    )
    assert not opaque.transparency.any()

    # Every surface is water by the material, but only a warped one is.
    flags[1:4] = 0
    watery = world_mesh(bsp, materials=water, transparent=True)
    np.testing.assert_array_equal(watery.material_indices, [0, 0])
    assert set(watery.transparency) == {Transparency.WATER + TRANSPARENCY_FLOWING}


def test_the_transparency_codes_and_media_match_the_shader() -> None:

    from quake2.client.renderer.vulkan.mesh import TRANSPARENCY_FLOWING, Transparency
    from quake2.client.renderer.vulkan.world import Medium

    shader = (Path(__file__).parents[2]
              / "quake2/client/renderer/vulkan/shaders/world.comp").read_text()
    constants = {name: int(value) for name, value
                 in re.findall(r"const int (\w+) = (\d+);", shader)}
    for code in Transparency:
        assert constants[f"TRANSPARENCY_{code.name}"] == code
    assert constants["TRANSPARENCY_FLOWING"] == TRANSPARENCY_FLOWING
    for medium in Medium:
        assert constants[f"MEDIUM_{medium.name}"] == medium


def test_the_refraction_rows_follow_the_filter_rows_as_the_shader_declares() -> None:

    from quake2.client.renderer.vulkan import world

    shader = (Path(__file__).parents[2]
              / "quake2/client/renderer/vulkan/shaders/world.comp").read_text()
    block = shader[shader.index("buffer World {"):shader.index("vec4 triangles[];")]
    tail = re.findall(r"^\s*u?vec4 (\w+)(?:\[(\d+)\])?;", block, re.MULTILINE)[-17:]
    assert tail[-7:] == [("fog_volumes", str(world.NOISE_ROW - world.FOG_ROW)),
                         ("blue_noise", ""), ("instance_motion", ""), ("light_counts", ""),
                         ("view_settings", ""), ("lighting_switches", "2"),
                         ("depth_of_field", "")]
    assert world.MOTION_ROW == world.NOISE_ROW + 1
    assert world.VIEW_ROW == world.LIGHT_COUNTS_ROW + 1 == world.MOTION_ROW + 2
    assert world.LIGHTING_ROW == world.VIEW_ROW + 1
    assert world.DOF_ROW == world.LIGHTING_ROW + 2
    assert world.FRAME_ROWS == world.DOF_ROW + 1
    assert tail[:-7] == [("filter_settings", str(world.FILTER_ROWS)), ("refraction", ""),
                    ("water_normal_map", ""), ("transparent_world", ""),
                    ("bounce_settings", ""), ("specular_settings", "2"),
                    ("god_rays_settings", "2"), ("camera_settings", ""),
                    ("cameras", str(4 * world.MAX_CAMERAS)), ("effect_settings", "2")]
    assert world.REFRACT_ROW == world.FILTER_ROW + world.FILTER_ROWS
    assert world.TRANSPARENT_ROW == world.REFRACT_ROW + 1
    assert world.BOUNCE_ROW == world.TRANSPARENT_ROW + 2
    assert world.SPECULAR_ROW == world.BOUNCE_ROW + 1
    assert world.GOD_RAYS_ROW == world.SPECULAR_ROW + 2
    assert world.CAMERA_ROW == world.GOD_RAYS_ROW + 2
    assert world.EFFECTS_ROW == world.CAMERA_ROW + 1 + 4 * world.MAX_CAMERAS
    assert world.FOG_ROW == world.EFFECTS_ROW + 2


def test_bounce_rays_are_read_as_q2rtx_reads_them() -> None:
    from quake2.client.renderer.vulkan.world import BOUNCE_ROW, FRAME_ROWS, Bounces, bounce_rays

    assert [bounce_rays(value) for value in (-1, 0, 0.25, 0.5, 0.75, 1, 1.5, 2, 7)] == [
        0, 0, 0, 0.5, 1, 1, 2, 2, 2,
    ]
    frame = np.zeros((FRAME_ROWS, 4), dtype="<f4")
    Bounces().write(frame)
    np.testing.assert_array_equal(frame[BOUNCE_ROW], [1, 2000, 0, 0])
    Bounces(rays=2.4, sun_range=0.0).write(frame)
    assert frame[BOUNCE_ROW, 0] == 2 and frame[BOUNCE_ROW, 1] > 0


def test_specular_settings_take_q2rtx_defaults_and_clamp() -> None:
    from quake2.client.renderer.vulkan.world import FRAME_ROWS, SPECULAR_ROW, Specular

    frame = np.zeros((FRAME_ROWS, 4), dtype="<f4")
    Specular().write(frame)
    np.testing.assert_allclose(frame[SPECULAR_ROW], [0.18, 0.20, 2.0, 1.0])
    np.testing.assert_allclose(frame[SPECULAR_ROW + 1, :3], [1, 0.9, 1])
    Specular(direct_threshold=-1, fake_threshold=-1, anti_flicker=-1, sun=-1,
             mis=False, ndf_trim=2, toksvig=-1).write(frame)
    np.testing.assert_allclose(frame[SPECULAR_ROW], [0.02, 0.0, 0.0, 0.0])
    np.testing.assert_allclose(frame[SPECULAR_ROW + 1, :3], [0, 1, 0])


def test_lighting_switches_take_q2rtx_defaults_and_read_as_q2rtx_reads_them() -> None:
    from quake2.client.renderer.vulkan.world import (
        LIGHTING_ROW,
        LightingSwitches,
        PreviewCamera,
        _frame_data,
    )

    # Every frame starts with the lights on and the materials as they are,
    # whether or not the caller passes switches.
    frame = _frame_data(PreviewCamera((0, 0, 0), (0, 0, 0)), 64, 64, [])
    np.testing.assert_array_equal(frame[LIGHTING_ROW], [1, 1, 1, 1])
    np.testing.assert_array_equal(frame[LIGHTING_ROW + 1], [1, 1, -1, -1])

    # The polygon lights keep their sign (-1 hands them to the bounce
    # rays); the dynamic lights are on above 0 and the sun when not 0, as
    # Q2RTX tests them.
    LightingSwitches(direct_polygon_lights=-1, direct_dynamic_lights=-1, direct_sun=-1,
                     indirect_polygon_lights=0, indirect_dynamic_lights=0.5,
                     roughness_override=2, metallic_override=0.25,
                     bump_scale=-1).write(frame)
    np.testing.assert_array_equal(frame[LIGHTING_ROW], [-1, 0, 1, 0])
    np.testing.assert_array_equal(frame[LIGHTING_ROW + 1], [0, 1, 1, 0.25])


def test_god_rays_write_the_world_box_and_their_settings() -> None:
    from quake2.client.renderer.vulkan.world import FRAME_ROWS, GOD_RAYS_ROW, GodRays

    frame = np.zeros((FRAME_ROWS, 4), dtype="<f4")
    bounds = np.array([[-100.0, -50.0, 0.0], [100.0, 50.0, 0.5]])
    GodRays().write(frame, bounds)
    np.testing.assert_allclose(frame[GOD_RAYS_ROW], [0, 0, 0.25, 2.0])
    # a flat world keeps a half size of at least a unit
    np.testing.assert_allclose(frame[GOD_RAYS_ROW + 1], [100, 50, 1, 0.75])
    GodRays(enabled=False).write(frame, bounds)
    assert frame[GOD_RAYS_ROW, 3] == 0
    GodRays(intensity=-1, eccentricity=5).write(frame, bounds)
    assert frame[GOD_RAYS_ROW, 3] == 0 and frame[GOD_RAYS_ROW + 1, 3] == np.float32(0.99)


def test_refraction_settings_are_clamped_into_their_row() -> None:
    from quake2.client.renderer.vulkan.world import FRAME_ROWS, REFRACT_ROW, Medium, Refraction

    frame = np.zeros((FRAME_ROWS, 4), dtype="<f4")
    Refraction(bounces=5, water_density=0.25).write(frame, 12.5, Medium.SLIME)
    np.testing.assert_array_equal(frame[REFRACT_ROW], [5, 12.5, Medium.SLIME, 0.25])
    # Q2RTX's main.c keeps them to 10
    Refraction(bounces=12).write(frame, 0.0, Medium.NONE)
    assert frame[REFRACT_ROW, 0] == 10
    Refraction(bounces=-1).write(frame, 0.0, Medium.NONE)
    np.testing.assert_array_equal(frame[REFRACT_ROW], [0, 0, 0, 0.5])


@pytest.mark.parametrize(("thick_glass", "filtered", "enabled"), [
    (0, False, False), (1, True, False), (1, False, True), (2, True, True),
])
def test_thick_glass_is_q2rtxs_pt_thick_glass(thick_glass: int, filtered: bool,
                                              enabled: bool) -> None:
    # 1 only without the denoiser (the photo mode's, or flt_enable 0); the
    # flag is world.comp's water_normal_map.w
    from quake2.client.renderer.vulkan.world import (
        FRAME_ROWS,
        TRANSPARENT_ROW,
        Medium,
        Refraction,
        thick_glass_enabled,
    )

    assert thick_glass_enabled(thick_glass, filtered) == enabled
    frame = np.zeros((FRAME_ROWS, 4), dtype="<f4")
    Refraction(thick_glass=enabled).write(frame, 0.0, Medium.NONE)
    assert frame[TRANSPARENT_ROW, 3:].view("<u4")[0] == int(enabled)


def test_caustics_flag_is_the_second_transparent_rows_w() -> None:
    from quake2.client.renderer.vulkan.world import FRAME_ROWS, TRANSPARENT_ROW, Medium, Refraction

    frame = np.zeros((FRAME_ROWS, 4), dtype="<f4")
    Refraction().write(frame, 0.0, Medium.NONE)
    assert frame[TRANSPARENT_ROW + 1, 3:].view("<u4")[0] == 1
    Refraction(caustics=False).write(frame, 0.0, Medium.NONE)
    assert frame[TRANSPARENT_ROW + 1, 3:].view("<u4")[0] == 0


def test_the_camera_medium_is_its_leafs_contents() -> None:
    from quake2.client.renderer.vulkan.world import Medium, camera_medium
    from quake2.shared.contents import CONTENTS_LAVA, CONTENTS_SLIME, CONTENTS_WATER

    bsp = box_room()
    centre = bsp.vertices["point"].mean(axis=0)
    interior = len(bsp.leafs) - 1
    assert camera_medium(bsp, centre) is Medium.NONE
    # Q2RTX tests water, then slime, then lava.
    for contents, medium in ((CONTENTS_WATER | CONTENTS_SLIME, Medium.WATER),
                             (CONTENTS_SLIME | CONTENTS_LAVA, Medium.SLIME),
                             (CONTENTS_LAVA, Medium.LAVA)):
        bsp.leafs["contents"][interior] = contents
        assert camera_medium(bsp, centre) is medium


def test_transparent_surfaces_keep_their_code_where_others_keep_radiance() -> None:
    from quake2.client.renderer.vulkan.alias import NORMAL_ROW
    from quake2.client.renderer.vulkan.mesh import Transparency
    from quake2.client.renderer.vulkan.world import _world_data

    bsp = box_room()
    bsp.texinfo["flags"][:] = SurfaceFlags.LIGHT
    bsp.texinfo["value"][:] = 500
    bsp.texinfo["flags"][1] |= SurfaceFlags.TRANS66
    opaque = world_mesh(bsp)
    transparent = world_mesh(bsp, transparent=True)

    def missing(name: str) -> bytes:
        raise FileNotFoundError(name)

    surfaces, _ = _world_data(missing, bsp, [opaque, transparent], bright_pack(TEXTURE))

    assert np.all(surfaces[: len(opaque.indices), 0, 3] == 0.5)
    np.testing.assert_array_equal(surfaces[len(opaque.indices):, 0, 3], -Transparency.TRANS66)
    # the transparent ones' radiance, for the glow a path passing them sees
    np.testing.assert_array_equal(surfaces[len(opaque.indices):, NORMAL_ROW, 3], 0.5)
    # the opaque ones' traits: BSP lights, so light materials
    from quake2.client.renderer.vulkan.world import SurfaceTraits

    assert np.all(surfaces[: len(opaque.indices), NORMAL_ROW, 3] == SurfaceTraits.LIGHT)


def test_opaque_surfaces_keep_their_traits_where_transparent_ones_keep_radiance() -> None:
    from quake2.client.renderer.vulkan.alias import NORMAL_ROW
    from quake2.client.renderer.vulkan.world import SurfaceTraits, _world_data

    bsp = box_room()
    bsp.texinfo["flags"][:] = SurfaceFlags.WARP | SurfaceFlags.FLOWING
    opaque = world_mesh(bsp)

    def missing(name: str) -> bytes:
        raise FileNotFoundError(name)

    surfaces, _ = _world_data(missing, bsp, [opaque], bright_pack(TEXTURE))
    assert np.all(surfaces[:, NORMAL_ROW, 3] == SurfaceTraits.WARP | SurfaceTraits.FLOWING)


def test_surface_traits_follow_the_flags_and_the_resolved_kind() -> None:
    from quake2.client.renderer.vulkan.materials import MaterialKind
    from quake2.client.renderer.vulkan.world import SurfaceTraits, surface_traits

    assert surface_traits(0, MaterialKind.REGULAR) == 0
    assert surface_traits(SurfaceFlags.WARP | SurfaceFlags.LIGHT, MaterialKind.LAVA) == (
        SurfaceTraits.WARP | SurfaceTraits.LAVA)
    assert surface_traits(SurfaceFlags.FLOWING, MaterialKind.REGULAR) == SurfaceTraits.FLOWING
    assert surface_traits(0, MaterialKind.REGULAR, light=True) == SurfaceTraits.LIGHT
    shader = (Path(__file__).parents[2]
              / "quake2/client/renderer/vulkan/shaders/world.comp").read_text()
    constants = dict(re.findall(r"const int TRAIT_(\w+) = (\d+);", shader))
    assert {name: int(value) for name, value in constants.items()} == {
        trait.name: trait.value for trait in SurfaceTraits}


def test_texture_chains_follow_next_texinfo_back_to_their_start() -> None:
    from quake2.client.renderer.vulkan.world import texture_chain, texture_chains

    bsp = box_room()
    bsp.texinfo["next_texinfo"][:] = [1, 2, 0, -1, 5, 4]
    assert texture_chain(bsp, 0) == [0, 1, 2]
    assert texture_chain(bsp, 1) == [1, 2, 0]
    assert texture_chain(bsp, 3) == [3]
    # a chain that never comes back ends where it would repeat
    bsp.texinfo["next_texinfo"][:] = [1, 2, 1, -1, 99, 4]
    assert texture_chain(bsp, 0) == [0, 1, 2]
    assert texture_chain(bsp, 4) == [4]
    assert texture_chains(bsp, np.array([0, 3])) == [0, 1, 2, 3]


def test_animated_textures_step_with_time_and_entity_frames() -> None:
    from contextlib import contextmanager

    from quake2.client.renderer.vulkan.world import (
        FRAME_BYTES,
        BrushInstance,
        WorldTracer,
        _world_surfaces,
        animation_frames,
        texture_animations,
    )

    bsp = box_room()
    bsp.texinfo["flags"][:] = SurfaceFlags.LIGHT
    bsp.texinfo["value"][:] = [100, 200, 300, 400, 500, 600]
    bsp.texinfo["next_texinfo"][:] = [1, 2, 0, -1, -1, -1]
    mesh = world_mesh(bsp)

    def missing(name: str) -> bytes:
        raise FileNotFoundError(name)

    surfaces = _world_surfaces(missing, bsp, [mesh], bright_pack(TEXTURE))
    animations = texture_animations(bsp, surfaces, [("*0", 0, len(mesh.indices))])
    assert sorted(int(animation.chain[0]) for animation in animations) == [0, 1, 2]
    first = next(animation for animation in animations if animation.chain[0] == 0)
    np.testing.assert_array_equal(mesh.material_indices[first.triangles], 0)
    # step 1 of texinfo 0's chain shows texinfo 1, whose light is 200
    np.testing.assert_allclose(first.rows(1, surfaces.materials)[:, 0, 3], 0.2)
    np.testing.assert_allclose(first.rows(0, surfaces.materials),
                               surfaces.triangles[first.triangles])

    assert animation_frames(1.6, [BrushInstance("*1", [], 5)]) == {"*0": 3, "*1": 5}

    # The tracer writes only the records whose frame changed, in place.
    stride = surfaces.triangles.shape[1]
    buffer = bytearray(FRAME_BYTES + surfaces.triangles.nbytes)

    class FakeBuffer:
        @contextmanager
        def mapped(self):  # type: ignore[no-untyped-def]
            yield buffer

    tracer = WorldTracer.__new__(WorldTracer)
    tracer.texture_animations = animations
    tracer.animated_lights = []
    tracer.surface_materials = surfaces.materials
    tracer.surface_stride = stride
    tracer.world = FakeBuffer()  # type: ignore[assignment]
    tracer._animate_textures(0.2, ())
    assert not any(buffer)
    tracer._animate_textures(0.5, ())
    records = np.frombuffer(buffer, "<f4", offset=FRAME_BYTES).reshape(-1, stride, 4)
    np.testing.assert_allclose(records[first.triangles, 0, 3], 0.2)
    still = np.flatnonzero(mesh.material_indices == 3)
    assert not records[still].any()


def test_animated_lights_cover_every_frame_and_take_its_colour() -> None:
    from contextlib import contextmanager
    from types import SimpleNamespace

    from quake2.client.renderer.vulkan.light_lists import LIGHT_POLY_VEC4S, srgb_to_linear
    from quake2.client.renderer.vulkan.world import WorldTracer, animated_lights

    # Two 2x2 emissive frames in the atlas: the first glows red in its left
    # column, the second green in its right column.
    texels = np.zeros((8, 4), dtype=np.uint8)
    texels[[0, 2]] = (255, 0, 0, 255)
    texels[[5, 7]] = (0, 255, 0, 255)
    texels = texels.view("<u4").reshape(-1)

    def records(offset: int, radiance: float) -> np.ndarray:
        rows = np.zeros((2, 8, 4), dtype="<f4")
        rows[:, 0, 3] = radiance
        rows[:, 4, :3] = np.array([offset, 2, 2], dtype="<u4").view("<f4")
        return rows

    frames = [records(0, 0.5), records(4, 0.25)]
    animation = SimpleNamespace(triangles=np.array([3, 4]), chain=np.array([7, 8]), step=0,
                                rows=lambda step, materials: frames[step])
    light_materials = np.array([False, False, False, True, True])
    lights = animated_lights(animation, light_materials, None, texels, {})  # type: ignore[arg-type]
    assert lights is not None
    np.testing.assert_array_equal(lights.triangles, [3, 4])
    # one polygon covers both frames' glow, in the first frame's colour
    region = lights.regions[0]
    assert region is not None
    np.testing.assert_allclose(region.minimum, [0, 0])
    np.testing.assert_allclose(region.maximum, [1, 1])
    red = srgb_to_linear(np.float64(1.0)) - 0.001
    np.testing.assert_allclose(region.color, [red, 0, 0], rtol=1e-5)
    np.testing.assert_allclose(lights.colors[0, 0], [red * 0.5, 0, 0], rtol=1e-5)
    np.testing.assert_allclose(lights.colors[1, 1], [0, red * 0.25, 0], rtol=1e-5)

    # The polygons cut from those triangles find them by their emitter row,
    # and take each frame's colour as the animation steps.
    stride = 8
    polygons = np.zeros((4, LIGHT_POLY_VEC4S, 4), dtype="<f4")
    polygons[:, 3, 0] = [3 * stride, -1, 4 * stride, 1 * stride]
    lights.link(polygons, stride)
    np.testing.assert_array_equal(lights.polygons, [0, 2])
    np.testing.assert_array_equal(lights.sources, [0, 1])

    buffer = bytearray(polygons.nbytes)

    class FakeBuffer:
        @contextmanager
        def mapped(self):  # type: ignore[no-untyped-def]
            yield buffer

    tracer = WorldTracer.__new__(WorldTracer)
    tracer.animated_lights = [lights]
    tracer.static_polygons = polygons
    tracer.light_polygons = FakeBuffer()  # type: ignore[assignment]
    animation.step = 1
    tracer._recolor_animated_lights({id(animation)})
    written = np.frombuffer(buffer, "<f4").reshape(polygons.shape)
    np.testing.assert_allclose(written[2, :3, 3], [0, red * 0.25, 0], rtol=1e-5)
    np.testing.assert_allclose(written[2, 3, 1], 0.7152 * red * 0.25, rtol=1e-5)
    assert not written[[1, 3]].any()


def test_brush_model_lights_keep_their_surface_and_emissive_colour() -> None:
    from quake2.client.renderer.vulkan.model_lights import instance_model_lights
    from quake2.client.renderer.vulkan.world import _world_surfaces, brush_light_polys

    bsp = box_room()
    bsp.texinfo["flags"][:] = 0
    bsp.texinfo["flags"][2] = SurfaceFlags.LIGHT
    bsp.texinfo["value"][2] = 500
    mesh = world_mesh(bsp)

    def missing(name: str) -> bytes:
        raise FileNotFoundError(name)

    surfaces = _world_surfaces(missing, bsp, [mesh], bright_pack(TEXTURE))
    lights = brush_light_polys(mesh, surfaces.triangles, surfaces.texels, 10, 8)
    lit = np.flatnonzero(mesh.material_indices == 2)
    assert len(lit) and lights
    # each piece is of a lit triangle, clipped to its emissive region
    assert {light.emitter for light in lights} == {(10 + int(i)) * 8 for i in lit}
    # the synthesized map of a white texture glows white, times the radiance
    color = lights[0].color
    assert color[0] > 0
    np.testing.assert_allclose(color, [color[0]] * 3, rtol=1e-5)
    # without the texture there is no emissive map, and no light
    bare = _world_surfaces(missing, bsp, [mesh])
    assert not brush_light_polys(mesh, bare.triangles, bare.texels, 10, 8)

    # Instanced, a light moves with its entity and keeps its surface.
    transform = np.array([[1, 0, 0, 0.25], [0, 1, 0, 0.5], [0, 0, 1, 0.5]], dtype="<f4")
    moved = instance_model_lights(lights, transform, bsp)
    assert moved and moved[0].emitter == lights[0].emitter
    np.testing.assert_allclose(moved[0].positions, lights[0].positions + [0.25, 0.5, 0.5])


def test_brush_instances_take_the_cluster_of_their_centre(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from q2data.bsp import point_cluster
    from quake2.client.renderer.vulkan import world
    from quake2.client.renderer.vulkan.world import BrushInstance, WorldTracer

    monkeypatch.setattr(world, "instance_data", lambda device, instance: b"")

    bsp = box_room()
    centre = bsp.vertices["point"].mean(axis=0)
    tracer = WorldTracer.__new__(WorldTracer)
    tracer.bsp = bsp
    tracer.device = None
    tracer.brush_models = {"*1": [(0, 0, 1)], "*2": [(0, 0, 1)]}
    tracer.static_instances = b""
    tracer.static_clusters = []
    tracer.previous_brushes = None
    # An inline model inside the room, with its entity's origin far outside
    # it: Q2RTX looks its cluster up at the model's centre, not the origin.
    tracer.brush_bounds = {"*1": np.stack((centre - 8, centre + 8))}
    identity = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]]
    tracer._brush_data([BrushInstance("*1", identity)])
    assert tracer.brush_clusters == [point_cluster(bsp, centre)]
    assert tracer.brush_clusters[0] >= 0
    tracer.previous_brushes = None
    tracer._brush_data([BrushInstance("*2", identity)])
    assert tracer.brush_clusters == [-1]  # no bounds: no lights


def test_a_translucent_brush_entity_is_transparent_with_its_alpha(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from quake2.client.renderer.vulkan import world
    from quake2.client.renderer.vulkan.alias import INSTANCE_TRANSLUCENT, translucent_flags
    from quake2.client.renderer.vulkan.world import (
        OPAQUE_MASK,
        TRANSPARENT_MASK,
        BrushInstance,
        WorldTracer,
    )

    placed = []
    monkeypatch.setattr(world, "instance_data", lambda device, instance: placed.append(instance)
                        or b"")
    tracer = WorldTracer.__new__(WorldTracer)
    tracer.bsp = box_room()
    tracer.device = None
    # an opaque part and a glass part, as world_parts makes them
    tracer.brush_models = {"*1": [(0, 0, OPAQUE_MASK), (0, 4, TRANSPARENT_MASK)]}
    tracer.static_instances = b""
    tracer.static_clusters = []
    tracer.previous_brushes = None
    tracer.brush_bounds = {}
    identity = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]]
    tracer._brush_data([BrushInstance("*1", identity)])
    assert [(i.visibility_mask, i.flags) for i in placed] == [
        (OPAQUE_MASK, 0), (TRANSPARENT_MASK, 0)]
    # Q2RTX's process_bsp_entity: the whole model goes transparent, with
    # its alpha, which a new alpha alone rebuilds
    placed.clear()
    tracer._brush_data([BrushInstance("*1", identity, alpha=0.7)])
    assert [(i.visibility_mask, i.flags) for i in placed] == [
        (TRANSPARENT_MASK, translucent_flags(0.7))] * 2
    assert translucent_flags(0.7) == INSTANCE_TRANSLUCENT | 178 << 8
    assert translucent_flags(2.0) >> 8 == 255 and translucent_flags(-1.0) >> 8 == 0


def test_the_instance_flags_match_the_shaders() -> None:
    from quake2.client.renderer.vulkan.alias import INSTANCE_TRANSLUCENT, INSTANCE_WEAPON

    shader = (Path(__file__).parents[2]
              / "quake2/client/renderer/vulkan/shaders/world.comp").read_text()
    assert f"const uint INSTANCE_WEAPON = {INSTANCE_WEAPON}u;" in shader
    assert f"const uint INSTANCE_TRANSLUCENT = {INSTANCE_TRANSLUCENT}u;" in shader


def test_taa_jitter_is_q2rtxs_halton_sequence() -> None:
    from quake2.client.renderer.vulkan.world import TAA_JITTER, Denoiser

    assert len(TAA_JITTER) == 128
    assert TAA_JITTER[0] == (0.0, 1 / 3 - 0.5)
    assert TAA_JITTER[1] == (-0.25, 2 / 3 - 0.5)
    assert all(-0.5 <= x < 0.5 and -0.5 <= y < 0.5 for x, y in TAA_JITTER)
    # the TAA's settings fill the denoiser's rows, after Q2RTX's other flt_*
    frame = np.zeros((300, 4), dtype=np.float32)
    from quake2.client.renderer.vulkan.world import FILTER_ROW

    Denoiser().write(frame)
    np.testing.assert_allclose(frame[FILTER_ROW + 6], [0.0, 2.0, 0.25, 1.0])


def test_a_translucent_bsp_light_stays_opaque_as_q2rtxs() -> None:
    from quake2.client.renderer.vulkan.materials import with_surface_lights

    bsp = box_room()
    bsp.texinfo["flags"][1] = SurfaceFlags.TRANS33 | SurfaceFlags.LIGHT
    bsp.texinfo["value"][1] = 300
    bsp.texinfo["flags"][2] = SurfaceFlags.TRANS66
    # Q2RTX makes the texture a light before meshing, so its translucent
    # surfaces are ordinary walls; the light's own and the TRANS66 one.
    lit = with_surface_lights(bsp, {})
    assert lit[f"textures/{TEXTURE}".lower()].is_light
    assert not len(world_mesh(bsp, materials=lit, transparent=True).indices)
    # A texture the pack defines keeps its own material, and stays translucent.
    defined = {f"textures/{TEXTURE}".lower(): Material(defined=True)}
    kept = with_surface_lights(bsp, defined)
    assert kept == defined
    np.testing.assert_array_equal(
        world_mesh(bsp, materials=kept, transparent=True).material_indices, [1, 1, 2, 2])


def test_a_pausing_menu_blurs_the_view_in_150_ms() -> None:
    from quake2.client.renderer.vulkan.world import Bloom, MenuBloom

    menu = MenuBloom()
    assert menu.sample(False, 5.0) is None
    assert menu.sample(True, 10.0) == Bloom(1.0, 0.0)
    halfway = menu.sample(True, 10.075)
    assert halfway is not None
    assert halfway.intensity == 1.0
    assert halfway.sigma == pytest.approx(0.5**0.25 * 0.03)
    assert menu.sample(True, 11.0) == Bloom(1.0, 0.03)
    # closing the menu starts it over
    assert menu.sample(False, 12.0) is None
    assert menu.sample(True, 13.0) == Bloom(1.0, 0.0)


def test_pt_nearest_chooses_the_texture_filter_as_q2rtx_reads_it() -> None:
    from quake2.client.renderer.vulkan.world import TextureFilter

    assert TextureFilter.from_cvar(0) == TextureFilter.ANISOTROPIC
    assert TextureFilter.from_cvar(-1) == TextureFilter.ANISOTROPIC
    assert TextureFilter.from_cvar(1.5) == TextureFilter.MIXED
    assert TextureFilter.from_cvar(2) == TextureFilter.NEAREST
    assert TextureFilter.from_cvar(7) == TextureFilter.NEAREST


def test_the_texture_filters_match_the_shaders_constants() -> None:
    from quake2.client.renderer.vulkan.world import TextureFilter

    shader = (Path(__file__).parents[2]
              / "quake2/client/renderer/vulkan/shaders/world.comp").read_text()
    constants = dict(re.findall(r"const float TEXTURE_(\w+) = ([\d.]+);", shader))
    assert {name: float(value) for name, value in constants.items()} == {
        "MIXED": TextureFilter.MIXED, "NEAREST": TextureFilter.NEAREST}


def test_pt_projection_chooses_q2rtxs_projections() -> None:
    from quake2.client.renderer.vulkan.world import Projection

    assert Projection.from_cvar(0) is Projection.RECTILINEAR
    assert Projection.from_cvar(3.9) is Projection.CYLINDRICAL
    assert Projection.from_cvar(5) is Projection.MERCATOR
    # Q2RTX's switch draws any other value rectilinear
    assert Projection.from_cvar(6) is Projection.RECTILINEAR
    assert Projection.from_cvar(-1) is Projection.RECTILINEAR


def test_the_projection_is_the_same_in_both_shaders_and_python() -> None:
    from quake2.client.renderer.vulkan.world import LIGHTING_ROW, VIEW_ROW, Projection

    shaders = Path(__file__).parents[2] / "quake2/client/renderer/vulkan/shaders"
    blocks = set()
    for name in ("world.comp", "asvgf.comp"):
        shader = (shaders / name).read_text()
        start = shader.index("// --- projection: the same in world.comp and asvgf.comp ---")
        blocks.add(shader[start:shader.index("// --- end of projection ---", start)])
    assert len(blocks) == 1
    constants = dict(re.findall(r"const int PROJECTION_(\w+) = (\d+);", blocks.pop()))
    assert {name: int(value) for name, value in constants.items()} == {
        projection.name: projection.value for projection in Projection}
    assert VIEW_ROW == LIGHTING_ROW - 1


@pytest.mark.parametrize(("flag", "lit"), [("", False), ("is_light 1\n", True)])
def test_only_light_materials_make_light_polygons(flag: str, lit: bool) -> None:
    # Q2RTX's collect_light_polys takes a surface whose material is a light
    # (MATERIAL_FLAG_LIGHT); one that only has an emissive map glows where
    # it is seen but lights nothing
    import io

    from PIL import Image

    from q2data.archives import ZipArchive, write_zip
    from quake2.client.renderer.vulkan.materials import RtxMaterials
    from quake2.client.renderer.vulkan.world import _world_surfaces

    def tga(color: tuple[int, int, int, int]) -> bytes:
        stream = io.BytesIO()
        Image.new("RGBA", (4, 4), color).save(stream, format="TGA")
        return stream.getvalue()

    pack = RtxMaterials(ZipArchive(write_zip({
        f"textures/{TEXTURE}.tga": tga((128, 128, 128, 255)),
        "glow.tga": tga((255, 255, 255, 255)),
        "materials/baseq2.mat": (
            f"textures/{TEXTURE}:\ntexture_emissive glow.tga\n{flag}").encode(),
    })).read, "base1")
    bsp = box_room()
    bsp.texinfo["flags"][:] = 0
    mesh = world_mesh(bsp)

    def missing(name: str) -> bytes:
        raise FileNotFoundError(name)

    surfaces = _world_surfaces(missing, bsp, [mesh], pack)
    assert (surfaces.materials.radiance > 0).all()
    assert surfaces.materials.light_texinfos(bsp).tolist() == [lit] * len(bsp.texinfo)
    # and the shader's bounce rays leave out only a light's glow, which the
    # light polygons already give (the LIGHT trait)
    from quake2.client.renderer.vulkan.world import NORMAL_ROW, SurfaceTraits

    traits = surfaces.triangles[:, NORMAL_ROW, 3].astype(int)
    assert (((traits & SurfaceTraits.LIGHT) != 0) == lit).all()


def test_an_animation_with_a_light_frame_makes_light_polygons() -> None:
    from quake2.client.renderer.vulkan.world import SurfaceMaterials

    bsp = box_room()
    bsp.texinfo["next_texinfo"][:] = -1
    bsp.texinfo["next_texinfo"][0] = 1
    bsp.texinfo["next_texinfo"][1] = 0
    count = len(bsp.texinfo)
    is_light = np.zeros(count, dtype=bool)
    is_light[1] = True
    materials = SurfaceMaterials(np.zeros((count, 4, 4)), np.zeros((count, 2, 4)),
                                 np.ones(count), np.ones(count, dtype=bool), np.zeros(count),
                                 is_light)
    expected = [True, True] + [False] * (count - 2)
    assert materials.light_texinfos(bsp).tolist() == expected



def test_an_animated_light_dark_in_its_first_frame_is_still_a_light() -> None:
    # Q2RTX's collect_light_polys takes a surface that glows in any frame
    from types import SimpleNamespace

    from quake2.client.renderer.vulkan.world import animated_lights

    texels = np.zeros((4, 4), dtype=np.uint8)
    texels[:] = (0, 0, 255, 255)
    texels = texels.view("<u4").reshape(-1)

    def records(offset: int, width: int, radiance: float) -> np.ndarray:
        rows = np.zeros((1, 8, 4), dtype="<f4")
        rows[:, 0, 3] = radiance
        rows[:, 4, :3] = np.array([offset, width, width and 2], dtype="<u4").view("<f4")
        return rows

    frames = [records(0, 0, 0.0), records(0, 2, 0.5)]
    animation = SimpleNamespace(triangles=np.array([0]), chain=np.array([1, 2]), step=0,
                                rows=lambda step, materials: frames[step])
    lights = animated_lights(animation, np.array([True]), None, texels, {})  # type: ignore[arg-type]
    assert lights is not None
    assert not lights.colors[0].any() and lights.colors[1, 0, 2] > 0
    # not a light material: no light, whatever glows
    assert animated_lights(animation, np.array([False]), None, texels, {}) is None  # type: ignore[arg-type]


def test_brush_model_animated_lights_take_their_frames_colour() -> None:
    # Q2RTX's animate_light_polys steps its models' lights too
    from types import SimpleNamespace

    from quake2.client.renderer.vulkan.model_lights import LightPoly
    from quake2.client.renderer.vulkan.world import AnimatedLights, WorldTracer

    stride = 8
    animation = SimpleNamespace(step=1)
    colors = np.array([[[1.0, 0.0, 0.0]], [[0.0, 2.0, 0.0]]], dtype="<f4")
    lights = AnimatedLights(animation, np.array([12]), [None], colors)  # type: ignore[arg-type]
    still = LightPoly(np.zeros((3, 3), "<f4"), np.zeros(3, "<f4"), (5.0, 5.0, 5.0),
                      emitter=11 * stride)
    stepping = LightPoly(np.zeros((3, 3), "<f4"), np.zeros(3, "<f4"), (1.0, 0.0, 0.0),
                         emitter=12 * stride)
    tracer = WorldTracer.__new__(WorldTracer)
    tracer.surface_stride = stride
    tracer.brush_lights = {"*1": [still, stepping]}
    tracer.brush_animated_lights = {"*1": [lights]}
    polys = tracer._brush_light_polys("*1")
    assert polys is not None
    assert [poly.color for poly in polys] == [(5.0, 5.0, 5.0), (0.0, 2.0, 0.0)]
    assert stepping.color == (1.0, 0.0, 0.0)  # the loaded polygons stay as they were


def test_without_collinear_drops_the_corners_on_a_straight_edge() -> None:
    # Q2RTX's remove_collinear_edges: a corner in the middle of an edge, and a
    # repeated corner, go; the first corner always stays.
    from quake2.client.renderer.vulkan.mesh import surface_plane_z, without_collinear

    points = np.array(
        [[0, 0, 0], [1, 0, 0], [2, 0, 0], [2, 2, 0], [2, 2, 0], [0, 2, 0]], dtype="<f4"
    )

    assert without_collinear([0, 1, 2, 3, 4, 5], points) == [0, 2, 3, 5]
    assert without_collinear([0, 2, 3, 5], points) == [0, 2, 3, 5]
    # counter-clockwise from above: the normal points up
    assert surface_plane_z([0, 2, 3, 5], points) == pytest.approx(1.0)
    assert surface_plane_z([0, 1, 2], points) is None
