"""Allocate and record Vulkan acceleration-structure builds."""

from contextlib import ExitStack
from dataclasses import dataclass
from typing import Any

from quake2.client.renderer.vulkan.buffer import SHADER_DEVICE_ADDRESS_USAGE, allocate_buffer
from quake2.client.renderer.vulkan.device import ComputeDevice, VulkanDeviceError


@dataclass(slots=True)
class AccelerationBuild:
    """One geometry build and its recording parameters."""

    handle: Any
    info: Any
    primitive_count: int
    geometry: Any  # Own the CFFI object referenced by info.pGeometries.

    def record(self, device: ComputeDevice, command: Any) -> None:
        vk = device.vk
        build = vk.vkGetDeviceProcAddr(device.handle, "vkCmdBuildAccelerationStructuresKHR")
        build_range = vk.VkAccelerationStructureBuildRangeInfoKHR(
            primitiveCount=self.primitive_count,
        )
        ranges = vk.ffi.new(
            "VkAccelerationStructureBuildRangeInfoKHR*[]", [vk.ffi.addressof(build_range)]
        )
        build(command, 1, vk.ffi.addressof(self.info), ranges)


def prepare_build(
    device: ComputeDevice,
    lifetime: ExitStack,
    geometry: Any,
    kind: int,
    primitive_count: int,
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
            sizes.buildScratchSize + alignment - 1,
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


def prepare_triangle_scene(
    device: ComputeDevice,
    lifetime: ExitStack,
    vertices: bytes,
    indices: bytes,
) -> tuple[AccelerationBuild, AccelerationBuild]:
    """Upload one indexed mesh and prepare its bottom and top level builds."""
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
    bottom = prepare_build(
        device,
        lifetime,
        geometry,
        vk.VK_ACCELERATION_STRUCTURE_TYPE_BOTTOM_LEVEL_KHR,
        len(indices) // 12,
    )
    instance = vk.VkAccelerationStructureInstanceKHR(
        transform=vk.VkTransformMatrixKHR(
            matrix=[
                [1.0, 0.0, 0.0, 0.0],
                [0.0, 1.0, 0.0, 0.0],
                [0.0, 0.0, 1.0, 0.0],
            ]
        ),
        mask=0xFF,
        accelerationStructureReference=acceleration_address(device, bottom.handle),
    )
    instance_data = bytes(vk.ffi.buffer(vk.ffi.addressof(instance)))
    instance_buffer = lifetime.enter_context(
        allocate_buffer(device, len(instance_data), usage, host_visible=True),
    )
    with instance_buffer.mapped() as mapped:
        mapped[:] = instance_data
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
        1,
    )
    return bottom, top
