"""Q2RTX's traced particles, sprites and beams (effects.py), without a GPU."""

import re
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from quake2.client.renderer.files.models import Sprite, SpriteFrame
from quake2.client.renderer.shared import ModelType
from quake2.client.renderer.vulkan import effects
from quake2.client.scene import ParticleGlow, RefDef
from quake2.shared.effects import RF_BEAM, RF_TRANSLUCENT

PALETTE = np.array([(i, i, i, 255) for i in range(256)], dtype=np.uint8)


def test_srgb_is_decoded_as_q2rtx_decodes_it() -> None:
    assert effects.decode_srgb(np.array([0, 10, 128, 255])) == pytest.approx(
        [0.0, 10 / 255 / 12.92, ((128 / 255 + 0.055) / 1.055) ** 2.4, 1.0], rel=1e-5)


def test_particle_colours_are_linear_palette_entries_scaled_by_brightness() -> None:
    colors = effects.particle_colors(np.array([255, 0x1FF, 0]), np.array([0.5, 1.0, 0.25]),
                                     np.array([1.0, 10.0, 1.0]), PALETTE)
    assert colors.dtype == np.float32
    assert np.allclose(colors[:, :3], [[1.0] * 3, [10.0] * 3, [0.0] * 3])
    assert colors[:, 3].tolist() == pytest.approx([0.5, 1.0, 0.25])


def test_particle_quads_face_the_view_and_shrink_as_they_fade() -> None:
    origins = np.array([(100.0, 0.0, 0.0), (100.0, 0.0, 0.0)])
    quads = effects.particle_quads(origins, np.array([1.0, 0.5]), np.zeros(3),
                                   np.array([0.0, 0.0, 1.0]), 0.5).reshape(2, 4, 3)

    # the view looks along +x: the quads lie in the plane x = 100
    assert np.allclose(quads[..., 0], 100.0)
    # (-x +y), (+x +y), (+x -y), (-x -y), x being (toward the view) x up = +y
    first = quads[0] - origins[0]
    assert np.allclose(first, [[0, -0.5, 0.5], [0, 0.5, 0.5], [0, 0.5, -0.5], [0, -0.5, -0.5]])
    assert np.abs(quads[1] - origins[1]).max() == pytest.approx(0.5 * 0.5 ** 0.05)


def test_quads_are_two_triangles_each() -> None:
    assert effects.quad_indices(2).tolist() == [[0, 1, 2], [2, 3, 0], [4, 5, 6], [6, 7, 4]]


def test_refdef_particles_follow_the_view() -> None:
    refdef = RefDef(vieworg=np.zeros(3, dtype=np.float32),
                    viewangles=np.zeros(3, dtype=np.float32),
                    particles=[SimpleNamespace(origin=np.array((50.0, 0.0, 0.0)), color=255,
                                               alpha=1.0, glow=ParticleGlow.NORMAL)] * 3,
                    num_particles=2)

    settings = effects.EffectSettings()
    particles = effects.refdef_particles(refdef, PALETTE, settings)
    assert len(particles) == 2
    assert particles.vertices.shape == (8, 3)
    assert np.allclose(particles.vertices[:, 0], 50.0)
    assert np.allclose(particles.records, 1.0)
    assert not len(effects.refdef_particles(RefDef(), PALETTE, settings))


def test_light_markers_have_their_own_colour_and_radius() -> None:
    # Q2RTX's cl_show_lights particles: color -1 reads their own bytes at
    # their brightness, and their radius replaces pt_particle_size
    from quake2.client.scene import OWN_COLOR, Particle

    refdef = RefDef(vieworg=np.zeros(3, dtype=np.float32),
                    viewangles=np.zeros(3, dtype=np.float32),
                    particles=[Particle(origin=np.array((50.0, 0.0, 0.0)), color=255, alpha=0.5),
                               Particle(origin=np.array((50.0, 0.0, 0.0)), color=OWN_COLOR,
                                        alpha=1.0, rgb=(255, 0, 0), brightness=3.0,
                                        radius=10.0)],
                    num_particles=2)
    particles = effects.refdef_particles(refdef, PALETTE, effects.EffectSettings())
    assert particles.records[1].tolist() == pytest.approx([3.0, 0.0, 0.0, 1.0])
    assert particles.records[0, :3].tolist() == pytest.approx([1.0, 1.0, 1.0])
    quads = particles.vertices.reshape(2, 4, 3) - 50.0 * np.array([1.0, 0.0, 0.0])
    assert np.abs(quads[1]).max() == pytest.approx(10.0)
    assert np.abs(quads[0]).max() == pytest.approx(0.5 * 0.5 ** 0.05)


