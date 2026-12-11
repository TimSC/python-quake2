"""The clouds and distant mountains of Q2RTX's physical sky
(``physical_sky.comp``), baked into the port's sky cube on the CPU.

Q2RTX draws both into its sky every time the sun moves: a layer of clouds
1.4 km thick, 2 km above the ground, ray marched through a tiling noise
volume (``env/clouds.dds``) and lit by the sun and the sky; and a terrain
rendered offline into cube maps (``env/terrain_albedo.dds``,
``terrain_normal.dds``, ``terrain_depth.dds``), lit here and shadowed from
the sun by a height field (``env/terrain_heightmap.dds``). Where Q2RTX bakes
its cube at 1024 texels a side, the port's is smaller, so the terrain cubes
are first box filtered down to the bake's size, keeping how much of each
texel the terrain covers so the mountains' edges blend into the sky.
"""

import math
import struct
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from q2data.errors import FormatError
from quake2.client.renderer.vulkan.sky import cube_lookup

if TYPE_CHECKING:
    from quake2.client.renderer.vulkan.atmosphere import Atmosphere

# physical_sky.comp's cloud layer, in km above the ground, and its march.
CLOUD_START = 2.0
CLOUD_HEIGHT = 1.4
CLOUD_STEPS = 128
CLOUD_SUN_STEPS = 8
CLOUD_SUN_STEP = CLOUD_HEIGHT / (CLOUD_SUN_STEPS * 4)
CLOUD_DENSITY_THRESHOLD = 0.67
# Q2RTX's camera over its terrain, in km, and its terrain grid
# (precomputed_sky.h's ShadowmapWorldSize; heights are three times the
# height map's, and its border sits at -6 km).
TERRAIN_CAMERA = np.array([2.5, -2.9, 1.95])
TERRAIN_SIZE = 30.0
# Q2RTX's camera radius above the planet's centre (physical_sky.comp)
CAMERA_HEIGHT = 6360.1
# The clouds are soft, so the bake marches them at most this many texels a
# cube edge and fills in larger cubes between them, for its speed.
CLOUD_EDGE = 128

# The DDS pixel formats the sky's files use (DXGI's numbering).
DXGI_R32_FLOAT = 41
DXGI_B8G8R8A8_UNORM = 87
DDS_CUBEMAP = 0xFE00
DX10_TEXTURECUBE = 4


@dataclass(frozen=True, slots=True)
class CloudSettings:
    """Q2RTX's cloud cvars: physical_sky_draw_clouds, sky_scattering,
    sky_transmittance, sky_phase_g and sky_amb_phase_g."""

    draw: bool = True
    scattering: float = 5.0
    transmittance: float = 10.0
    phase_g: float = 0.9
    ambient_phase_g: float = 0.3


@dataclass(slots=True)
class Terrain:
    """The terrain cube at the bake's size: per face texel, its linear
    albedo, normal, ambient occlusion, depth (km) and the share of the
    texel the terrain covers."""

    albedo: np.ndarray
    normal: np.ndarray
    occlusion: np.ndarray
    depth: np.ndarray
    coverage: np.ndarray


@dataclass(slots=True)
class SkyLayers:
    """The sky's clouds and terrain: the cloud volume's two density
    channels (channel, depth, height, width), the full-size terrain cubes,
    and the terrain's heights."""

    clouds: np.ndarray
    terrain_albedo: np.ndarray
    terrain_normal: np.ndarray
    terrain_depth: np.ndarray
    heights: np.ndarray
    _terrain: dict[int, Terrain] | None = None

    @classmethod
    def load(cls, read: Callable[[str], bytes]) -> "SkyLayers":
        clouds = read_dds(read("env/clouds.dds"))
        if clouds.ndim != 4 or clouds.dtype != np.uint8:
            raise FormatError("env/clouds.dds is not a BGRA volume")
        heights = read_dds(read("env/terrain_heightmap.dds"))
        if heights.ndim != 2:
            raise FormatError("env/terrain_heightmap.dds is not a height map")
        cubes = [read_dds(read(f"env/terrain_{name}.dds"))
                 for name in ("albedo", "normal", "depth")]
        if any(cube.shape[0] != 6 for cube in cubes):
            raise FormatError("the terrain's cube maps need six faces")
        # Q2RTX loads the BGRA files as RGBA and reads the density from
        # what it then calls red and green: the files' first two bytes.
        density = np.ascontiguousarray(np.moveaxis(clouds[..., :2], -1, 0))
        return cls(density, cubes[0], cubes[1], cubes[2],
                   terrain_heights(heights))

    def terrain(self, edge: int) -> Terrain:
        """The terrain cube box filtered to edge texels a side."""
        if self._terrain is None:
            self._terrain = {}
        if edge not in self._terrain:
            self._terrain[edge] = reduce_terrain(
                self.terrain_albedo, self.terrain_normal, self.terrain_depth, edge)
        return self._terrain[edge]


