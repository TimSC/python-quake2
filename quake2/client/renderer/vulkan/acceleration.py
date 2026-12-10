"""Allocate and record Vulkan acceleration-structure builds."""

from contextlib import ExitStack
from dataclasses import dataclass
from enum import IntFlag
from typing import Any

from quake2.client.renderer.vulkan.buffer import (
    SHADER_DEVICE_ADDRESS_USAGE,
    Buffer,
    allocate_buffer,
)
from quake2.client.renderer.vulkan.device import ComputeDevice, VulkanDeviceError


@dataclass(slots=True)
class AccelerationBuild:
    """One geometry build and its recording parameters."""

    handle: Any
    info: Any
    primitive_count: int
    geometry: Any  # Own the CFFI object referenced by info.pGeometries.


def record_builds(
    device: ComputeDevice,
    command: Any,
    builds: tuple[AccelerationBuild, ...],
) -> None:
    """Record independent builds together. The caller orders BLAS before TLAS."""
    vk = device.vk
    build = vk.vkGetDeviceProcAddr(device.handle, "vkCmdBuildAccelerationStructuresKHR")
    infos = vk.ffi.new(
        "VkAccelerationStructureBuildGeometryInfoKHR[]", [item.info for item in builds]
    )
    ranges = vk.ffi.new(
        "VkAccelerationStructureBuildRangeInfoKHR[]",
        [{"primitiveCount": item.primitive_count} for item in builds],
    )
    range_pointers = vk.ffi.new(
        "VkAccelerationStructureBuildRangeInfoKHR*[]",
        [vk.ffi.addressof(ranges, index) for index in range(len(builds))],
    )
    build(command, len(builds), infos, range_pointers)


def prepare_build(
    device: ComputeDevice,
    lifetime: ExitStack,
    geometry: Any,
    kind: int,
    primitive_count: int,
    *,
    allow_update: bool = False,
) -> AccelerationBuild:
    """Create storage and aligned scratch space for one acceleration structure."""
    vk = device.vk
    get_sizes = vk.vkGetDeviceProcAddr(
        device.handle,
        "vkGetAccelerationStructureBuildSizesKHR",
    )
    create = vk.vkGetDeviceProcAddr(device.handle, "vkCreateAccelerationStructureKHR")
    destroy = vk.vkGetDeviceProcAddr(device.handle, "vkDestroyAccelerationStructureKHR")
    info = vk.VkAccelerationStructureBuildGeometryInfoKHR(
        type=kind,
        mode=vk.VK_BUILD_ACCELERATION_STRUCTURE_MODE_BUILD_KHR,
        flags=(
            vk.VK_BUILD_ACCELERATION_STRUCTURE_ALLOW_UPDATE_BIT_KHR
            | vk.VK_BUILD_ACCELERATION_STRUCTURE_PREFER_FAST_BUILD_BIT_KHR
            if allow_update
            else 0
        ),
        geometryCount=1,
        pGeometries=vk.ffi.addressof(geometry),
    )
    sizes = vk.VkAccelerationStructureBuildSizesInfoKHR()
    get_sizes(
        device.handle,
        vk.VK_ACCELERATION_STRUCTURE_BUILD_TYPE_DEVICE_KHR,
        vk.ffi.addressof(info),
        [primitive_count],
        vk.ffi.addressof(sizes),
    )
    backing = lifetime.enter_context(
        allocate_buffer(
            device,
            sizes.accelerationStructureSize,
            vk.VK_BUFFER_USAGE_ACCELERATION_STRUCTURE_STORAGE_BIT_KHR
            | SHADER_DEVICE_ADDRESS_USAGE,
        )
    )
    handle = create(
        device.handle,
        vk.VkAccelerationStructureCreateInfoKHR(
            buffer=backing.handle,
            size=sizes.accelerationStructureSize,
            type=kind,
        ),
        None,
    )
    lifetime.callback(destroy, device.handle, handle, None)

    acceleration_properties = vk.VkPhysicalDeviceAccelerationStructurePropertiesKHR()
    properties = vk.VkPhysicalDeviceProperties2(pNext=vk.ffi.addressof(acceleration_properties))
    vk.vkGetPhysicalDeviceProperties2(device.physical, vk.ffi.addressof(properties))
    alignment = acceleration_properties.minAccelerationStructureScratchOffsetAlignment
    scratch = lifetime.enter_context(
        allocate_buffer(
            device,
            max(sizes.buildScratchSize, sizes.updateScratchSize) + alignment - 1,
            vk.VK_BUFFER_USAGE_STORAGE_BUFFER_BIT | SHADER_DEVICE_ADDRESS_USAGE,
        )
    )
    address = scratch.address()
    info.dstAccelerationStructure = handle
    info.scratchData.deviceAddress = (address + alignment - 1) & -alignment
    return AccelerationBuild(handle, info, primitive_count, geometry)


