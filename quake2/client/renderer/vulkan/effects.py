"""Q2RTX's traced effects: particles, sprites and beams (transparency.c,
path_tracer_particle.rahit, path_tracer_sprite.rahit, path_tracer_beam.*).

Q2RTX doesn't rasterize them: each particle or sprite is a quad facing the
camera and each beam a box the shader tests for its cylinder, in a
structure of its own that only the camera's rays and the reflected and
refracted rays see (AS_FLAG_EFFECTS). Along such a ray the shader blends
what it passes through, nearest first, into a transparent layer, which goes
over the pixel's colour after denoising. So an effect shows through glass
and water and in mirrors, and is hidden by what is in front of it.

The quads and boxes are built here each frame with their records (a
particle's colour, a sprite's texture and alpha, a beam's colour and
line); ``EffectGeometry`` keeps a kind's GPU buffer and the bottom-level
build they go into.
"""

from collections.abc import Callable, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field
from typing import Self

import numpy as np

from q2data.bsp import Bsp, point_cluster
from quake2.client.renderer.files.models import SpriteFrame
from quake2.client.renderer.shared import ModelType
from quake2.client.renderer.vulkan.acceleration import (
    AccelerationBuild,
    acceleration_address,
    prepare_box_buffer,
    prepare_triangle_buffer,
)
from quake2.client.renderer.vulkan.buffer import Buffer
from quake2.client.renderer.vulkan.device import ComputeDevice
from quake2.client.renderer.vulkan.light_lists import cluster_points
from quake2.client.renderer.vulkan.model_lights import LightPoly
from quake2.client.scene import EXPLOSION_SPRITES, MAX_ENTITIES, OWN_COLOR, Particle, RefDef
from quake2.shared import vectors
from quake2.shared.effects import RF_BEAM

# Quake II's MAX_PARTICLES: the most a frame can hold
PARTICLE_CAPACITY = 4096
# a sprite or a beam is an entity
SPRITE_CAPACITY = MAX_ENTITIES
BEAM_CAPACITY = MAX_ENTITIES
# a beam's record: its colour, its start and radius, its direction and length
BEAM_RECORD_ROWS = 3
# The records, in the world buffer's last bytes: the particles', the
# sprites', then the beams' (world.comp's trace_effects reads them there).
EFFECT_RECORD_BYTES = (PARTICLE_CAPACITY + SPRITE_CAPACITY + BEAM_RECORD_ROWS * BEAM_CAPACITY) * 16
# world.comp's EFFECTS_MASK: Q2RTX's AS_FLAG_EFFECTS
EFFECTS_MASK = 0x10

# Q2RTX's MAX_BEAMS: the most beams that are lights
BEAM_LIGHT_CAPACITY = 64
# Q2RTX's vkpt_build_cylinder_light: a beam's light is the three sides of a
# prism around it, its corners at (up, left, along) in units of its radius
# and its length, two triangles a side.
_PRISM_CORNERS = np.array([
    (0.0, 1.0, 0.0), (0.866, -0.5, 0.0), (-0.866, -0.5, 0.0),
    (0.0, -1.0, 1.0), (-0.866, 0.5, 1.0), (0.866, 0.5, 1.0),
], dtype=np.float32)
_PRISM_TRIANGLES = np.array(
    [(0, 4, 2), (2, 4, 3), (2, 3, 1), (1, 3, 5), (1, 5, 0), (0, 5, 4)], dtype=np.intp,
)