def read_dds(data: bytes) -> np.ndarray:
    """A single-level DDS of the sky's formats: a 2D image (height, width),
    a volume (depth, height, width) or a cube (6, height, width), with four
    bytes per texel (B, G, R, A, as stored) or one float."""
    if len(data) < 128 or data[:4] != b"DDS ":
        raise FormatError("not a DDS file")
    size, _, height, width, _, depth, _ = struct.unpack_from("<7I", data, 4)
    if size != 124:
        raise FormatError("bad DDS header")
    four_cc = data[84:88]
    cube = False
    offset = 128
    dtype: np.dtype[np.generic]
    if four_cc == b"DX10":
        dxgi, _, misc, array_size = struct.unpack_from("<4I", data, 128)
        offset = 148
        cube = bool(misc & DX10_TEXTURECUBE)
        if array_size != 1:
            raise FormatError("DDS texture arrays are not supported")
        if dxgi == DXGI_B8G8R8A8_UNORM:
            dtype, channels = np.dtype(np.uint8), 4
        elif dxgi == DXGI_R32_FLOAT:
            dtype, channels = np.dtype("<f4"), 1
        else:
            raise FormatError(f"unsupported DDS pixel format {dxgi}")
    else:
        bits, red, green, blue = struct.unpack_from("<4I", data, 88)
        if (bits, red, green, blue) != (32, 0xFF0000, 0xFF00, 0xFF):
            raise FormatError("unsupported DDS pixel format")
        cube = struct.unpack_from("<I", data, 112)[0] & DDS_CUBEMAP == DDS_CUBEMAP
        dtype, channels = np.dtype(np.uint8), 4
    layers = 6 if cube else max(1, depth)
    count = layers * height * width * channels
    if len(data) < offset + count * np.dtype(dtype).itemsize:
        raise FormatError("DDS file is truncated")
    pixels = np.frombuffer(data, dtype=dtype, count=count, offset=offset)
    shape = (layers, height, width) + ((channels,) if channels > 1 else ())
    pixels = pixels.reshape(shape)
    return pixels[0] if layers == 1 and not cube else pixels


def terrain_heights(heights: np.ndarray) -> np.ndarray:
    """FillVertexAndIndexBuffers' grid heights in km: three times the map's,
    with the border pulled down to -6 km."""
    grid = heights.astype(np.float64) * 3.0
    grid[0, :] = grid[-1, :] = grid[:, 0] = grid[:, -1] = -6.0
    return grid


def reduce_terrain(
    albedo: np.ndarray, normal: np.ndarray, depth: np.ndarray, edge: int
) -> Terrain:
    """Box filter the terrain cubes to edge texels a side. Colour, normal,
    occlusion and depth are averaged over the texels the terrain covers
    (depth > 0)."""
    size = albedo.shape[1]
    if size % edge:
        raise FormatError("the terrain cube doesn't divide into the sky's size")
    block = size // edge
    faces: list[tuple[np.ndarray, ...]] = []
    for face in range(6):
        covered = (depth[face] > 0).astype(np.float32)
        # BGRA bytes: physical_sky.comp squares the albedo to linear, reads
        # the normal as (2r - 1, 1 - 2g, 2b - 1) and cubes its alpha
        colour = (albedo[face, ..., 2::-1].astype(np.float32) / 255) ** 2
        data = normal[face].astype(np.float32) / 255
        scale, bias = np.array([2, -2, 2], np.float32), np.array([-1, 1, -1], np.float32)
        vectors = data[..., 2::-1] * scale + bias
        vectors /= np.maximum(np.linalg.norm(vectors, axis=-1, keepdims=True), 1e-6)
        channels = (colour, vectors, data[..., 3:] ** 3, depth[face][..., None],
                    np.ones_like(covered)[..., None])
        values = np.concatenate(channels, axis=-1) * covered[..., None]
        sums = values.reshape(edge, block, edge, block, -1).sum(axis=(1, 3), dtype=np.float64)
        faces.append(sums)
    sums = np.stack(faces)
    count = sums[..., -1:]
    means = sums / np.maximum(count, 1e-9)
    normals = means[..., 3:6]
    normals /= np.maximum(np.linalg.norm(normals, axis=-1, keepdims=True), 1e-9)
    return Terrain(means[..., :3], normals, means[..., 6], means[..., 7],
                   count[..., 0] / (block * block))


