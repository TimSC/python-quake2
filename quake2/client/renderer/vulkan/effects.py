"""Q2RTX's traced particles (transparency.c, path_tracer_particle.rahit).

Q2RTX doesn't rasterize its particles: each is a small quad facing the
camera, in a structure of its own that only the camera's rays and the
reflected and refracted rays see (AS_FLAG_EFFECTS). Along such a ray the
shader blends what it passes through, nearest first, into a transparent
layer, which goes over the pixel's colour after denoising. So a particle
shows through glass and water and in mirrors, and is hidden by what is in
front of it.

The quads are built here each frame (``particle_quads``) with their colours
(``particle_colors``); ``ParticleGeometry`` keeps the GPU buffer and the
bottom-level build they go into.
"""

from contextlib import ExitStack
from dataclasses import dataclass
from typing import Self

import numpy as np

from quake2.client.renderer.vulkan.acceleration import (
    AccelerationBuild,
    acceleration_address,
    prepare_triangle_buffer,
)
from quake2.client.renderer.vulkan.buffer import Buffer
from quake2.client.renderer.vulkan.device import ComputeDevice
from quake2.client.scene import RefDef
from quake2.shared import vectors

# Quake II's MAX_PARTICLES: the most a frame can hold
PARTICLE_CAPACITY = 4096
# One linear RGBA colour each, in the world buffer's last bytes
PARTICLE_COLOR_BYTES = PARTICLE_CAPACITY * 16
# world.comp's EFFECTS_MASK: Q2RTX's AS_FLAG_EFFECTS
EFFECTS_MASK = 0x10


@dataclass(frozen=True, slots=True)
class ParticleSettings:
    """Q2RTX's particle cvars: pt_enable_particles, pt_particle_size (the
    quad's half width, in units), pt_particle_softness (how a particle
    fades to its edge), pt_particle_brightness (its brightness at the
    adapted exposure) and pt_particle_emissive (a glowing particle's
    brightness, see ParticleGlow)."""

    enabled: bool = True
    size: float = 0.5
    softness: float = 0.7
    brightness: float = 100.0
    emissive: float = 10.0

    def glow_brightness(self, glows: np.ndarray) -> np.ndarray:
        """Each glow's brightness, as Q2RTX's client sets it."""
        table = np.array([0.5, 1.0, self.emissive], dtype=np.float32)
        return table[np.asarray(glows, dtype=np.intp)]


@dataclass(slots=True)
class Particles:
    """A frame's particles: their quads' corners (4 each) and their linear
    RGBA colours, alpha not premultiplied."""

    vertices: np.ndarray  # (4 * n, 3) float32
    colors: np.ndarray  # (n, 4) float32

    def __len__(self) -> int:
        return len(self.colors)

    @classmethod
    def empty(cls) -> Self:
        """No particles."""
        return cls(np.zeros((0, 3), np.float32), np.zeros((0, 4), np.float32))


def decode_srgb(values: np.ndarray) -> np.ndarray:
    """8-bit sRGB channels as linear values (Q2RTX's decode_srgb)."""
    x = np.asarray(values, dtype=np.float32) / 255.0
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4).astype(np.float32)


def particle_colors(indices: np.ndarray, alphas: np.ndarray, brightness: np.ndarray,
                    palette: np.ndarray) -> np.ndarray:
    """The particles' colours (cast_u32_to_f32_color): their palette
    entries made linear and scaled by their brightness, with their alpha."""
    colors = np.empty((len(indices), 4), dtype=np.float32)
    colors[:, :3] = decode_srgb(palette[np.asarray(indices) & 0xFF, :3]) * np.asarray(
        brightness, dtype=np.float32)[:, None]
    colors[:, 3] = alphas
    return colors


def particle_quads(origins: np.ndarray, alphas: np.ndarray, view_origin: np.ndarray,
                   view_up: np.ndarray, size: float) -> np.ndarray:
    """Each particle's quad, as Q2RTX's write_particle_geometry: facing the
    camera, its sides the cross products of the direction to the camera and
    the view's up (not made unit, as Q2RTX's), scaled by the size and by
    alpha^0.05, so a fading particle shrinks a little. Corners (4n, 3) in
    the order (-x +y), (+x +y), (+x -y), (-x -y)."""
    origins = np.asarray(origins, dtype=np.float64)
    toward = np.asarray(view_origin, dtype=np.float64) - origins
    length = np.linalg.norm(toward, axis=1, keepdims=True)
    toward = np.divide(toward, length, out=np.zeros_like(toward), where=length > 0.0)
    x_axis = np.cross(toward, np.asarray(view_up, dtype=np.float64))
    y_axis = np.cross(x_axis, toward)
    scale = (size * np.power(np.maximum(np.asarray(alphas, dtype=np.float64), 0.0), 0.05))
    x_axis *= scale[:, None]
    y_axis *= scale[:, None]
    corners = np.stack([origins - x_axis + y_axis, origins + x_axis + y_axis,
                        origins + x_axis - y_axis, origins - x_axis - y_axis], axis=1)
    return corners.reshape(-1, 3).astype(np.float32)


def quad_indices(count: int) -> np.ndarray:
    """Two triangles a quad, (0, 1, 2) and (2, 3, 0), as Q2RTX's
    fill_index_buffer: path_tracer_particle.rahit takes the corners' places
    in the quad from these."""
    base = np.arange(count, dtype=np.uint32)[:, None] * 4
    return (base + np.array([0, 1, 2, 2, 3, 0], dtype=np.uint32)).reshape(-1, 3)


def refdef_particles(refdef: RefDef, palette: np.ndarray,
                     settings: ParticleSettings) -> Particles:
    """The refdef's particles as Q2RTX traces them (write_particle_geometry):
    quads facing the view, of the settings' size, and brightened by their
    glow."""
    particles = refdef.particles[: refdef.num_particles] if refdef.particles else []
    particles = particles[:PARTICLE_CAPACITY]
    if not particles:
        return Particles.empty()
    up = [0.0, 0.0, 0.0]
    vectors.angle_vectors(list(refdef.viewangles), None, None, up)
    origins = np.array([particle.origin for particle in particles], dtype=np.float32)
    alphas = np.array([particle.alpha for particle in particles], dtype=np.float32)
    indices = np.array([particle.color for particle in particles], dtype=np.int64)
    glows = np.array([particle.glow for particle in particles], dtype=np.intp)
    return Particles(
        particle_quads(origins, alphas, np.asarray(refdef.vieworg), np.asarray(up),
                       settings.size),
        particle_colors(indices, alphas, settings.glow_brightness(glows), palette),
    )


class ParticleGeometry:
    """The particles' bottom-level structure, rebuilt each frame from up to
    PARTICLE_CAPACITY quads in a host-visible buffer."""

    def __init__(self, device: ComputeDevice, lifetime: ExitStack) -> None:
        vertex_bytes = PARTICLE_CAPACITY * 4 * 12
        self.buffer: Buffer
        self.buffer, self.build = prepare_triangle_buffer(
            device, lifetime, bytes(vertex_bytes),
            quad_indices(PARTICLE_CAPACITY).astype("<u4").tobytes(),
        )
        self.address = acceleration_address(device, self.build.handle)

    def update(self, particles: Particles) -> AccelerationBuild:
        """The build of this frame's quads (at most PARTICLE_CAPACITY)."""
        count = min(len(particles), PARTICLE_CAPACITY)
        data = particles.vertices[: 4 * count].astype("<f4", copy=False).tobytes()
        with self.buffer.mapped() as mapped:
            mapped[: len(data)] = data
        self.build.primitive_count = 2 * count
        return self.build
