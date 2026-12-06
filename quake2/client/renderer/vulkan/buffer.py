"""Vulkan buffer allocation and host transfers for the compute device."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from quake2.client.renderer.vulkan.device import ComputeDevice, VulkanDeviceError

# The vulkan binding omits these core aliases (its KHR aliases are None).
SHADER_DEVICE_ADDRESS_USAGE = 0x00020000
DEVICE_ADDRESS_ALLOCATION = 0x00000002


@dataclass(slots=True)
class Buffer:
    """A bound buffer and its dedicated memory allocation."""

    device: ComputeDevice
    handle: Any
    memory: Any
    size: int

    def address(self) -> int:
        """Get the address of a buffer allocated for device address access."""
        vk = self.device.vk
        info = vk.VkBufferDeviceAddressInfo(buffer=self.handle)
        # The binding's convenience wrapper returns the input structure here.
        return int(vk.lib.vkGetBufferDeviceAddress(self.device.handle, vk.ffi.addressof(info)))

    @contextmanager
    def mapped(self) -> Iterator[Any]:
        """Access a host-visible, coherent allocation."""
        vk = self.device.vk
        view = vk.vkMapMemory(self.device.handle, self.memory, 0, self.size, 0)
        try:
            yield view
        finally:
            vk.vkUnmapMemory(self.device.handle, self.memory)


@contextmanager
def allocate_buffer(
    device: ComputeDevice,
    size: int,
    usage: int,
    *,
    host_visible: bool = False,
) -> Iterator[Buffer]:
    """Allocate and bind memory with the properties required by the caller."""
    vk = device.vk
    handle = vk.vkCreateBuffer(
        device.handle,
        vk.VkBufferCreateInfo(size=size, usage=usage, sharingMode=vk.VK_SHARING_MODE_EXCLUSIVE),
        None,
    )
    memory = vk.ffi.NULL
    try:
        requirements = vk.vkGetBufferMemoryRequirements(device.handle, handle)
        properties = vk.vkGetPhysicalDeviceMemoryProperties(device.physical)
        required = (
            vk.VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | vk.VK_MEMORY_PROPERTY_HOST_COHERENT_BIT
            if host_visible
            else vk.VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT
        )
        memory_type = next(
            (
                index
                for index in range(properties.memoryTypeCount)
                if requirements.memoryTypeBits & (1 << index)
                and properties.memoryTypes[index].propertyFlags & required == required
            ),
            None,
        )
        if memory_type is None:
            raise VulkanDeviceError(f"No compatible Vulkan memory type for flags {required:#x}")
        flags = (
            vk.VkMemoryAllocateFlagsInfo(flags=DEVICE_ADDRESS_ALLOCATION)
            if usage & SHADER_DEVICE_ADDRESS_USAGE
            else None
        )
        allocation = vk.VkMemoryAllocateInfo(
            pNext=vk.ffi.addressof(flags) if flags is not None else None,
            allocationSize=requirements.size,
            memoryTypeIndex=memory_type,
        )
        memory = vk.vkAllocateMemory(device.handle, allocation, None)
        vk.vkBindBufferMemory(device.handle, handle, memory, 0)
        yield Buffer(device, handle, memory, size)
    finally:
        vk.vkDestroyBuffer(device.handle, handle, None)
        if memory != vk.ffi.NULL:
            vk.vkFreeMemory(device.handle, memory, None)
