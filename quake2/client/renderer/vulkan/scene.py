"""The raster part of a 3D view, over the traced world: what the tracer
doesn't draw (the view weapon, translucent models and shells, sprites,
beams, particles, and the translucent surfaces: windows and water), as GL3
draws them, tested against the traced depth.

The traced view's depth is filled in from the trace's hit distances, then
the draws are made with one textured, vertex-coloured mesh pipeline, with
and without blending."""

import math
import struct
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from quake2.client.renderer import mesh
from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.files import surf as files_surf
from quake2.client.renderer.files.models import AliasModel, MeshModel, MeshPart, Sprite
from quake2.client.renderer.gl3.entities import entity_matrix, rotation_zyx
from quake2.client.renderer.gl3.mesh import fan_strip_triangles
from quake2.client.renderer.shared import Model, ModelType
from quake2.client.renderer.vulkan.buffer import Buffer
from quake2.client.renderer.vulkan.device import ComputeDevice
from quake2.client.renderer.vulkan.draw2d import StreamBuffer
from quake2.client.renderer.vulkan.effects import sprite_corners
from quake2.client.renderer.vulkan.materials import MaterialKind
from quake2.client.renderer.vulkan.pipelines import (
    PipelineState,
    make_graphics_pipeline,
    pipeline_layout,
)
from quake2.client.renderer.vulkan.textures import Texture
from quake2.client.scene import POWERSUIT_SCALE, Entity, RefDef
from quake2.shared import vectors
from quake2.shared.contents import SURF_FLOWING, SURF_TRANS33, SURF_TRANS66
from quake2.shared.effects import (
    RF_BEAM,
    RF_DEPTHHACK,
    RF_FULLBRIGHT,
    RF_TRANSLUCENT,
    RF_VIEWERMODEL,
    RF_WEAPONMODEL,
)

MESH_VERTEX = np.dtype([("position", "<f4", 3), ("texcoord", "<f4", 2), ("color", "<f4", 4)])
# the transform; gamma, intensity, alpha cutoff and colour limit; water and scroll
MESH_PUSH_BYTES = 96
# the viewport, the trace's size and tangents, near, far, the field swap and padding
FILL_PUSH_BYTES = 48

# GL3's projection's near plane (gl_znear's default); far enough for the
# traced distances
NEAR, FAR = 4.0, 16384.0
# the view weapon's depth range (GL3's glDepthRange), so it doesn't go into walls
WEAPON_DEPTH = 0.3
# GL3's defaults: gl3_overbrightbits, its models' light limit, the sprites'
# alpha test, gl3_particle_size and gl3_particle_fade_factor
OVERBRIGHT = 1.3
MODEL_LIGHT_LIMIT = 1.5
SPRITE_ALPHA_CUTOFF = 0.666
PARTICLE_SIZE = 40.0
PARTICLE_FADE = 1.2
NO_LIMIT = 1.0e9
# the opacity of an MD3 mesh of glass (Q2RTX traces its refraction)
GLASS_ALPHA = 0.3
BEAM_SEGMENTS = 6
# the faces of a translucent brush entity (R_DrawInlineBModel's)
TRANSLUCENT_BRUSH_ALPHA = 0.25


@dataclass(slots=True)
class SurfaceMesh:
    """A brush model face's triangles, for drawing it translucent."""

    texinfo: Any
    vertices: np.ndarray  # MESH_VERTEX, three a triangle, in its own alpha
    centre: np.ndarray
    radius: float
    alpha: float  # its own: 1 unless TRANS33 or TRANS66
    water: bool  # warped (its texture coordinates in texels)
    flowing: bool


@dataclass(slots=True)
class SurfaceSet:
    """A brush model's faces to draw translucent, with their bounding
    spheres as arrays (to cull them all at once)."""

    meshes: list[SurfaceMesh]
    centres: np.ndarray
    radii: np.ndarray

    @classmethod
    def of(cls, meshes: list[SurfaceMesh]) -> "SurfaceSet":
        centres = np.array([mesh_.centre for mesh_ in meshes], dtype=np.float64).reshape(-1, 3)
        return cls(meshes, centres, np.array([mesh_.radius for mesh_ in meshes]))


