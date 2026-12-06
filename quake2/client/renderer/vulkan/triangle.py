"""Run a synthetic hit-and-miss ray query on a windowless Vulkan device."""

import struct
import sys
from contextlib import ExitStack
from pathlib import Path

from quake2.client.renderer.vulkan.acceleration import prepare_triangle_scene
from quake2.client.renderer.vulkan.buffer import allocate_buffer
from quake2.client.renderer.vulkan.device import (
    ComputeDevice,
    VulkanDeviceError,
    open_compute_device,
)
from quake2.client.renderer.vulkan.query import create_query_pipelines, dispatch_query


def trace_triangle(device: ComputeDevice) -> tuple[int, int]:
    """Return the intersection types for two rays, one on either side of an edge."""
    vk = device.vk
    with ExitStack() as lifetime:
        vertices = struct.pack("<9f", -1, -1, 0, 1, -1, 0, 0, 1, 0)
        indices = struct.pack("<3I", 0, 1, 2)
        scene = prepare_triangle_scene(device, lifetime, vertices, indices)
        result = lifetime.enter_context(
            allocate_buffer(
                device,
                8,
                vk.VK_BUFFER_USAGE_STORAGE_BUFFER_BIT,
                host_visible=True,
            )
        )
        with result.mapped() as mapped:
            mapped[:] = b"\xff" * result.size
        shader = (Path(__file__).parent / "shaders" / "triangle.spv").read_bytes()
        query = create_query_pipelines(device, lifetime, scene[1].handle, (shader,), ((result,),))[
            0
        ][0]
        dispatch_query(device, query, (1, 1, 1), scene)
        with result.mapped() as mapped:
            hit, miss = struct.unpack("<2I", mapped[:])
        return hit, miss


def main() -> int:
    """Verify the device hit the triangle and missed beside it."""
    try:
        with open_compute_device() as device:
            driver = device.vk.vkGetPhysicalDeviceProperties(device.physical).deviceName
            result = trace_triangle(device)
    except (OSError, VulkanDeviceError) as error:
        sys.stderr.write(f"{error}\n")
        return 1
    if result != (1, 0):
        sys.stderr.write(f"{driver}: expected a triangle hit and a miss, got {result}\n")
        return 1
    sys.stdout.write(f"{driver}: triangle hit and miss verified\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
