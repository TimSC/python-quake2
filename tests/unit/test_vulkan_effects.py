"""Q2RTX's traced particles (effects.py), without a GPU."""

from types import SimpleNamespace

import numpy as np
import pytest

from quake2.client.renderer.vulkan import effects
from quake2.client.scene import ParticleGlow, RefDef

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

    settings = effects.ParticleSettings()
    particles = effects.refdef_particles(refdef, PALETTE, settings)
    assert len(particles) == 2
    assert particles.vertices.shape == (8, 3)
    assert np.allclose(particles.vertices[:, 0], 50.0)
    assert np.allclose(particles.colors, 1.0)
    assert not len(effects.refdef_particles(RefDef(), PALETTE, settings))


def test_glows_are_q2rtxs_brightnesses() -> None:
    settings = effects.ParticleSettings(emissive=7.0)
    glows = [ParticleGlow.DIM, ParticleGlow.NORMAL, ParticleGlow.EMISSIVE]
    assert settings.glow_brightness(np.array(glows)).tolist() == [0.5, 1.0, 7.0]