def surface_mesh(brush: Model, surface: ref_shared.Surface) -> SurfaceMesh:
    """The face's polygon as triangles (as gl3 builds its polygon)."""
    corners = files_surf.polygon_vertices(brush, surface, 1, 1)
    positions = np.array([corner[0][:3] for corner in corners], dtype=np.float32)
    texcoords = np.array([(corner[1], corner[2]) for corner in corners], dtype=np.float32)
    water = bool(surface.flags & ref_shared.SURF_DRAWTURB)
    image = surface.texinfo.image
    if water:
        texcoords *= (image.width, image.height)  # GL3's water works in texels
    flags = surface.texinfo.flags
    alpha = 0.333 if flags & SURF_TRANS33 else 0.666 if flags & SURF_TRANS66 else 1.0
    centre = positions.mean(axis=0)
    radius = float(np.max(np.linalg.norm(positions - centre, axis=1)))
    vertices = triangles(fan(positions), fan(texcoords),
                         np.array((1, 1, 1, alpha), dtype=np.float32))
    return SurfaceMesh(surface.texinfo, vertices, centre, radius, alpha, water,
                       bool(flags & SURF_FLOWING))


def frustum_planes(projection: np.ndarray) -> np.ndarray:
    """The view's left, right, top and bottom planes (normal, distance; a
    point is inside when normal . point + distance >= 0), from its clip
    transform's rows."""
    planes = np.array([projection[3] + projection[0], projection[3] - projection[0],
                       projection[3] + projection[1], projection[3] - projection[1]])
    return planes / np.linalg.norm(planes[:, :3], axis=1)[:, None]


def visible_spheres(planes: np.ndarray, centres: np.ndarray, radii: np.ndarray) -> np.ndarray:
    """Which spheres are at least partly inside every plane."""
    return np.all(centres @ planes[:, :3].T + planes[:, 3] >= -radii[:, None], axis=1)


def scroll(time: float, water: bool) -> float:
    """GL3's flowing textures' offset: water's in texels, the others' over
    the texture's width (as its shaders add them)."""
    period = time * 0.5 if water else time / 40.0
    offset = -64.0 * (period - int(period))
    return offset if offset != 0.0 else -64.0


@dataclass(slots=True)
class MeshDraw:
    """Triangles with one texture, transform and blending."""

    vertices: np.ndarray  # MESH_VERTEX, three a triangle
    texture: Texture
    transform: np.ndarray  # 4x4, rows: clip from world (or the model's)
    blended: bool = False  # alpha blended, without writing depth
    intensity: float = 1.0
    alpha_cutoff: float = 0.0
    color_limit: float = NO_LIMIT
    max_depth: float = 1.0
    water: bool = False  # warped (texel coordinates)
    time: float = 0.0
    scroll: float = 0.0
    # False ignores the texture's alpha. Q2RTX's model skins (the media pack's
    # MD3s) keep roughness there, not opacity: the blaster's is zero over
    # much of the gun.
    texture_alpha: bool = True


@dataclass(slots=True)
class DepthFill:
    """The traced view's depth: the trace's samples and how they were traced."""

    history: Buffer
    width: int
    height: int
    tan_x: float
    tan_y: float
    # The denoiser's checkerboard field swap for the trace, None when its
    # samples are in screen order.
    field_swap: int | None = None


@dataclass(slots=True)
class View3D:
    """A view's rectangle in the window, its traced depth and its draws."""

    x: int
    y: int
    width: int
    height: int
    fill: DepthFill | None
    draws: list[MeshDraw] = field(default_factory=list)

    def vertex_bytes(self) -> int:
        return sum(draw.vertices.nbytes for draw in self.draws)


def view_projection(origin: Sequence[float], angles: Sequence[float], tan_x: float,
                    tan_y: float, mirror: bool = False) -> np.ndarray:
    """Clip coordinates from the world's, for Vulkan (y down, depth 0 to 1),
    looking as the tracer's rays do."""
    forward = np.zeros(3, dtype=np.float32)
    right = np.zeros(3, dtype=np.float32)
    up = np.zeros(3, dtype=np.float32)
    vectors.angle_vectors(angles, forward, right, up)
    position = np.asarray(origin[:3], dtype=np.float64)
    view = np.identity(4)
    for row, axis in enumerate((right, -up, forward)):
        view[row, :3] = axis
        view[row, 3] = -np.dot(axis, position)
    scale = FAR / (FAR - NEAR)
    projection = np.array([
        [(-1.0 if mirror else 1.0) / tan_x, 0, 0, 0],
        [0, 1.0 / tan_y, 0, 0],
        [0, 0, scale, -NEAR * scale],
        [0, 0, 1, 0],
    ])
    return projection @ view