def _sphere_distance(origin: np.ndarray, direction: np.ndarray, radius: float) -> np.ndarray:
    """physical_sky.comp's intersectSphere about the planet's centre."""
    b = 2.0 * np.einsum("...i,...i", direction, origin)
    c = np.einsum("...i,...i", origin, origin) - radius * radius
    root = np.sqrt(np.maximum(b * b - 4.0 * c, 0.0))
    q = (-b + np.where(b < 0, -root, root)) / 2.0
    t0, t1 = np.minimum(q, c / q), np.maximum(q, c / q)
    return np.asarray(np.where(t0 < 0, t1, t0))


def _repeat_trilinear(volume: np.ndarray, coords: np.ndarray, channel: int) -> np.ndarray:
    """One channel of a repeating, linearly filtered 3D texture at
    normalized (u, v, w) coordinates."""
    depth, height, width = volume.shape[1:]
    texels = volume[channel].reshape(-1)
    corners = []
    for axis, size, stride in ((0, width, 1), (1, height, width), (2, depth, width * height)):
        texel = coords[..., axis] * size - 0.5
        base = np.floor(texel)
        fraction = texel - base
        first = base.astype(np.intp) % size
        corners.append((first * stride, (first + 1) % size * stride, fraction))
    (x0, x1, fx), (y0, y1, fy), (z0, z1, fz) = corners
    result = np.zeros(coords.shape[:-1])
    for z, wz in ((z0, 1 - fz), (z1, fz)):
        for y, wy in ((y0, 1 - fy), (y1, fy)):
            row = z + y
            result += wz * wy * (texels[row + x0] * (1 - fx) + texels[row + x1] * fx)
    return result / 255.0


def cloud_density(clouds: np.ndarray, point: np.ndarray, w: np.ndarray) -> np.ndarray:
    """GetDensity: two scales of the noise volume, at height fraction w,
    as the share of it above the clouds' threshold."""
    coarse = np.concatenate((point[..., :2] * 0.02, w[..., None]), axis=-1)
    fine = np.concatenate((point[..., :2] * 0.2, w[..., None]), axis=-1)
    density = (_repeat_trilinear(clouds, coarse, 0)
               + (_repeat_trilinear(clouds, fine, 1) - 0.5) * 0.1)
    # FineRaymarching's rescale of what's above the threshold
    return np.maximum(0.0, density - CLOUD_DENSITY_THRESHOLD) / (1 - CLOUD_DENSITY_THRESHOLD)


def _henyey_greenstein(mu: np.ndarray | float, g: float) -> np.ndarray:
    return np.asarray((1 - g * g) / ((1 + g * g - 2 * g * mu) ** 1.5 * 4.0 * math.pi))


