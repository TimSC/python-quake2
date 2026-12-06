"""Build and trace the static BSP scene with Vulkan ray queries."""

import math
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

import numpy as np

from q2data.bsp import Bsp, SurfaceFlags
from q2data.errors import FormatError
from q2data.pcx import load_palette
from q2data.wal import load_wal
from quake2.client.renderer.vulkan.acceleration import AccelerationBuild, prepare_triangle_scene
from quake2.client.renderer.vulkan.buffer import Buffer, allocate_buffer
from quake2.client.renderer.vulkan.device import ComputeDevice, vulkan_errors
from quake2.client.renderer.vulkan.mesh import WorldMesh, world_mesh
from quake2.client.renderer.vulkan.query import create_query_pipeline, dispatch_query
from quake2.client.scene import MAX_DLIGHTS, DynamicLight
from quake2.shared.vectors import angle_vectors

# std430: camera, two vec4s per light, history settings and previous camera.
HISTORY_ROW = 4 + 2 * MAX_DLIGHTS
FRAME_BYTES = (HISTORY_ROW + 5) * 16
HISTORY_LIMIT = 64


def trace_size(width: int, height: int, percent: float | None) -> tuple[int, int]:
    """Scale both axes of the view by the same percentage."""
    scale = max(25.0, min(100.0, 50.0 if percent is None else percent)) / 100.0
    return max(1, math.floor(width * scale + 0.5)), max(1, math.floor(height * scale + 0.5))


@dataclass(slots=True)
class PreviewCamera:
    """Quake coordinates and degrees, independent of the window system."""

    origin: tuple[float, float, float]
    angles: tuple[float, float, float]
    fov_x: float = 90.0
    fov_y: float | None = None


def _frame_data(
    camera: PreviewCamera,
    width: int,
    height: int,
    lights: Sequence[DynamicLight],
    polygon_count: int = 0,
) -> np.ndarray:
    frame = np.zeros((HISTORY_ROW + 5, 4), dtype="<f4")
    frame[0, :3] = camera.origin
    frame[0, 3], frame[1, 3] = width, height
    forward, right, up = [0.0] * 3, [0.0] * 3, [0.0] * 3
    angle_vectors(camera.angles, forward, right, up)
    frame[1:4, :3] = (forward, right, up)
    horizontal = math.tan(math.radians(camera.fov_x) * 0.5)
    vertical = (
        horizontal * height / width
        if camera.fov_y is None
        else math.tan(math.radians(camera.fov_y) * 0.5)
    )
    frame[2, :3] *= horizontal
    frame[3, :3] *= vertical
    frame[2, 3] = min(len(lights), MAX_DLIGHTS)
    frame[3, 3] = polygon_count
    for i, light in enumerate(lights[:MAX_DLIGHTS]):
        frame[4 + 2 * i, :3] = light.origin
        frame[4 + 2 * i, 3] = light.intensity
        frame[5 + 2 * i, :3] = light.color
    return frame


def _world_data(
    read: Callable[[str], bytes], bsp: Bsp, mesh: WorldMesh
) -> tuple[np.ndarray, np.ndarray]:
    try:
        palette = load_palette(read("pics/colormap.pcx"))
    except FileNotFoundError:
        palette = None
    materials = np.zeros((len(bsp.texinfo), 3), dtype="<f4")
    texels = [np.array([0xFF888888], dtype="<u4")]
    loaded: dict[str, tuple[int, int, int]] = {}
    next_offset = 1
    for material in np.unique(mesh.material_indices):
        name = bsp.texinfo["texture"][material].decode("latin-1")
        if name not in loaded:
            try:
                texture = load_wal(read(f"textures/{name}.wal")) if palette is not None else None
            except FileNotFoundError:
                texture = None
            if texture is None or palette is None:
                loaded[name] = (0, 1, 1)
            else:
                colors = palette[texture.pixels].astype(np.uint32)
                texels.append(
                    (colors[..., 0] | colors[..., 1] << 8 | colors[..., 2] << 16 | 0xFF000000)
                    .astype("<u4")
                    .ravel(),
                )
                loaded[name] = (next_offset, texture.width, texture.height)
                next_offset += texture.width * texture.height
        materials[material] = loaded[name]
    # The shader stores the texture addresses alongside float UV axes in vec4s.
    # Float32 encodes the integer addresses exactly up to this limit.
    if next_offset > 2**24:
        raise FormatError("BSP preview texture data exceeds the shader's address range")

    triangles = np.zeros((len(mesh.indices), 4, 4), dtype="<f4")
    texinfo = bsp.texinfo[mesh.material_indices]
    triangles[:, 0, :3] = mesh.normals
    # Quake II emissive surfaces carry the map compiler's light intensity.
    emissive = (texinfo["flags"] & SurfaceFlags.LIGHT) != 0
    triangles[emissive, 0, 3] = np.clip(texinfo["value"][emissive] / 1000.0, 0.0, 32.0)
    triangles[:, 1:3, :] = texinfo["vecs"]
    triangles[:, 3, :3] = materials[mesh.material_indices]
    return triangles, np.concatenate(texels)