def entity_transform(entity: Entity) -> np.ndarray:
    """The model's world coordinates from its own (GL3's alias models' matrix:
    the pitch's sign is turned, as R_DrawAliasModel does)."""
    pitch, yaw, roll = entity.angles[0], entity.angles[1], entity.angles[2]
    matrix = rotation_zyx(yaw, pitch, -roll).astype(np.float64)  # by columns
    matrix[3, :3] = entity.origin[:3]
    return matrix.T


def triangles(positions: np.ndarray, texcoords: np.ndarray | None,
              colors: np.ndarray) -> np.ndarray:
    """Mesh vertices, from each vertex's position, texture coordinates and colour."""
    vertices = np.zeros(len(positions), dtype=MESH_VERTEX)
    vertices["position"] = positions
    if texcoords is not None:
        vertices["texcoord"] = texcoords
    vertices["color"] = colors
    return vertices


def fan(corners: np.ndarray) -> np.ndarray:
    """A convex polygon's corners as triangles."""
    order = [index for i in range(1, len(corners) - 1) for index in (0, i, i + 1)]
    return corners[order]


def alias_vertices(entity: Entity, header: AliasModel, light: np.ndarray,
                   alpha: float) -> np.ndarray:
    """The model between its frames, lit as GL3 lights it (the shells
    pushed out along their normals, in their colour)."""
    shell = bool(entity.flags & mesh.SHELLS)
    frame = header.frames[entity.frame]
    oldframe = header.frames[entity.oldframe]
    move, front, back = mesh.frame_lerp(entity, frame, oldframe, entity.backlerp)
    lerped = np.zeros((header.num_xyz, 4), dtype=np.float32)
    mesh.lerp_vertices(shell, header.num_xyz, frame, oldframe, lerped, move, front, back)
    if header.glcmds_tris is None:
        header.glcmds_tris = fan_strip_triangles(header.glcmds_counts)
    xyz = header.glcmds_xyz[header.glcmds_tris]
    if shell:
        return _lit_triangles(lerped[xyz, :3], None, None, light, alpha)
    levels = mesh.shade_dots(entity)[frame.verts[xyz, 3]]
    return _lit_triangles(lerped[xyz, :3], levels, header.glcmds_st[header.glcmds_tris],
                          light, alpha)


def part_vertices(entity: Entity, model: MeshModel, part: MeshPart, light: np.ndarray,
                  alpha: float) -> np.ndarray:
    """An MD3 mesh between its frames, lit as alias_vertices lights an MD2
    (its normals lit by GL3's formula for the MD2 normals)."""
    frame, oldframe = model.frames[entity.frame], model.frames[entity.oldframe]
    move, front, back = mesh.frame_lerp(entity, frame, oldframe, entity.backlerp)
    normals = part.normals[entity.frame]
    positions = move + part.points[entity.oldframe] * back + part.points[entity.frame] * front
    corners = part.triangles.ravel()
    if entity.flags & mesh.SHELLS:
        positions = positions + normals * POWERSUIT_SCALE
        return _lit_triangles(positions[corners], None, None, light, alpha)
    levels = mesh.shade_normals(entity, normals)[corners]
    return _lit_triangles(positions[corners], levels, part.texcoords[corners], light, alpha)


def _lit_triangles(positions: np.ndarray, levels: np.ndarray | None,
                   texcoords: np.ndarray | None, light: np.ndarray,
                   alpha: float) -> np.ndarray:
    """A model's triangle corners in the light: each lit by its normal's level
    (a shell is its light's colour, untextured), with GL3's overbright."""
    colors = np.empty((len(positions), 4), dtype=np.float32)
    colors[:, :3] = light if levels is None else levels[:, None] * light
    colors[:, :3] *= OVERBRIGHT
    colors[:, 3] = alpha
    return triangles(positions, texcoords, colors)


# the null model: a double pyramid, 16 units each way (GL3_DrawNullModel)
_NULL_RING = np.array([(16 * math.cos(i * math.pi / 2), 16 * math.sin(i * math.pi / 2), 0)
                       for i in range(5)])
_NULL_BELOW = np.vstack([(0, 0, -16), _NULL_RING])
_NULL_ABOVE = np.vstack([(0, 0, 16), _NULL_RING[::-1]])


def null_vertices(light: np.ndarray, fullbright: bool) -> np.ndarray:
    """An entity without a model, in the light at its origin. GL3 keeps the
    colour as bytes, wrapping light over 1 (c & 255): kept, as it shows."""
    level = np.ones(3) if fullbright else np.asarray(light[:3], dtype=np.float64)
    color = ((level * 255.0).astype(np.int64) & 255) / 255.0
    positions = np.vstack([fan(_NULL_BELOW), fan(_NULL_ABOVE)])
    return triangles(positions, None, np.append(color, 1.0)[None, :].repeat(len(positions), 0))