def march_clouds(
    atmosphere: "Atmosphere", clouds: np.ndarray, views: np.ndarray, sun: np.ndarray,
    settings: CloudSettings,
) -> tuple[np.ndarray, np.ndarray]:
    """physical_sky.comp's RaymarchClouds for each view direction from
    Q2RTX's camera: the cloud's light as the camera sees it (its scattering
    through the air, plus the air's own in front of it) and the clouds'
    transmittance, which mixes it with the sky behind."""
    count = len(views)
    camera = np.array([0.0, 0.0, CAMERA_HEIGHT])
    start = _sphere_distance(np.broadcast_to(camera, views.shape), views,
                             CAMERA_HEIGHT + CLOUD_START)
    end = _sphere_distance(np.broadcast_to(camera, views.shape), views,
                           CAMERA_HEIGHT + CLOUD_START + CLOUD_HEIGHT)
    length = end - start
    step = length / CLOUD_STEPS
    first = camera + views * start[:, None]
    # FineRaymarching: the sun's light reaching the layer, and the sky's
    _, sun_light = atmosphere.sky_radiance(first, np.broadcast_to(sun, views.shape), sun)
    sky_light = atmosphere.sky_irradiance(first, sun)
    cosine = views @ sun
    phase = _henyey_greenstein(cosine, settings.phase_g)[:, None]
    ambient_phase = _henyey_greenstein(cosine, settings.ambient_phase_g)[:, None]
    transmittance = np.ones(count)
    scattering = np.zeros((count, 3))
    hit = np.zeros((count, 3))
    found = np.zeros(count, dtype=bool)
    for index in range(CLOUD_STEPS):
        travelled = index * step
        point = first + views * travelled[:, None]
        density = cloud_density(clouds, point, travelled / length)
        dense = density > 0.01
        if not np.any(dense):
            continue
        new = dense & ~found
        hit[new] = point[new]
        found |= dense
        rows = np.flatnonzero(dense)
        transmittance[rows] *= np.exp(-settings.transmittance * step[rows] * density[rows])
        sun_transmittance = _sun_transmittance(
            clouds, point[rows], sun, travelled[rows], length[rows], settings)
        light = settings.scattering * step[rows, None] * (
            phase[rows] * sun_light[rows] * sun_transmittance[:, None]
            + ambient_phase[rows] * sky_light[rows])
        scattering[rows] += light * transmittance[rows, None]
    colour = np.zeros((count, 3))
    if np.any(found):
        rows = np.flatnonzero(found)
        air, air_transmittance = atmosphere.sky_radiance_to_point(
            np.broadcast_to(camera, (len(rows), 3)), hit[rows], sun)
        colour[rows] = scattering[rows] * air_transmittance + air
    return colour, transmittance


def _sun_transmittance(
    clouds: np.ndarray, points: np.ndarray, sun: np.ndarray, travelled: np.ndarray,
    length: np.ndarray, settings: CloudSettings,
) -> np.ndarray:
    """ComputeSunTransmittanceAtPos: a few steps towards the sun. As Q2RTX,
    the height fraction keeps counting along the view ray's."""
    transmittance = np.ones(len(points))
    alive = np.ones(len(points), dtype=bool)
    travelled = travelled.copy()
    for index in range(CLOUD_SUN_STEPS):
        point = points + sun * (index * CLOUD_SUN_STEP)
        density = cloud_density(clouds, point, travelled / length)
        dense = alive & (density > 0.01)
        transmittance[dense] *= np.exp(-settings.transmittance * CLOUD_SUN_STEP * density[dense])
        travelled += CLOUD_SUN_STEP
        alive &= travelled <= length
    return np.clip(transmittance, 0.0, 1.0)


def terrain_shadow(heights: np.ndarray, points: np.ndarray, sun: np.ndarray) -> np.ndarray:
    """Whether the sun reaches each terrain point (1) or the terrain hides it
    (0): Q2RTX renders the height field into a shadow map from the sun, here
    a march along the sun's direction over the same height field."""
    size = heights.shape[0]
    cell = TERRAIN_SIZE / size
    lit = np.ones(len(points))
    if sun[2] <= 0:
        return np.zeros(len(points))
    # The march rises with the sun, so a point is done once it is shadowed
    # or above the highest ground: only the others take the next step.
    highest = heights.max()
    active = np.flatnonzero(points[:, 2] <= highest)
    # far enough to leave the grid's highest ground, in steps a grid cell long
    # near the point and growing with distance
    distances = 0.05 * 1.05 ** np.arange(130)
    distances = distances[distances < TERRAIN_SIZE * 1.5]
    for distance in distances:
        if not len(active):
            break
        point = points[active] + sun * distance
        column = (point[:, 0] + TERRAIN_SIZE / 2) / cell
        row = (point[:, 1] + TERRAIN_SIZE / 2) / cell
        inside = (column >= 0) & (column < size - 1) & (row >= 0) & (row < size - 1)
        c0 = np.clip(column.astype(np.intp), 0, size - 2)
        r0 = np.clip(row.astype(np.intp), 0, size - 2)
        fc, fr = column - c0, row - r0
        ground = ((heights[r0, c0] * (1 - fc) + heights[r0, c0 + 1] * fc) * (1 - fr)
                  + (heights[r0 + 1, c0] * (1 - fc) + heights[r0 + 1, c0 + 1] * fc) * fr)
        shadowed = inside & (ground > point[:, 2])
        lit[active[shadowed]] = 0.0
        active = active[~shadowed & (point[:, 2] <= highest)]
    return lit