def test_glows_are_q2rtxs_brightnesses() -> None:
    settings = effects.EffectSettings(emissive=7.0)
    glows = [ParticleGlow.DIM, ParticleGlow.NORMAL, ParticleGlow.EMISSIVE]
    assert settings.glow_brightness(np.array(glows)).tolist() == [0.5, 1.0, 7.0]


def _sprite_entity(frame: int, flags: int = 0, alpha: float = 1.0,
                   name: str = "sprites/s.sp2") -> SimpleNamespace:
    frames = [SpriteFrame(width=8, height=16, origin_x=4, origin_y=8, name=f"s_{i}.pcx")
              for i in range(2)]
    model = SimpleNamespace(type=ModelType.SPRITE, extra_data=Sprite(2, frames), name=name)
    return SimpleNamespace(model=model, origin=np.array((100.0, 0.0, 0.0)), frame=frame,
                           flags=flags, alpha=alpha)


def test_sprite_corners_place_the_frame_by_its_origin() -> None:
    frame = SpriteFrame(width=8, height=16, origin_x=4, origin_y=8, name="s.pcx")
    corners = effects.sprite_corners(np.zeros(3), frame, np.array((0.0, 0.0, 1.0)),
                                     np.array((0.0, -1.0, 0.0)))
    assert np.allclose(corners, [[0, 4, -8], [0, 4, 8], [0, -4, 8], [0, -4, -8]])


def test_refdef_sprites_carry_their_picture_and_alpha() -> None:
    entities = [_sprite_entity(3), _sprite_entity(0, RF_TRANSLUCENT, 0.25),
                SimpleNamespace(model=None)]
    refdef = RefDef(vieworg=np.zeros(3, dtype=np.float32),
                    viewangles=np.zeros(3, dtype=np.float32),
                    entities=entities, num_entities=3)
    pictures = {"s_0.pcx": (10, 8, 16), "s_1.pcx": (20, 8, 16)}

    sprites = effects.refdef_sprites(refdef, pictures.get)
    assert sprites.vertices.shape == (8, 3)
    assert np.allclose(sprites.vertices[:, 0], 100.0)
    assert sprites.records[:, :3].tolist() == [[20, 8, 16], [10, 8, 16]]  # frame 3 is 1
    assert sprites.records[:, 3].view("<f4").tolist() == [1.0, 0.25]
    assert not len(effects.refdef_sprites(refdef, lambda _name: None))


def test_explosion_sprites_stand_upright_with_their_entitys_alpha() -> None:
    from quake2.client.scene import EXPLOSION_SPRITES

    # looking down at both: the ordinary sprite lies flat, the explosion stands
    entities = [_sprite_entity(0, alpha=0.5), _sprite_entity(0, 0, 0.5, EXPLOSION_SPRITES[0])]
    refdef = RefDef(vieworg=np.zeros(3, dtype=np.float32),
                    viewangles=np.array((90.0, 0.0, 0.0), dtype=np.float32),
                    entities=entities, num_entities=2)
    sprites = effects.refdef_sprites(refdef, lambda _name: (1, 8, 16))
    flat, standing = sprites.vertices[:4], sprites.vertices[4:]
    assert np.ptp(flat[:, 2]) == pytest.approx(0.0, abs=1e-4)
    assert np.ptp(standing[:, 2]) == pytest.approx(16.0)
    # Q2RTX takes the entity's alpha, translucent or not (an explosion fades)
    assert sprites.records[:, 3].view("<f4").tolist() == [0.5, 0.5]


def test_refdef_beams_are_q2rtxs_cylinders() -> None:
    beam = SimpleNamespace(flags=RF_BEAM | RF_TRANSLUCENT, frame=4, skinnum=255, alpha=0.3,
                           oldorigin=np.array((0.0, 0.0, 0.0)),
                           origin=np.array((0.0, 100.0, 0.0)))
    thin = SimpleNamespace(flags=RF_BEAM, frame=0)  # Q2RTX leaves out a zero width
    refdef = RefDef(entities=[beam, thin, SimpleNamespace(flags=0)], num_entities=3)

    beams = effects.refdef_beams(refdef, PALETTE, effects.EffectSettings(beam_width=2.0,
                                                                        emissive=10.0))
    assert len(beams) == 1
    assert beams.boxes.tolist() == [[-4.0, -4.0, -4.0, 4.0, 104.0, 4.0]]  # radius 2 * 4 / 2
    color, start_radius, direction_length = beams.records[0].tolist()
    assert color == pytest.approx([10.0, 10.0, 10.0, 0.3])
    assert start_radius == [0.0, 0.0, 0.0, 4.0]
    assert direction_length == [0.0, 1.0, 0.0, 100.0]
    assert not len(effects.refdef_beams(RefDef(), PALETTE, effects.EffectSettings()))


