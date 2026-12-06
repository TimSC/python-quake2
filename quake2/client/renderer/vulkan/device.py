"""Own a windowless Vulkan compute device for the ray-query renderer."""

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from importlib import import_module
from typing import Any

from quake2.client.renderer.vulkan.probe import RAY_QUERY_EXTENSIONS


class VulkanDeviceError(RuntimeError):
    """No usable Vulkan ray-query device or binding is available."""


@dataclass(slots=True)
class ComputeDevice:
    """Resources associated with one compute queue."""

    vk: Any
    physical: Any
    handle: Any
    queue: Any
    command_pool: Any

    @contextmanager
    def commands(self) -> Iterator[Any]:
        """Record and submit work, keeping its resources alive until completion."""
        vk = self.vk
        allocation = vk.VkCommandBufferAllocateInfo(
            commandPool=self.command_pool,
            level=vk.VK_COMMAND_BUFFER_LEVEL_PRIMARY,
            commandBufferCount=1,
        )
        buffers = vk.vkAllocateCommandBuffers(self.handle, allocation)
        try:
            command = buffers[0]
            begin = vk.VkCommandBufferBeginInfo(
                flags=vk.VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT,
            )
            vk.vkBeginCommandBuffer(command, begin)
            yield command
            vk.vkEndCommandBuffer(command)
            submit = vk.VkSubmitInfo(commandBufferCount=1, pCommandBuffers=buffers)
            vk.vkQueueSubmit(self.queue, 1, [submit], vk.ffi.NULL)
            vk.vkQueueWaitIdle(self.queue)
        finally:
            vk.vkFreeCommandBuffers(self.handle, self.command_pool, 1, buffers)


@contextmanager
def open_compute_device() -> Iterator[ComputeDevice]:
    """Enable ray queries on a Vulkan 1.2 device with a compute queue."""
    try:
        vk = import_module("vulkan")
    except (ImportError, OSError) as error:
        raise VulkanDeviceError(f"Could not load the optional Vulkan binding: {error}") from error

    with vulkan_errors(vk), ExitStack() as lifetime:
        api_version = vk.VK_MAKE_VERSION(1, 2, 0)
        app = vk.VkApplicationInfo(pApplicationName="Quake II", apiVersion=api_version)
        instance = vk.vkCreateInstance(vk.VkInstanceCreateInfo(pApplicationInfo=app), None)
        lifetime.callback(vk.vkDestroyInstance, instance, None)
        for physical in vk.vkEnumeratePhysicalDevices(instance):
            if vk.vkGetPhysicalDeviceProperties(physical).apiVersion < api_version:
                continue
            extensions = {
                extension.extensionName
                for extension in vk.vkEnumerateDeviceExtensionProperties(physical, None)
            }
            if not RAY_QUERY_EXTENSIONS <= extensions:
                continue
            index = next(
                (
                    number
                    for number, family in enumerate(
                        vk.vkGetPhysicalDeviceQueueFamilyProperties(physical),
                    )
                    if family.queueCount and family.queueFlags & vk.VK_QUEUE_COMPUTE_BIT
                ),
                None,
            )
            if index is None:
                continue
            ray_query = vk.VkPhysicalDeviceRayQueryFeaturesKHR()
            acceleration = vk.VkPhysicalDeviceAccelerationStructureFeaturesKHR(
                pNext=vk.ffi.addressof(ray_query),
            )
            address = vk.VkPhysicalDeviceBufferDeviceAddressFeatures(
                pNext=vk.ffi.addressof(acceleration),
            )
            features = vk.VkPhysicalDeviceFeatures2(pNext=vk.ffi.addressof(address))
            vk.vkGetPhysicalDeviceFeatures2(physical, vk.ffi.addressof(features))
            if not (
                ray_query.rayQuery
                and acceleration.accelerationStructure
                and address.bufferDeviceAddress
            ):
                continue

            # Enable only the three features requested by the tracing path.
            ray_query = vk.VkPhysicalDeviceRayQueryFeaturesKHR(rayQuery=True)
            acceleration = vk.VkPhysicalDeviceAccelerationStructureFeaturesKHR(
                pNext=vk.ffi.addressof(ray_query),
                accelerationStructure=True,
            )
            address = vk.VkPhysicalDeviceBufferDeviceAddressFeatures(
                pNext=vk.ffi.addressof(acceleration),
                bufferDeviceAddress=True,
            )
            queue_info = vk.VkDeviceQueueCreateInfo(queueFamilyIndex=index, pQueuePriorities=[1.0])
            create = vk.VkDeviceCreateInfo(
                pNext=vk.ffi.addressof(address),
                pQueueCreateInfos=[queue_info],
                ppEnabledExtensionNames=sorted(RAY_QUERY_EXTENSIONS),
            )
            device = vk.vkCreateDevice(physical, create, None)
            lifetime.callback(vk.vkDestroyDevice, device, None)
            queue = vk.vkGetDeviceQueue(device, index, 0)
            pool = vk.vkCreateCommandPool(
                device,
                vk.VkCommandPoolCreateInfo(queueFamilyIndex=index),
                None,
            )
            lifetime.callback(vk.vkDestroyCommandPool, device, pool, None)
            yield ComputeDevice(vk, physical, device, queue, pool)
            return

        raise VulkanDeviceError(
            "No Vulkan 1.2 compute device supports the required ray-query features"
        )


@contextmanager
def vulkan_errors(vk: Any) -> Iterator[None]:
    """Report binding failures as renderer errors with the Vulkan result name."""
    try:
        yield
    except (
        vk.VkError,
        vk.VkException,
        vk.ProcedureNotFoundError,
        vk.ExtensionNotSupportedError,
    ) as error:
        raise VulkanDeviceError(type(error).__name__) from error