def shade_terrain(
    atmosphere: "Atmosphere", heights: np.ndarray, terrain: Terrain,
    index: tuple[np.ndarray, ...], views: np.ndarray, sun: np.ndarray,
) -> np.ndarray:
    """physical_sky.comp's terrain: the albedo lit by the sun (where the
    height field doesn't shadow it) and the sky, seen through the air."""
    offset = views * terrain.depth[index][:, None]
    shadow = terrain_shadow(heights, offset + TERRAIN_CAMERA, sun)
    camera = np.array([0.0, 0.0, 6360.0]) + TERRAIN_CAMERA
    point = camera + offset
    _, sun_light = atmosphere.sky_radiance(point, np.broadcast_to(sun, point.shape), sun)
    sky_light = atmosphere.sky_irradiance(point, sun)
    facing = np.maximum(0.0, terrain.normal[index] @ sun)[:, None]
    ground = terrain.albedo[index] * (facing * sun_light * shadow[:, None]
                                      + sky_light * terrain.occlusion[index][:, None]) / math.pi
    air, transmittance = atmosphere.sky_radiance_to_point(
        np.broadcast_to(camera, point.shape), point, sun)
    return np.asarray(ground * transmittance + air * 0.5)


def _halve(faces: np.ndarray) -> np.ndarray:
    """Cube faces (6, n, n, c) averaged down to half the edge."""
    size = faces.shape[1] // 2
    return np.asarray(faces.reshape(6, size, 2, size, 2, -1).mean(axis=(2, 4)))


def _double(faces: np.ndarray) -> np.ndarray:
    """Cube faces (6, n, n, c) filtered up to twice the edge, bilinearly
    within each face."""
    size = faces.shape[1]
    coords = np.clip(np.arange(2 * size) / 2 - 0.25, 0, size - 1)
    low = np.minimum(coords.astype(np.intp), size - 2)
    fraction = coords - low
    across = fraction[None, :, None, None]
    rows = faces[:, low] * (1 - across) + faces[:, low + 1] * across
    along = fraction[None, None, :, None]
    return np.asarray(rows[:, :, low] * (1 - along) + rows[:, :, low + 1] * along)


def overlay(
    atmosphere: "Atmosphere", layers: SkyLayers, settings: CloudSettings,
    rays: np.ndarray, radiance: np.ndarray, sun: np.ndarray,
) -> float:
    """Draw the clouds and the terrain over the bake's sky radiance (one
    ray and radiance per texel of a cube edge texels a side), in place.
    Returns the clouds' transmittance towards the sun, which dims the sun's
    light as Q2RTX's sun colour, summed over the clouded sun disc, does."""
    flat_rays = rays.reshape(-1, 3)
    flat = radiance.reshape(-1, 3)
    sun_transmittance = 1.0
    if settings.draw:
        edge = rays.shape[1]
        coarse = rays
        while coarse.shape[1] > CLOUD_EDGE and coarse.shape[1] % 2 == 0:
            coarse = _halve(coarse)
        coarse = coarse / np.linalg.norm(coarse, axis=-1, keepdims=True)
        views = coarse.reshape(-1, 3)
        colour = np.zeros((len(views), 3))
        transmittance = np.ones(len(views))
        cloudy = np.flatnonzero(views[:, 2] > -0.02)
        colour[cloudy], transmittance[cloudy] = march_clouds(
            atmosphere, layers.clouds, views[cloudy], sun, settings)
        layer = np.concatenate((colour, transmittance[:, None]), axis=-1)
        layer = layer.reshape(coarse.shape[:3] + (4,))
        while layer.shape[1] < edge:
            layer = _double(layer)
        layer = layer.reshape(-1, 4)
        clear = layer[:, 3:]
        flat[:] = layer[:, :3] * (1 - clear) + flat * clear
        if sun[2] > -0.02:
            _, towards_sun = march_clouds(atmosphere, layers.clouds, sun[None], sun, settings)
            sun_transmittance = float(towards_sun[0])
    terrain = layers.terrain(rays.shape[1])
    # the terrain cubes are looked up with y and z swapped, as Q2RTX does
    lookup = cube_lookup(terrain.depth.shape[1], flat_rays[:, [0, 2, 1]])
    coverage = terrain.coverage[lookup]
    covered = np.flatnonzero(coverage > 0)
    index = tuple(axis[covered] for axis in lookup)
    ground = shade_terrain(atmosphere, layers.heights, terrain, index, flat_rays[covered], sun)
    share = coverage[covered][:, None]
    flat[covered] = ground * share + flat[covered] * (1 - share)
    return sun_transmittance