def test_the_shader_reads_the_records_where_they_are_written() -> None:
    shader = (Path(effects.__file__).parent / "shaders" / "world.comp").read_text()
    capacities = re.search(r"const int PARTICLE_CAPACITY = (\d+), SPRITE_CAPACITY = (\d+);",
                           shader)
    assert capacities is not None
    assert (int(capacities[1]), int(capacities[2])) == (effects.PARTICLE_CAPACITY,
                                                        effects.SPRITE_CAPACITY)
    assert f"{effects.BEAM_RECORD_ROWS} * beam" in shader
    assert f"EFFECTS_MASK = {effects.EFFECTS_MASK:#x}u" in shader


def test_a_cylinder_light_is_an_open_prism_around_its_axis() -> None:
    triangles = effects.cylinder_light_triangles(np.zeros(3), np.array((0.0, 0.0, 50.0)), 2.0)
    assert triangles.shape == (6, 3, 3)
    # every corner is at the radius from the axis, at either end
    assert np.allclose(np.hypot(triangles[..., 0], triangles[..., 1]), 2.0, atol=1e-3)
    assert set(np.round(triangles[..., 2].ravel(), 3)) == {0.0, 50.0}


def test_beams_are_lights_brought_to_the_adapted_luminance() -> None:
    from tests.q2data.builders import box_room

    bsp = box_room()
    later = SimpleNamespace(flags=RF_BEAM, frame=4, skinnum=0x08070605 | 255,
                            oldorigin=(0.0, -20.0, 0.0), origin=(10.0, 20.0, 0.0))
    first = SimpleNamespace(flags=RF_BEAM, frame=16, skinnum=128,
                            oldorigin=(0.0, -20.0, 10.0), origin=(-10.0, 20.0, 10.0))
    thin = SimpleNamespace(flags=RF_BEAM, frame=0, skinnum=0, oldorigin=(0.0, 0.0, 0.0),
                           origin=(0.0, 1.0, 0.0))
    refdef = RefDef(entities=[later, thin, first], num_entities=3)

    lights = effects.beam_lights(refdef, PALETTE, effects.EffectSettings(beam_lights=0.5), bsp)
    # six triangles a beam, sorted by origin (Q2RTX's compare_beams); none for thin
    assert len(lights) == 12
    assert all(light.adapted and light.cluster >= 0 for light in lights)
    grey = float(effects.decode_srgb(np.array([128]))[0])
    assert lights[0].color == pytest.approx((grey * 10.0,) * 3)  # 0.5 * 20
    assert lights[6].color == pytest.approx((10.0,) * 3)  # the skin's low byte, 255
    # five units longer than the beam at both ends
    length = np.linalg.norm(np.array(later.origin) - later.oldorigin)
    ends = lights[6:]
    axis = (np.array(later.origin) - later.oldorigin) / length
    along = [float(np.dot(corner - later.oldorigin, axis))
             for light in ends for corner in light.positions]
    assert min(along) == pytest.approx(-5.0, abs=1e-3)
    assert max(along) == pytest.approx(length + 5.0, abs=1e-3)

    off = effects.beam_lights(refdef, PALETTE, effects.EffectSettings(beam_lights=0.0), bsp)
    assert off == []


def test_sprite_pictures_are_not_srgb_as_q2rtxs():
    """Q2RTX loads sprite frames as UNORM images (IF_NONE): the tracer
    stores them, and world.comp's sprite_color reads them, without the sRGB
    decoding the skins get."""
    from quake2.client.renderer.vulkan.world import WorldTracer

    tracer = object.__new__(WorldTracer)
    tracer.sprite_textures = {}
    tracer.load_skin = lambda name, kind: np.zeros((2, 2, 4), np.uint8)
    stored = []
    tracer._store_alias_texture = lambda pixels, srgb=True: stored.append(srgb) or (1, 2, 2)
    assert tracer.sprite_texture("sprites/s_bfg1_0.pcx") == (1, 2, 2)
    assert stored == [False]
    shader = (Path(effects.__file__).parent / "shaders" / "world.comp").read_text()
    sprite_color = shader[shader.index("vec4 sprite_color("):]
    assert "texture_lod(info.xyz, uv, 0.0, false)" in sprite_color[:sprite_color.index("\n}")]
