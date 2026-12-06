"""Build and trace the static BSP scene with Vulkan ray queries."""

import math
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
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

# std430: four camera vec4s, two vec4s per light and a history header.
FRAME_BYTES = (5 + 2 * MAX_DLIGHTS) * 16
HISTORY_LIMIT = 64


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
    frame = np.zeros((5 + 2 * MAX_DLIGHTS, 4), dtype="<f4")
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
        if width <= 0 or height <= 0:
            raise ValueError("Trace width and height must be positive")
        self.device = device
        self.width = width
        self.height = height
        self.groups = (math.ceil(width / 8), math.ceil(height / 8), 1)
        self.previous_frame: bytes | None = None
        self.history_count = 0
        mesh = world_mesh(bsp)
        if not len(mesh.indices):
            raise FormatError("BSP has no triangles to trace")
        surfaces, texels = _world_data(read, bsp, mesh)
        world = bytes(FRAME_BYTES) + surfaces.tobytes()
        polygons = _polygon_lights(mesh, surfaces)
        self.polygon_count = len(polygons)
        polygon_bytes = polygons.tobytes() or bytes(16)
        vk = device.vk
        usage = vk.VK_BUFFER_USAGE_STORAGE_BUFFER_BIT
        limits = vk.vkGetPhysicalDeviceProperties(device.physical).limits
        size = width * height * 4
        if max(
            size, len(world), texels.nbytes, len(polygon_bytes)
        ) > limits.maxStorageBufferRange or any(
            self.groups[axis] > limits.maxComputeWorkGroupCount[axis] for axis in range(3)
        ):
            raise ValueError("BSP exceeds Vulkan device buffer or dispatch limits")

        self.builds: tuple[AccelerationBuild, AccelerationBuild] | None = prepare_triangle_scene(
            device,
            lifetime,
            mesh.positions.tobytes(),
            mesh.indices.tobytes(),
        )
        self.output = lifetime.enter_context(
            allocate_buffer(device, size, usage, host_visible=True),
        )
        history = lifetime.enter_context(allocate_buffer(device, size * 4, usage))
        self.world = self._upload(lifetime, world)
        textures = self._upload(lifetime, texels.tobytes())
        light_polygons = self._upload(lifetime, polygon_bytes)
        shader = (Path(__file__).parent / "shaders" / "world.spv").read_bytes()
        self.query = create_query_pipeline(
            device,
            lifetime,
            self.builds[1].handle,
            shader,
            [self.output, self.world, textures, light_polygons, history],
        )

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
    ) -> bytes:
        """Trace a camera view and return tightly packed RGBA bytes."""
        frame = _frame_data(camera, self.width, self.height, lights, self.polygon_count)
        frame_data = frame.tobytes()
        history_count = self.history_count if frame_data == self.previous_frame else 0
        if history_count < HISTORY_LIMIT:
            frame[-1, 0] = history_count
            with vulkan_errors(self.device.vk):
                with self.world.mapped() as mapped:
                    mapped[:FRAME_BYTES] = frame.tobytes()
                dispatch_query(self.device, self.query, self.groups, self.builds)
            self.builds = None
            self.previous_frame = frame_data
            self.history_count = history_count + 1
        with vulkan_errors(self.device.vk), self.output.mapped() as mapped:
            return bytes(mapped[:])