def sprite_vertices(entity: Entity, sprite: Sprite, up: np.ndarray, right: np.ndarray,
                    alpha: float) -> np.ndarray:
    """The sprite frame's quad, facing the view."""
    corners = sprite_corners(entity.origin, sprite.frames[entity.frame], up, right)
    texcoords = np.array(((0, 1), (0, 0), (1, 0), (1, 1)), dtype=np.float32)
    return triangles(fan(corners), fan(texcoords), np.array((1, 1, 1, alpha)))


def beam_vertices(entity: Entity, color: Sequence[int]) -> np.ndarray | None:
    """A beam: a tube from the entity's origin to its old origin, as wide as
    its frame (GL3's six sides)."""
    origin = np.array(entity.origin[:3], dtype=np.float32)
    direction = np.array(entity.oldorigin[:3], dtype=np.float32) - origin
    normalized = direction.copy()
    if vectors.vector_normalize(normalized) == 0:
        return None
    perpendicular = np.zeros(3, dtype=np.float32)
    vectors.perpendicular_vector(perpendicular, normalized)
    perpendicular *= entity.frame / 2
    starts = np.zeros((BEAM_SEGMENTS, 3), dtype=np.float32)
    for i in range(BEAM_SEGMENTS):
        vectors.rotate_point_around_vector(starts[i], normalized, perpendicular,
                                           (360.0 / BEAM_SEGMENTS) * i)
    starts += origin
    ends = starts + direction
    following = np.roll(np.arange(BEAM_SEGMENTS), -1)
    # each side: (start, end, next start) and (next start, end, next end)
    corners = np.stack([starts, ends, starts[following], starts[following], ends,
                        ends[following]], axis=1).reshape(-1, 3)
    rgba = (color[0] / 255, color[1] / 255, color[2] / 255, entity.alpha)
    return triangles(corners, None, np.array(rgba, dtype=np.float32))


def particle_vertices(refdef: RefDef, palette: Sequence[Sequence[int]], up: np.ndarray,
                      right: np.ndarray, tan_y: float) -> np.ndarray:
    """The particles as quads facing the view, as large as GL3's points:
    gl3_particle_size pixels at 480 lines high, divided by a tenth of the
    distance, which in the world is the same size at any distance."""
    particles = refdef.particles[: refdef.num_particles] if refdef.particles else []
    if not particles:
        return np.zeros(0, dtype=MESH_VERTEX)
    origins = np.array([p.origin for p in particles], dtype=np.float32)
    table = np.asarray(palette, dtype=np.float32)
    colors = np.empty((len(particles), 4), dtype=np.float32)
    colors[:, :3] = table[[p.color & 0xFF for p in particles], :3] / 255
    colors[:, 3] = [p.alpha for p in particles]
    radius = PARTICLE_SIZE / 480 * 10 * tan_y
    offsets = np.array([-up - right, up - right, up + right, -up - right, up + right,
                        right - up]) * radius
    corners = (origins[:, None, :] + offsets[None, :, :]).reshape(-1, 3)
    texcoords = np.tile(np.array(((0, 1), (0, 0), (1, 0), (0, 1), (1, 0), (1, 1)),
                                 dtype=np.float32), (len(particles), 1))
    return triangles(corners, texcoords, np.repeat(colors, 6, axis=0))


def particle_texels(size: int = 32) -> np.ndarray:
    """A round white particle, fading towards its edge (GL3's round points)."""
    centre = (np.arange(size) + 0.5) / size * 2 - 1
    distance = centre[:, None] ** 2 + centre[None, :] ** 2
    alpha = np.where(distance > 1, 0.0, np.minimum(1.0, PARTICLE_FADE * (1 - distance)))
    texels = np.full((size, size, 4), 255, dtype=np.uint8)
    texels[..., 3] = np.round(alpha * 255).astype(np.uint8)
    return texels