# A sprite's texture in the tracer's atlas: (offset, width, height)
type TextureDescriptor = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class EffectSettings:
    """Q2RTX's effect cvars: pt_enable_particles, pt_enable_sprites and
    pt_enable_beams, pt_particle_size (the quad's half width, in units),
    pt_particle_softness (how a particle fades to its edge),
    pt_particle_brightness (its brightness at the adapted exposure),
    pt_particle_emissive (a glowing particle's and a beam's brightness,
    see ParticleGlow), pt_beam_width (a beam's width over its frame's),
    pt_beam_softness (how a beam fades to its edge) and pt_beam_lights (a
    beam's brightness as a light; 0 makes it none). The fog volumes' rows
    (fog.py's FogVolumes.rows) and pt_fog_brightness, their colours' scale,
    go with them: the tracer blends the fog around the effects."""

    particles: bool = True
    sprites: bool = True
    beams: bool = True
    particle_size: float = 0.5
    softness: float = 0.7
    brightness: float = 100.0
    emissive: float = 10.0
    beam_width: float = 1.0
    beam_softness: float = 1.0
    beam_lights: float = 1.0
    fog_volumes: np.ndarray | None = None
    fog_brightness: float = 0.01

    def glow_brightness(self, glows: np.ndarray) -> np.ndarray:
        """Each glow's brightness, as Q2RTX's client sets it."""
        table = np.array([0.5, 1.0, self.emissive], dtype=np.float32)
        return table[np.asarray(glows, dtype=np.intp)]


@dataclass(slots=True)
class Quads:
    """One kind of effect's quads: their corners (4 each) and one 16-byte
    record each (four float32 or uint32 words)."""

    vertices: np.ndarray  # (4 * n, 3) float32
    records: np.ndarray  # (n, 4), 4-byte words

    def __len__(self) -> int:
        return len(self.records)

    def geometry_bytes(self, count: int) -> bytes:
        """The first count quads' corners, as the build reads them."""
        return self.vertices[: 4 * count].astype("<f4", copy=False).tobytes()

    @classmethod
    def empty(cls) -> Self:
        """No quads."""
        return cls(np.zeros((0, 3), np.float32), np.zeros((0, 4), np.float32))


@dataclass(slots=True)
class Boxes:
    """The beams' boxes (min x, y, z, max x, y, z) and their records,
    BEAM_RECORD_ROWS rows of four float32 each."""

    boxes: np.ndarray  # (n, 6) float32
    records: np.ndarray  # (n, BEAM_RECORD_ROWS, 4) float32

    def __len__(self) -> int:
        return len(self.boxes)

    def geometry_bytes(self, count: int) -> bytes:
        """The first count boxes, as the build reads them."""
        return self.boxes[:count].astype("<f4", copy=False).tobytes()

    @classmethod
    def empty(cls) -> Self:
        """No beams."""
        return cls(np.zeros((0, 6), np.float32),
                   np.zeros((0, BEAM_RECORD_ROWS, 4), np.float32))


@dataclass(slots=True)
class Effects:
    """A frame's traced effects: the particles (records: linear RGBA, alpha
    not premultiplied), the sprites (records: their texture's atlas
    descriptor and their alpha's bits), the beams, and the beams' lights."""

    particles: Quads = field(default_factory=Quads.empty)
    sprites: Quads = field(default_factory=Quads.empty)
    beams: Boxes = field(default_factory=Boxes.empty)
    lights: list[LightPoly] = field(default_factory=list)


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


def own_colors(colors: np.ndarray, particles: Sequence[Particle], own: np.ndarray) -> None:
    """cl_show_lights' markers (OWN_COLOR) at places own in colors: their
    own bytes made linear and scaled by their own brightness, as Q2RTX's
    cast_u32_to_f32_color reads color -1."""
    for i in own.tolist():
        marker = particles[i]
        colors[i, :3] = decode_srgb(np.array(marker.rgb)) * marker.brightness