def acceleration_address(device: ComputeDevice, handle: Any) -> int:
    """Get the address to store in a top-level instance."""
    vk = device.vk
    name = "vkGetAccelerationStructureDeviceAddressKHR"
    pointer = vk.lib.vkGetDeviceProcAddr(device.handle, name.encode("ascii"))
    if pointer == vk.ffi.NULL:
        raise VulkanDeviceError(f"Vulkan device did not provide {name}")
    # The binding's wrapper discards the returned VkDeviceAddress.
    get_address = vk.ffi.cast(f"PFN_{name}", pointer)
    info = vk.VkAccelerationStructureDeviceAddressInfoKHR(accelerationStructure=handle)
    return int(get_address(device.handle, vk.ffi.addressof(info)))


def prepare_triangle_buffer(
    device: ComputeDevice,
    lifetime: ExitStack,
    vertices: bytes,
    indices: bytes,
    *,
    allow_update: bool = False,
) -> tuple[Buffer, AccelerationBuild]:
    """Upload an indexed mesh and prepare its bottom-level build."""
    vk = device.vk
    usage = (
        vk.VK_BUFFER_USAGE_ACCELERATION_STRUCTURE_BUILD_INPUT_READ_ONLY_BIT_KHR
        | SHADER_DEVICE_ADDRESS_USAGE
    )
    vertex_buffer = lifetime.enter_context(
        allocate_buffer(device, len(vertices) + len(indices), usage, host_visible=True),
    )
    with vertex_buffer.mapped() as mapped:
        mapped[:] = vertices + indices
    address = vertex_buffer.address()

    triangles = vk.VkAccelerationStructureGeometryTrianglesDataKHR(
        vertexFormat=vk.VK_FORMAT_R32G32B32_SFLOAT,
        vertexData=vk.VkDeviceOrHostAddressConstKHR(deviceAddress=address),
        vertexStride=12,
        maxVertex=len(vertices) // 12 - 1,
        indexType=vk.VK_INDEX_TYPE_UINT32,
        indexData=vk.VkDeviceOrHostAddressConstKHR(deviceAddress=address + len(vertices)),
    )
    geometry = vk.VkAccelerationStructureGeometryKHR(
        geometryType=vk.VK_GEOMETRY_TYPE_TRIANGLES_KHR,
        geometry=vk.VkAccelerationStructureGeometryDataKHR(triangles=triangles),
        flags=vk.VK_GEOMETRY_OPAQUE_BIT_KHR,
    )
    return vertex_buffer, prepare_build(
        device,
        lifetime,
        geometry,
        vk.VK_ACCELERATION_STRUCTURE_TYPE_BOTTOM_LEVEL_KHR,
        len(indices) // 12,
        allow_update=allow_update,
    )


def prepare_box_buffer(
    device: ComputeDevice,
    lifetime: ExitStack,
    capacity: int,
) -> tuple[Buffer, AccelerationBuild]:
    """A host-visible buffer for up to capacity boxes (VkAabbPositionsKHR:
    six floats, the minimum then the maximum) and the bottom-level build of
    them, for primitives a shader tests itself (procedural geometry)."""
    vk = device.vk
    usage = (
        vk.VK_BUFFER_USAGE_ACCELERATION_STRUCTURE_BUILD_INPUT_READ_ONLY_BIT_KHR
        | SHADER_DEVICE_ADDRESS_USAGE
    )
    box_buffer = lifetime.enter_context(
        allocate_buffer(device, capacity * 24, usage, host_visible=True),
    )
    boxes = vk.VkAccelerationStructureGeometryAabbsDataKHR(
        data=vk.VkDeviceOrHostAddressConstKHR(deviceAddress=box_buffer.address()),
        stride=24,
    )
    geometry = vk.VkAccelerationStructureGeometryKHR(
        geometryType=vk.VK_GEOMETRY_TYPE_AABBS_KHR,
        geometry=vk.VkAccelerationStructureGeometryDataKHR(aabbs=boxes),
    )
    return box_buffer, prepare_build(
        device,
        lifetime,
        geometry,
        vk.VK_ACCELERATION_STRUCTURE_TYPE_BOTTOM_LEVEL_KHR,
        capacity,
    )