@dataclass(slots=True)
class SceneContext:
    """What building a view's draws needs from the renderer."""

    texture: Callable[[Any], Texture | None]  # an image's texture
    white: Texture
    particle: Texture
    palette: Sequence[Sequence[int]]
    light: Callable[[Entity], np.ndarray]  # GL3's shade_light for the model
    notexture: Any
    intensity: float
    gun_fov: float
    hand: float
    traced: set[int]  # the entities the tracer drew (their ids)
    world_model: Model | None = None
    draw_world: bool = True
    # the tracer drew the translucent surfaces of the world and of the
    # brush entities it traced (Q2RTX's reflections and refractions)
    traced_translucent: bool = False
    # the tracer drew the particles, sprites and beams (or left them out,
    # as Q2RTX's pt_enable_particles, pt_enable_sprites and pt_enable_beams
    # say)
    traced_effects: bool = False
    # GL3's marker for an entity without a model; Q2RTX draws none
    null_models: bool = True
    # a brush model's translucent faces (all its faces: for a translucent entity)
    translucent_surfaces: Callable[[Model, bool], SurfaceSet] = (
        lambda _model, _whole: SurfaceSet.of([]))
    # the light at an entity's origin (R_LightPoint), for the null model
    light_point: Callable[[Entity], np.ndarray] = (
        lambda _entity: np.ones(3, dtype=np.float32))
    # the Q2RTX material kind of a model's skin (an image)
    material_kind: Callable[[Any], MaterialKind] = lambda _image: MaterialKind.REGULAR


def build_view(refdef: RefDef, context: SceneContext, fill: DepthFill | None,
               draw_entities: bool) -> View3D:
    """The raster draws of a refdef, over its traced world (if any)."""
    view = View3D(refdef.x, refdef.y, refdef.width, refdef.height, fill)
    tan_x = math.tan(math.radians(refdef.fov_x) * 0.5)
    tan_y = math.tan(math.radians(refdef.fov_y) * 0.5)
    world = view_projection(refdef.vieworg, refdef.viewangles, tan_x, tan_y)
    forward = np.zeros(3, dtype=np.float32)
    right = np.zeros(3, dtype=np.float32)
    up = np.zeros(3, dtype=np.float32)
    vectors.angle_vectors(refdef.viewangles, forward, right, up)

    entities = refdef.entities[: refdef.num_entities] if draw_entities else []
    # the solid ones first, then the translucent (unsorted, as GL3); the
    # player's own model is only for the tracer's shadows and reflections
    for translucent in (False, True):
        for entity in entities:
            if (bool(entity.flags & RF_TRANSLUCENT) == translucent
                    and not entity.flags & RF_VIEWERMODEL
                    and id(entity) not in context.traced):
                view.draws.extend(_entity_draws(entity, refdef, context, world, up, right))
    particles = (np.zeros(0, dtype=MESH_VERTEX) if context.traced_effects
                 else particle_vertices(refdef, context.palette, up, right, tan_y))
    if len(particles):
        view.draws.append(MeshDraw(particles, context.particle, world, blended=True))
    view.draws.extend(_surface_draws(refdef, context, world, entities))
    return view


def brush_transform(entity: Entity) -> np.ndarray:
    """A brush entity's world coordinates from its model's (as it is traced)."""
    pitch, yaw, roll = entity.angles
    matrix = rotation_zyx(yaw, pitch, roll).astype(np.float64)
    matrix[3, :3] = entity.origin[:3]
    return matrix.T


def _surface_draws(refdef: RefDef, context: SceneContext, world: np.ndarray,
                   entities: Sequence[Entity]) -> list[MeshDraw]:
    """The translucent faces of the world (those in the view) and of the
    brush entities, back to front; a translucent brush entity's every face.
    Faces in a row with the same texture are drawn together."""
    # (distance, face, entity, transform or None for the world's, alpha)
    placed: list[tuple[float, SurfaceMesh, Entity | None, np.ndarray | None, float]] = []
    origin = np.asarray(refdef.vieworg[:3], dtype=np.float64)
    if context.world_model is not None and context.draw_world and not context.traced_translucent:
        faces = context.translucent_surfaces(context.world_model, False)
        if faces.meshes:
            inside = visible_spheres(frustum_planes(world), faces.centres, faces.radii)
            distances = np.sum((faces.centres - origin) ** 2, axis=1)
            for index in np.flatnonzero(inside):
                face = faces.meshes[index]
                placed.append((float(distances[index]), face, None, None, face.alpha))
    for entity in entities:
        model = entity.model
        if model is None or model.type is not ModelType.BRUSH or entity.flags & RF_BEAM:
            continue
        if context.traced_translucent and id(entity) in context.traced:
            continue
        faces = context.translucent_surfaces(model, bool(entity.flags & RF_TRANSLUCENT))
        if not faces.meshes:
            continue
        transform = brush_transform(entity)
        centres = faces.centres @ transform[:3, :3].T + transform[:3, 3]
        distances = np.sum((centres - origin) ** 2, axis=1)
        for face, distance in zip(faces.meshes, distances, strict=True):
            alpha = face.alpha if face.alpha < 1 else TRANSLUCENT_BRUSH_ALPHA
            placed.append((float(distance), face, entity, transform, alpha))

    draws: list[MeshDraw] = []
    last_key: tuple[Any, ...] | None = None
    pieces: list[np.ndarray] = []
    for _, face, entity, transform, alpha in sorted(placed, key=lambda item: -item[0]):
        image = files_surf.texture_animation(entity, face.texinfo)
        texture = context.texture(image or context.notexture)
        if texture is None:
            continue
        vertices = face.vertices
        if alpha != face.alpha:
            vertices = vertices.copy()
            vertices["color"][:, 3] = alpha
        key = (texture, alpha, face.water, face.flowing, id(transform))
        if key == last_key:
            pieces.append(vertices)
            continue
        if pieces:
            draws[-1].vertices = np.concatenate(pieces)
        pieces = [vertices]
        last_key = key
        draws.append(MeshDraw(
            vertices, texture, world if transform is None else world @ transform, blended=True,
            intensity=context.intensity, water=face.water, time=refdef.time,
            scroll=scroll(refdef.time, face.water) if face.flowing else 0.0,
        ))
    if pieces:
        draws[-1].vertices = np.concatenate(pieces)
    return draws