def particle_quads(origins: np.ndarray, alphas: np.ndarray, view_origin: np.ndarray,
                   view_up: np.ndarray, size: float,
                   radii: np.ndarray | None = None) -> np.ndarray:
    """Each particle's quad, as Q2RTX's write_particle_geometry: facing the
    camera, its sides the cross products of the direction to the camera and
    the view's up (not made unit, as Q2RTX's), scaled by the size and by
    alpha^0.05, so a fading particle shrinks a little, or by its own radius
    where it has one (radii, 0 for none: cl_show_lights' markers). Corners
    (4n, 3) in the order (-x +y), (+x +y), (+x -y), (-x -y)."""
    origins = np.asarray(origins, dtype=np.float64)
    toward = np.asarray(view_origin, dtype=np.float64) - origins
    length = np.linalg.norm(toward, axis=1, keepdims=True)
    toward = np.divide(toward, length, out=np.zeros_like(toward), where=length > 0.0)
    x_axis = np.cross(toward, np.asarray(view_up, dtype=np.float64))
    y_axis = np.cross(x_axis, toward)
    scale = (size * np.power(np.maximum(np.asarray(alphas, dtype=np.float64), 0.0), 0.05))
    if radii is not None:
        scale = np.where(radii != 0.0, radii, scale)
    x_axis *= scale[:, None]
    y_axis *= scale[:, None]
    corners = np.stack([origins - x_axis + y_axis, origins + x_axis + y_axis,
                        origins + x_axis - y_axis, origins - x_axis - y_axis], axis=1)
    return corners.reshape(-1, 3).astype(np.float32)


def sprite_corners(origin: np.ndarray, frame: SpriteFrame, up: np.ndarray,
                   right: np.ndarray) -> np.ndarray:
    """A sprite frame's quad facing the view, placed by the frame's origin
    point (GL3's and Q2RTX's): the corners (4, 3) at the picture's bottom
    left, top left, top right and bottom right."""
    origin = np.asarray(origin[:3], dtype=np.float32)
    return np.array([origin + along_up * up + along_right * right
                     for along_up, along_right in (
                         (-frame.origin_y, -frame.origin_x),
                         (frame.height - frame.origin_y, -frame.origin_x),
                         (frame.height - frame.origin_y, frame.width - frame.origin_x),
                         (-frame.origin_y, frame.width - frame.origin_x))],
                    dtype=np.float32)


def quad_indices(count: int) -> np.ndarray:
    """Two triangles a quad, (0, 1, 2) and (2, 3, 0), as Q2RTX's
    fill_index_buffer: the shader takes the corners' places in the quad
    from these."""
    base = np.arange(count, dtype=np.uint32)[:, None] * 4
    return (base + np.array([0, 1, 2, 2, 3, 0], dtype=np.uint32)).reshape(-1, 3)


def _view_vectors(refdef: RefDef) -> tuple[np.ndarray, np.ndarray]:
    """The view's right and up."""
    right = [0.0, 0.0, 0.0]
    up = [0.0, 0.0, 0.0]
    vectors.angle_vectors(list(refdef.viewangles), None, right, up)
    return np.asarray(right, dtype=np.float32), np.asarray(up, dtype=np.float32)


def refdef_particles(refdef: RefDef, palette: np.ndarray, settings: EffectSettings) -> Quads:
    """The refdef's particles as Q2RTX traces them (write_particle_geometry):
    quads facing the view, of the settings' size, and brightened by their
    glow."""
    particles = refdef.particles[: refdef.num_particles] if refdef.particles else []
    particles = particles[:PARTICLE_CAPACITY]
    if not particles:
        return Quads.empty()
    _right, up = _view_vectors(refdef)
    origins = np.array([particle.origin for particle in particles], dtype=np.float32)
    alphas = np.array([particle.alpha for particle in particles], dtype=np.float32)
    indices = np.array([particle.color for particle in particles], dtype=np.int64)
    glows = np.array([particle.glow for particle in particles], dtype=np.intp)
    colors = particle_colors(indices, alphas, settings.glow_brightness(glows), palette)
    own = np.flatnonzero(indices == OWN_COLOR)
    radii = None
    if len(own):
        own_colors(colors, particles, own)
        radii = np.zeros(len(particles))
        radii[own] = [particles[i].radius for i in own.tolist()]
    return Quads(
        particle_quads(origins, alphas, np.asarray(refdef.vieworg), up, settings.particle_size,
                       radii),
        colors,
    )