def _polygon_lights(mesh: WorldMesh, surfaces: np.ndarray) -> np.ndarray:
    """Pack emissive triangles and their area-weighted sampling distribution."""
    indices = np.flatnonzero(surfaces[:, 0, 3] > 0)
    vertices = mesh.positions[mesh.indices[indices]]
    areas = 0.5 * np.linalg.norm(
        np.cross(vertices[:, 1] - vertices[:, 0], vertices[:, 2] - vertices[:, 0]),
        axis=1,
    )
    valid = areas > 0
    indices, vertices, areas = indices[valid], vertices[valid], areas[valid]
    packed = np.zeros((len(indices), 3, 4), dtype="<f4")
    if len(indices):
        weights = areas.astype(np.float64) * surfaces[indices, 0, 3]
        probabilities = weights / weights.sum()
        packed[:, :, :3] = vertices
        packed[:, 0, 3] = probabilities.cumsum()
        packed[-1, 0, 3] = 1.0
        packed[:, 1, 3] = areas / probabilities
        packed[:, 2, 3] = indices * 4
    return packed


class HistoryMode(IntEnum):
    """Match the history mode read by the world compute shader."""

    RESET = 0
    STATIC = 1
    REPROJECT = 2


def _history_mode(frame: np.ndarray, previous: np.ndarray, denoise: bool) -> HistoryMode:
    if frame[2, 3] != previous[2, 3] or not np.array_equal(
        frame[4:HISTORY_ROW],
        previous[4:HISTORY_ROW],
    ):
        return HistoryMode.RESET
    if np.array_equal(frame[:4], previous[:4]):
        return HistoryMode.STATIC
    # Camera cuts, teleports and abrupt turns start with fresh lighting.
    delta = frame[0, :3] - previous[0, :3]
    if not denoise or np.dot(delta, delta) > 64**2 or np.dot(frame[1, :3], previous[1, :3]) < 0.85:
        return HistoryMode.RESET
    return HistoryMode.REPROJECT