def _entity_draws(entity: Entity, refdef: RefDef, context: SceneContext, world: np.ndarray,
                  up: np.ndarray, right: np.ndarray) -> list[MeshDraw]:
    translucent = bool(entity.flags & RF_TRANSLUCENT)
    if entity.flags & RF_BEAM:
        if context.traced_effects:
            return []
        vertices = beam_vertices(entity, context.palette[entity.skinnum & 0xFF])
        if vertices is None:
            return []
        return [MeshDraw(vertices, context.white, world, blended=True)]
    model = entity.model
    if model is None:
        if not context.null_models:
            return []
        vertices = null_vertices(context.light_point(entity),
                                 bool(entity.flags & RF_FULLBRIGHT))
        # GL3 rotates it as any entity, not as an alias model
        transform = world @ entity_matrix(entity).astype(np.float64).T
        return [MeshDraw(vertices, context.white, transform, blended=translucent,
                         color_limit=NO_LIMIT)]
    if model.type is ModelType.BRUSH:
        return []  # the opaque brush models are traced
    if model.type is ModelType.SPRITE:
        if context.traced_effects:
            return []
        sprite = model.extra_data
        entity.frame %= sprite.num_frames
        texture = context.texture(model.skins[entity.frame] or context.notexture)
        if texture is None:
            return []
        alpha = entity.alpha if translucent else 1.0
        vertices = sprite_vertices(entity, sprite, up, right, alpha)
        if alpha == 1.0:
            return [MeshDraw(vertices, texture, world, intensity=context.intensity,
                             alpha_cutoff=SPRITE_ALPHA_CUTOFF)]
        return [MeshDraw(vertices, texture, world, blended=True, intensity=context.intensity)]
    return _alias_draws(entity, refdef, context, world)


def _alias_draws(entity: Entity, refdef: RefDef, context: SceneContext,
                 world: np.ndarray) -> list[MeshDraw]:
    weapon = bool(entity.flags & RF_WEAPONMODEL)
    if weapon and context.hand == 2:
        return []
    header = entity.model.extra_data
    if not isinstance(header, AliasModel | MeshModel):
        return []
    mesh.check_frames(entity, entity.model)
    shell = bool(entity.flags & mesh.SHELLS)
    translucent = bool(entity.flags & RF_TRANSLUCENT)
    alpha = entity.alpha * 0.666 if translucent else 1.0
    light = context.light(entity)
    # (vertices, texture, blended, whether the skin's alpha is opacity)
    pieces: list[tuple[np.ndarray, Texture, bool, bool]] = []
    if isinstance(header, AliasModel):
        image = mesh.select_skin(entity, entity.model, context.notexture)
        texture = context.white if shell else context.texture(image)
        if texture is not None:
            pieces.append((alias_vertices(entity, header, light, alpha), texture, translucent,
                           True))
    else:
        for part in header.parts:
            image = mesh.select_part_skin(entity, part.skins, context.notexture)
            kind = context.material_kind(image)
            if kind is MaterialKind.INVISIBLE:
                continue  # as Q2RTX: the machinegun's flash, drawn otherwise
            glass = kind is MaterialKind.GLASS
            texture = context.white if shell else context.texture(image)
            if texture is not None:
                vertices = part_vertices(entity, header, part, light,
                                         alpha * GLASS_ALPHA if glass else alpha)
                pieces.append((vertices, texture, translucent or glass, False))
    transform = world
    if weapon:
        # the weapon in its own field of view (r_gunfov), mirrored for the left hand
        gun_fov = refdef.fov_y if context.gun_fov < 0 else context.gun_fov
        tan_y = math.tan(math.radians(gun_fov) * 0.5)
        tan_x = tan_y * refdef.width / refdef.height
        transform = view_projection(refdef.vieworg, refdef.viewangles, tan_x, tan_y,
                                    mirror=context.hand == 1)
    transform = transform @ entity_transform(entity)
    return [MeshDraw(
        vertices, texture, transform, blended=blended,
        intensity=1.0 if shell else context.intensity,
        color_limit=NO_LIMIT if shell else MODEL_LIGHT_LIMIT,
        max_depth=WEAPON_DEPTH if entity.flags & RF_DEPTHHACK else 1.0,
        # GL3's alias shader has no alpha test: a skin's alpha never cuts holes.
        alpha_cutoff=-1.0,
        texture_alpha=texture_alpha,
    ) for vertices, texture, blended, texture_alpha in pieces]