def refdef_sprites(refdef: RefDef,
                   texture: Callable[[str], TextureDescriptor | None]) -> Quads:
    """The refdef's sprites as Q2RTX traces them (write_sprite_geometry):
    their frames' quads facing the view (the explosion sprites upright),
    each with its picture's atlas descriptor (from texture, by name; a
    sprite without one is left out) and its entity's alpha."""
    entities = refdef.entities[: refdef.num_entities] if refdef.entities else []
    right, up = _view_vectors(refdef)
    upright = np.array((0.0, 0.0, 1.0))
    corners: list[np.ndarray] = []
    records: list[tuple[int, int, int, int]] = []
    for entity in entities:
        model = entity.model
        if model is None or model.type is not ModelType.SPRITE:
            continue
        sprite = model.extra_data
        if not sprite.num_frames:
            continue
        frame = sprite.frames[entity.frame % sprite.num_frames]
        descriptor = texture(frame.name)
        if descriptor is None:
            continue
        vertical = upright if model.name in EXPLOSION_SPRITES else up
        corners.append(sprite_corners(entity.origin, frame, vertical, right))
        alpha_bits = int(np.array([entity.alpha], "<f4").view("<u4")[0])
        records.append((*descriptor, alpha_bits))
        if len(records) == SPRITE_CAPACITY:
            break
    if not records:
        return Quads.empty()
    return Quads(np.concatenate(corners), np.array(records, dtype="<u4"))


def refdef_beams(refdef: RefDef, palette: np.ndarray, settings: EffectSettings) -> Boxes:
    """The refdef's beams as Q2RTX traces them (write_beam_geometry): each
    a cylinder with round ends from its old origin to its origin, of
    radius pt_beam_width times half its frame (a zero frame is left out),
    in its palette colour made linear and brought to pt_particle_emissive,
    with its alpha; its box holds it whole."""
    entities = refdef.entities[: refdef.num_entities] if refdef.entities else []
    beams = [entity for entity in entities if entity.flags & RF_BEAM and entity.frame]
    beams = beams[:BEAM_CAPACITY]
    if not beams:
        return Boxes.empty()
    starts = np.array([beam.oldorigin[:3] for beam in beams], dtype=np.float64)
    ends = np.array([beam.origin[:3] for beam in beams], dtype=np.float64)
    radii = settings.beam_width * np.array([beam.frame for beam in beams]) * 0.5
    lengths = np.linalg.norm(ends - starts, axis=1)
    directions = np.divide(ends - starts, lengths[:, None],
                           out=np.zeros_like(starts), where=lengths[:, None] > 0.0)
    boxes = np.hstack([np.minimum(starts, ends) - radii[:, None],
                       np.maximum(starts, ends) + radii[:, None]])
    records = np.zeros((len(beams), BEAM_RECORD_ROWS, 4), dtype=np.float32)
    records[:, 0] = particle_colors(
        np.array([beam.skinnum for beam in beams]),
        np.array([beam.alpha for beam in beams]),
        np.full(len(beams), settings.emissive), palette)
    records[:, 1, :3], records[:, 1, 3] = starts, radii
    records[:, 2, :3], records[:, 2, 3] = directions, lengths
    return Boxes(boxes.astype(np.float32), records)