class WorldTracer:
    """One static BSP scene, reused across camera frames."""

    def __init__(
        self,
        device: ComputeDevice,
        lifetime: ExitStack,
        read: Callable[[str], bytes],
        bsp: Bsp,
        width: int,
        height: int,
    ) -> None:
        self.device = device
        self.width = self.height = 0
        self.previous_frame: bytes | None = None
        self.history_count = 0
        self.history_buffer = 0
        self.sample_index = 0
        self.frame_resources = ExitStack()
        mesh = world_mesh(bsp)
        if not len(mesh.indices):
            raise FormatError("BSP has no triangles to trace")
        surfaces, texels = _world_data(read, bsp, mesh)
        world = bytes(FRAME_BYTES) + surfaces.tobytes()
        polygons = _polygon_lights(mesh, surfaces)
        self.polygon_count = len(polygons)
        polygon_bytes = polygons.tobytes() or bytes(16)
        self.properties = device.vk.vkGetPhysicalDeviceProperties(device.physical)
        if (
            max(len(world), texels.nbytes, len(polygon_bytes))
            > self.properties.limits.maxStorageBufferRange
        ):
            raise ValueError("BSP exceeds Vulkan device buffer limits")

        self.builds: tuple[AccelerationBuild, AccelerationBuild] | None = prepare_triangle_scene(
            device,
            lifetime,
            mesh.positions.tobytes(),
            mesh.indices.tobytes(),
        )
        self.scene = self.builds[1].handle
        self.world = self._upload(lifetime, world)
        self.textures = self._upload(lifetime, texels.tobytes())
        self.light_polygons = self._upload(lifetime, polygon_bytes)
        shaders = Path(__file__).parent / "shaders"
        self.trace_shader = (shaders / "world.spv").read_bytes()
        self.resolve_shader = (shaders / "resolve.spv").read_bytes()
        # Frame descriptors reference map buffers and must be released first.
        lifetime.callback(self.frame_resources.close)
        self.resize(width, height)

    def resize(self, width: int, height: int) -> None:
        """Replace per-pixel buffers while keeping the static scene."""
        if (width, height) == (self.width, self.height):
            return
        if width <= 0 or height <= 0:
            raise ValueError("Trace width and height must be positive")
        device = self.device
        vk = device.vk
        size = width * height * 4
        groups = (math.ceil(width / 8), math.ceil(height / 8), 1)
        if size * 12 > self.properties.limits.maxStorageBufferRange or any(
            groups[axis] > self.properties.limits.maxComputeWorkGroupCount[axis]
            for axis in range(3)
        ):
            raise ValueError("Trace resolution exceeds Vulkan device buffer or dispatch limits")

        usage = vk.VK_BUFFER_USAGE_STORAGE_BUFFER_BIT
        with vulkan_errors(vk), ExitStack() as resources:
            output = resources.enter_context(
                allocate_buffer(device, size, usage, host_visible=True),
            )
            history = [
                resources.enter_context(allocate_buffer(device, size * 12, usage))
                for _ in range(2)
            ]
            storage = [output, self.world, self.textures, self.light_polygons]
            # Each trace writes one history buffer and reads the other.
            passes = []
            for index in range(2):
                bindings = [*storage, history[index], history[1 - index]]
                trace = create_query_pipeline(
                    device,
                    resources,
                    self.scene,
                    self.trace_shader,
                    bindings,
                )
                resolve = create_query_pipeline(
                    device,
                    resources,
                    self.scene,
                    self.resolve_shader,
                    bindings,
                )
                passes.append((trace, resolve))
            self.frame_resources.close()
            self.frame_resources.enter_context(resources.pop_all())
        self.output = output
        self.passes = passes
        self.groups = groups
        self.width, self.height = width, height
        self.previous_frame = None
        self.history_count = 0
        self.history_buffer = 0
        self.sample_index = 0

    def _upload(self, lifetime: ExitStack, data: bytes) -> Buffer:
        buffer = lifetime.enter_context(
            allocate_buffer(
                self.device,
                len(data),
                self.device.vk.VK_BUFFER_USAGE_STORAGE_BUFFER_BIT,
                host_visible=True,
            )
        )
        with buffer.mapped() as mapped:
            mapped[:] = data
        return buffer

    def frame(
        self,
        camera: PreviewCamera,
        lights: Sequence[DynamicLight] = (),
        *,
        denoise: bool = True,
    ) -> bytes:
        """Trace a camera view and return tightly packed RGBA bytes."""
        frame = _frame_data(camera, self.width, self.height, lights, self.polygon_count)
        frame[HISTORY_ROW, 1] = denoise
        frame_data = frame.tobytes()
        stationary = frame_data == self.previous_frame
        if not stationary or self.history_count < HISTORY_LIMIT:
            if self.previous_frame is not None:
                previous = np.frombuffer(self.previous_frame, dtype="<f4").reshape(-1, 4)
                mode = _history_mode(frame, previous, denoise)
                if mode != HistoryMode.RESET:
                    frame[HISTORY_ROW, 0] = mode
                    frame[HISTORY_ROW, 2] = self.sample_index
                    frame[HISTORY_ROW + 1 :] = previous[:4]
                else:
                    self.sample_index = 0
            trace, resolve = self.passes[self.history_buffer]
            with vulkan_errors(self.device.vk):
                with self.world.mapped() as mapped:
                    mapped[:FRAME_BYTES] = frame.tobytes()
                dispatch_query(self.device, trace, self.groups, self.builds, resolve)
            self.builds = None
            self.previous_frame = frame_data
            self.history_count = self.history_count + 1 if stationary else 1
            self.history_buffer = 1 - self.history_buffer
            self.sample_index = (self.sample_index + 1) % 65536
        with vulkan_errors(self.device.vk), self.output.mapped() as mapped:
            return bytes(mapped[:])