def prepare_triangle_geometry(
    device: ComputeDevice,
    lifetime: ExitStack,
    vertices: bytes,
    indices: bytes,
) -> AccelerationBuild:
    """Prepare immutable triangle geometry."""
    return prepare_triangle_buffer(device, lifetime, vertices, indices)[1]


class InstanceFlags(IntFlag):
    """Vulkan's VkGeometryInstanceFlagBitsKHR for how an instance's triangles
    face. The world tracer culls back faces on the camera's, reflected,
    refracted and bounce rays, as Q2RTX's; these keep an instance seen from
    both sides, or take its anticlockwise triangles for its front.

    The vulkan module's VK_GEOMETRY_INSTANCE_TRIANGLE_FRONT_COUNTERCLOCKWISE_
    BIT_KHR is wrong (8, which is FORCE_NO_OPAQUE); the spec's is FLIP_FACING's
    2."""

    CULL_DISABLE = 0x1
    FRONT_COUNTERCLOCKWISE = 0x2


@dataclass(slots=True)
class TriangleInstance:
    """One rigid transform and its index into the shader surface table."""

    address: int
    surface_offset: int
    transform: list[list[float]]
    visibility_mask: int = 0x03
    # The instance's shader binding table offset, which ray queries don't
    # use: world.comp reads it as the instance's flags (see INSTANCE_WEAPON).
    flags: int = 0
    # Vulkan's instance flags (InstanceFlags): how its triangles face.
    facing: int = 0


def instance_data(device: ComputeDevice, instance: TriangleInstance) -> bytes:
    """Pack the Vulkan instance, including its 24-bit custom index."""
    vk = device.vk
    packed = vk.VkAccelerationStructureInstanceKHR(
        transform=vk.VkTransformMatrixKHR(matrix=instance.transform),
        mask=instance.visibility_mask,
        instanceCustomIndex=instance.surface_offset,
        instanceShaderBindingTableRecordOffset=instance.flags,
        flags=instance.facing,
        accelerationStructureReference=instance.address,
    )
    return bytes(vk.ffi.buffer(vk.ffi.addressof(packed)))


def prepare_instance_buffer(
    device: ComputeDevice,
    lifetime: ExitStack,
    capacity: int,
) -> tuple[Buffer, AccelerationBuild]:
    """Allocate a top-level build sized for up to capacity instances."""
    vk = device.vk
    usage = (
        vk.VK_BUFFER_USAGE_ACCELERATION_STRUCTURE_BUILD_INPUT_READ_ONLY_BIT_KHR
        | SHADER_DEVICE_ADDRESS_USAGE
    )
    instance_buffer = lifetime.enter_context(
        allocate_buffer(
            device,
            capacity * vk.ffi.sizeof("VkAccelerationStructureInstanceKHR"),
            usage,
            host_visible=True,
        )
    )
    instances = vk.VkAccelerationStructureGeometryInstancesDataKHR(
        data=vk.VkDeviceOrHostAddressConstKHR(deviceAddress=instance_buffer.address()),
    )
    top_geometry = vk.VkAccelerationStructureGeometryKHR(
        geometryType=vk.VK_GEOMETRY_TYPE_INSTANCES_KHR,
        geometry=vk.VkAccelerationStructureGeometryDataKHR(instances=instances),
    )
    top = prepare_build(
        device,
        lifetime,
        top_geometry,
        vk.VK_ACCELERATION_STRUCTURE_TYPE_TOP_LEVEL_KHR,
        capacity,
    )
    return instance_buffer, top


def prepare_triangle_scene(
    device: ComputeDevice,
    lifetime: ExitStack,
    vertices: bytes,
    indices: bytes,
) -> tuple[tuple[AccelerationBuild, ...], AccelerationBuild]:
    """Prepare a single-mesh scene for the triangle diagnostic."""
    bottom = prepare_triangle_geometry(device, lifetime, vertices, indices)
    buffer, top = prepare_instance_buffer(device, lifetime, 1)
    identity = [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0]]
    with buffer.mapped() as mapped:
        mapped[:] = instance_data(
            device,
            TriangleInstance(
                acceleration_address(device, bottom.handle),
                0,
                identity,
            ),
        )
    return (bottom,), top