class EffectGeometry:
    """One kind of effect's bottom-level structure, rebuilt each frame from
    up to capacity items in a host-visible buffer: quads of two triangles,
    or with boxes, the beams' boxes."""

    def __init__(self, device: ComputeDevice, lifetime: ExitStack, capacity: int,
                 boxes: bool = False) -> None:
        self.capacity = capacity
        self.buffer: Buffer
        if boxes:
            self.buffer, self.build = prepare_box_buffer(device, lifetime, capacity)
        else:
            self.buffer, self.build = prepare_triangle_buffer(
                device, lifetime, bytes(capacity * 4 * 12),
                quad_indices(capacity).astype("<u4").tobytes(),
            )
        self.primitives_per_item = 1 if boxes else 2
        self.address = acceleration_address(device, self.build.handle)

    def update(self, items: Quads | Boxes) -> AccelerationBuild:
        """The build of this frame's items (at most capacity)."""
        count = min(len(items), self.capacity)
        data = items.geometry_bytes(count)
        with self.buffer.mapped() as mapped:
            mapped[: len(data)] = data
        self.build.primitive_count = self.primitives_per_item * count
        return self.build


def cylinder_light_triangles(begin: np.ndarray, end: np.ndarray, radius: float) -> np.ndarray:
    """The six light triangles (6, 3, 3) of a cylinder from begin to end
    (Q2RTX's vkpt_build_cylinder_light)."""
    along = np.asarray(end, dtype=np.float64) - begin
    axis = along / max(float(np.linalg.norm(along)), 1e-12)
    if abs(axis[2]) < 0.9:
        left = np.cross((0.0, 0.0, 1.0), axis)
        left /= np.linalg.norm(left)
        up = np.cross(axis, left)
    else:
        up = np.cross(axis, (1.0, 0.0, 0.0))
        up /= np.linalg.norm(up)
        left = np.cross(up, axis)
    up /= np.linalg.norm(up)
    left /= np.linalg.norm(left)
    corners = (begin + np.outer(_PRISM_CORNERS[:, 0] * radius, up)
               + np.outer(_PRISM_CORNERS[:, 1] * radius, left)
               + np.outer(_PRISM_CORNERS[:, 2], along))
    return corners[_PRISM_TRIANGLES].astype(np.float32)


def beam_lights(refdef: RefDef, palette: np.ndarray, settings: EffectSettings,
                bsp: Bsp) -> list[LightPoly]:
    """The refdef's beams as lights (Q2RTX's vkpt_build_beam_lights): up to
    BEAM_LIGHT_CAPACITY of them in a stable order, each a cylinder five
    units longer at both ends, in its palette colour made linear and times
    pt_beam_lights and 20. Q2RTX also brings them to last frame's adapted
    luminance, which the shader does here; a light in no cluster is left
    out."""
    if settings.beam_lights <= 0.0:
        return []
    entities = refdef.entities[: refdef.num_entities] if refdef.entities else []
    beams = [entity for entity in entities if entity.flags & RF_BEAM][:BEAM_LIGHT_CAPACITY]
    # Q2RTX's compare_beams: by origin, then old origin
    beams.sort(key=lambda beam: (tuple(beam.origin[:3]), tuple(beam.oldorigin[:3])))
    lights: list[LightPoly] = []
    for beam in beams:
        if not beam.frame:
            continue
        begin = np.array(beam.oldorigin[:3], dtype=np.float64)
        end = np.array(beam.origin[:3], dtype=np.float64)
        axis = end - begin
        axis /= max(float(np.linalg.norm(axis)), 1e-12)
        triangles = cylinder_light_triangles(
            begin - 5.0 * axis, end + 5.0 * axis, settings.beam_width * beam.frame * 0.5,
        )
        index = beam.skinnum & 0xFF
        color = decode_srgb(palette[index, :3]) * (settings.beam_lights * 20.0)
        rgb = (float(color[0]), float(color[1]), float(color[2]))
        off_centers = cluster_points(triangles.reshape(-1, 3), np.arange(18).reshape(6, 3))
        for triangle, off_center in zip(triangles, off_centers, strict=True):
            cluster = point_cluster(bsp, off_center)
            if cluster < 0:
                continue
            lights.append(LightPoly(triangle, off_center.astype(np.float32), rgb,
                                    cluster=cluster, adapted=True))
    return lights