class SceneRaster:
    """The depth fill and mesh pipelines in the swapchain's render pass, and
    recording a view with them."""

    def __init__(self, device: ComputeDevice, lifetime: ExitStack, render_pass: Any,
                 texture_layout: Any) -> None:
        self.device = device
        vk = device.vk
        both = vk.VK_SHADER_STAGE_VERTEX_BIT | vk.VK_SHADER_STAGE_FRAGMENT_BIT
        self.mesh_layout = pipeline_layout(device, [texture_layout], MESH_PUSH_BYTES, both)
        lifetime.callback(vk.vkDestroyPipelineLayout, device.handle, self.mesh_layout, None)
        self.opaque, self.blended = (
            make_graphics_pipeline(device, self.mesh_layout, render_pass, "mesh", MESH_VERTEX,
                                   state)
            for state in (PipelineState(depth_test=True, depth_write=True),
                          PipelineState(blend=True, depth_test=True))
        )
        for pipeline in (self.opaque, self.blended):
            lifetime.callback(vk.vkDestroyPipeline, device.handle, pipeline, None)

        storage = vk.VK_DESCRIPTOR_TYPE_STORAGE_BUFFER
        self.fill_set_layout = vk.vkCreateDescriptorSetLayout(
            device.handle,
            vk.VkDescriptorSetLayoutCreateInfo(pBindings=[vk.VkDescriptorSetLayoutBinding(
                binding=0, descriptorType=storage, descriptorCount=1,
                stageFlags=vk.VK_SHADER_STAGE_FRAGMENT_BIT,
            )]),
            None,
        )
        lifetime.callback(vk.vkDestroyDescriptorSetLayout, device.handle,
                          self.fill_set_layout, None)
        self.fill_pool = vk.vkCreateDescriptorPool(
            device.handle,
            vk.VkDescriptorPoolCreateInfo(
                maxSets=1, pPoolSizes=[vk.VkDescriptorPoolSize(type=storage, descriptorCount=1)],
            ),
            None,
        )
        lifetime.callback(vk.vkDestroyDescriptorPool, device.handle, self.fill_pool, None)
        self.fill_set = vk.vkAllocateDescriptorSets(
            device.handle,
            vk.VkDescriptorSetAllocateInfo(descriptorPool=self.fill_pool,
                                           pSetLayouts=[self.fill_set_layout]),
        )[0]
        self.fill_layout = pipeline_layout(device, [self.fill_set_layout], FILL_PUSH_BYTES,
                                           vk.VK_SHADER_STAGE_FRAGMENT_BIT)
        lifetime.callback(vk.vkDestroyPipelineLayout, device.handle, self.fill_layout, None)
        self.fill = make_graphics_pipeline(
            device, self.fill_layout, render_pass, "depthfill", None,
            PipelineState(depth_test=True, depth_write=True, always_pass=True,
                          color_write=False),
        )
        lifetime.callback(vk.vkDestroyPipeline, device.handle, self.fill, None)
        self.filled_history: Buffer | None = None
        self.gamma = 1.0  # 1 / vid_gamma, set for each frame

    def prepare(self, view: View3D) -> None:
        """Before recording: point the depth fill at the view's trace (only
        one traced view a frame: the descriptor isn't changed while in use)."""
        if view.fill is None or view.fill.history is self.filled_history:
            return
        vk = self.device.vk
        history = view.fill.history
        vk.vkUpdateDescriptorSets(self.device.handle, 1, [vk.VkWriteDescriptorSet(
            dstSet=self.fill_set, dstBinding=0, descriptorCount=1,
            descriptorType=vk.VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,
            pBufferInfo=[vk.VkDescriptorBufferInfo(buffer=history.handle, offset=0,
                                                   range=history.size)],
        )], 0, None)
        self.filled_history = history

    def record(self, command: Any, stream: StreamBuffer, view: View3D) -> None:
        """The view's depth (cleared, then the trace's), and its draws."""
        vk = self.device.vk
        rect = vk.VkRect2D(offset=vk.VkOffset2D(x=view.x, y=view.y),
                           extent=vk.VkExtent2D(width=view.width, height=view.height))
        vk.vkCmdSetScissor(command, 0, 1, [rect])
        vk.vkCmdClearAttachments(
            command, 1,
            [vk.VkClearAttachment(aspectMask=vk.VK_IMAGE_ASPECT_DEPTH_BIT,
                                  clearValue=vk.VkClearValue(
                                      depthStencil=vk.VkClearDepthStencilValue(depth=1.0)))],
            1, [vk.VkClearRect(rect=rect, baseArrayLayer=0, layerCount=1)],
        )
        draws = [draw for draw in view.draws if len(draw.vertices)]
        if not draws:
            # nothing to test against the traced depth (Q2RTX's view: the
            # tracer drew every 3D thing)
            return
        self._set_viewport(command, view, 1.0)
        if view.fill is not None:
            fill = view.fill
            vk.vkCmdBindPipeline(command, vk.VK_PIPELINE_BIND_POINT_GRAPHICS, self.fill)
            vk.vkCmdBindDescriptorSets(command, vk.VK_PIPELINE_BIND_POINT_GRAPHICS,
                                       self.fill_layout, 0, 1, [self.fill_set], 0, None)
            swap = -1.0 if fill.field_swap is None else float(fill.field_swap)
            constants = struct.pack("<12f", view.x, view.y, view.width, view.height,
                                    fill.width, fill.height, fill.tan_x, fill.tan_y, NEAR, FAR,
                                    swap, 0.0)
            vk.vkCmdPushConstants(command, self.fill_layout, vk.VK_SHADER_STAGE_FRAGMENT_BIT,
                                  0, FILL_PUSH_BYTES, vk.ffi.from_buffer(constants))
            vk.vkCmdDraw(command, 3, 1, 0, 0)
        assert stream.buffer is not None
        offset = stream.append(np.concatenate([draw.vertices for draw in draws]))
        vk.vkCmdBindVertexBuffers(command, 0, 1, [stream.buffer.handle], [offset])
        stages = vk.VK_SHADER_STAGE_VERTEX_BIT | vk.VK_SHADER_STAGE_FRAGMENT_BIT
        bound_pipeline = bound_texture = None
        max_depth = 1.0
        first = 0
        for draw in draws:
            pipeline = self.blended if draw.blended else self.opaque
            if pipeline is not bound_pipeline:
                vk.vkCmdBindPipeline(command, vk.VK_PIPELINE_BIND_POINT_GRAPHICS, pipeline)
                bound_pipeline = pipeline
            if draw.max_depth != max_depth:
                self._set_viewport(command, view, draw.max_depth)
                max_depth = draw.max_depth
            if draw.texture is not bound_texture:
                vk.vkCmdBindDescriptorSets(command, vk.VK_PIPELINE_BIND_POINT_GRAPHICS,
                                           self.mesh_layout, 0, 1, [draw.texture.descriptor],
                                           0, None)
                bound_texture = draw.texture
            constants = (draw.transform.T.astype("<f4").tobytes()
                         + struct.pack("<8f", self.gamma, draw.intensity, draw.alpha_cutoff,
                                       draw.color_limit, float(draw.water), draw.time,
                                       draw.scroll, float(not draw.texture_alpha)))
            vk.vkCmdPushConstants(command, self.mesh_layout, stages, 0, MESH_PUSH_BYTES,
                                  vk.ffi.from_buffer(constants))
            vk.vkCmdDraw(command, len(draw.vertices), 1, first, 0)
            first += len(draw.vertices)

    def _set_viewport(self, command: Any, view: View3D, max_depth: float) -> None:
        vk = self.device.vk
        vk.vkCmdSetViewport(command, 0, 1, [vk.VkViewport(
            x=view.x, y=view.y, width=view.width, height=view.height, minDepth=0.0,
            maxDepth=max_depth,
        )])
