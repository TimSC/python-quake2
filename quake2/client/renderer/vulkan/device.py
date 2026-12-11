"""Own the Vulkan ray-query device: windowless for the preview and the tools,
or presenting to the game window for the native renderer."""

import sys
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from importlib import import_module
from typing import TYPE_CHECKING, Any

from quake2.client.renderer.vulkan.probe import RAY_QUERY_EXTENSIONS

if TYPE_CHECKING:
    from quake2.platform.windowing import Window

SURFACE_EXTENSION = "VK_KHR_surface"
SWAPCHAIN_EXTENSION = "VK_KHR_swapchain"


@dataclass(slots=True, frozen=True)
class SurfaceFactory:
    """The instance extension and constructor for a native window surface."""

    extension: str
    create: Callable[[Any, Any], Any]


class VulkanDeviceError(RuntimeError):
    """No usable Vulkan ray-query device or binding is available."""


@dataclass(slots=True)
class ComputeDevice:
    """Resources associated with one queue (compute, and for a window also
    graphics and present)."""

    vk: Any
    physical: Any
    handle: Any
    queue: Any
    command_pool: Any
    instance: Any = None
    surface: Any = None  # the window's, when the device presents
    queue_family: int = 0

    # Work submitted without waiting for it (commands(wait=False), and the
    # native renderer's present): the command buffers to free once it is
    # done, an empty list for one freed elsewhere
    pending: list[list[Any]] = field(default_factory=list)

    def finish(self) -> None:
        """Wait for the work submitted without waiting, and free its command
        buffers: before the host writes or frees what that work may use."""
        if not self.pending:
            return
        vk = self.vk
        vk.vkQueueWaitIdle(self.queue)
        for buffers in self.pending:
            if buffers:
                vk.vkFreeCommandBuffers(self.handle, self.command_pool, len(buffers), buffers)
        self.pending.clear()

    @contextmanager
    def commands(self, wait: bool = True) -> Iterator[Any]:
        """Record and submit work, after the work still pending. With wait,
        it is done when this returns; without, it is pending until finish()
        (which must come before the host touches what it uses)."""
        self.finish()
        vk = self.vk
        allocation = vk.VkCommandBufferAllocateInfo(
            commandPool=self.command_pool,
            level=vk.VK_COMMAND_BUFFER_LEVEL_PRIMARY,
            commandBufferCount=1,
        )
        buffers = vk.vkAllocateCommandBuffers(self.handle, allocation)
        submitted = False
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
            submitted = True
            if wait:
                vk.vkQueueWaitIdle(self.queue)
        finally:
            if submitted and not wait:
                self.pending.append(buffers)
            else:
                vk.vkFreeCommandBuffers(self.handle, self.command_pool, 1, buffers)

    def instance_function(self, name: str) -> Any:
        """An instance-level extension function (the surface's)."""
        return self.vk.vkGetInstanceProcAddr(self.instance, name)

    def device_function(self, name: str) -> Any:
        """A device-level extension function (the swapchain's)."""
        return self.vk.vkGetDeviceProcAddr(self.handle, name)

    def replace_surface(self, surface_factory: SurfaceFactory) -> None:
        """Present to a new window (the old one's swapchain is gone): pyglet
        makes the window again for fullscreen changes."""
        destroy = self.instance_function("vkDestroySurfaceKHR")
        if self.surface is not None:
            destroy(self.instance, self.surface, None)
            self.surface = None
        surface = surface_factory.create(self.vk, self.instance)
        supports = self.instance_function("vkGetPhysicalDeviceSurfaceSupportKHR")
        if not supports(self.physical, self.queue_family, surface):
            destroy(self.instance, surface, None)
            raise VulkanDeviceError("The Vulkan device cannot present to the new window")
        self.surface = surface


def window_surface_factory(window: "Window") -> SurfaceFactory:
    """Capture the handles of the current native drawable."""
    if sys.platform == "win32":
        module, view = window.win32_handles()

        def create_win32(vk: Any, instance: Any) -> Any:
            create_surface = vk.vkGetInstanceProcAddr(instance, "vkCreateWin32SurfaceKHR")
            info = vk.VkWin32SurfaceCreateInfoKHR(
                hinstance=vk.ffi.cast("HINSTANCE", module), hwnd=vk.ffi.cast("HWND", view),
            )
            return create_surface(instance, info, None)

        return SurfaceFactory("VK_KHR_win32_surface", create_win32)

    display, view = window.xlib_handles()

    def create_xlib(vk: Any, instance: Any) -> Any:
        create_surface = vk.vkGetInstanceProcAddr(instance, "vkCreateXlibSurfaceKHR")
        info = vk.VkXlibSurfaceCreateInfoKHR(dpy=vk.ffi.cast("Display *", display), window=view)
        return create_surface(instance, info, None)

    return SurfaceFactory("VK_KHR_xlib_surface", create_xlib)


def _queue_family(vk: Any, physical: Any, instance: Any, surface: Any) -> int | None:
    """A family with compute (and graphics and present, for a surface)."""
    supports = (
        vk.vkGetInstanceProcAddr(instance, "vkGetPhysicalDeviceSurfaceSupportKHR")
        if surface is not None
        else None
    )
    for number, family in enumerate(vk.vkGetPhysicalDeviceQueueFamilyProperties(physical)):
        if not family.queueCount or not family.queueFlags & vk.VK_QUEUE_COMPUTE_BIT:
            continue
        if supports is not None and not (
            family.queueFlags & vk.VK_QUEUE_GRAPHICS_BIT and supports(physical, number, surface)
        ):
            continue
        return number
    return None


@contextmanager
def open_compute_device(
    surface_factory: SurfaceFactory | None = None,
) -> Iterator[ComputeDevice]:
    """Enable ray queries on a Vulkan 1.2 device with a compute queue; with a
    surface factory, the queue also draws and presents to its surface."""
    try:
        vk = import_module("vulkan")
    except (ImportError, OSError) as error:
        raise VulkanDeviceError(f"Could not load the optional Vulkan binding: {error}") from error

    with vulkan_errors(vk), ExitStack() as lifetime:
        api_version = vk.VK_MAKE_VERSION(1, 2, 0)
        app = vk.VkApplicationInfo(pApplicationName="Quake II", apiVersion=api_version)
        instance_extensions = (
            [SURFACE_EXTENSION, surface_factory.extension] if surface_factory else []
        )
        instance = vk.vkCreateInstance(
            vk.VkInstanceCreateInfo(
                pApplicationInfo=app,
                ppEnabledExtensionNames=instance_extensions,
            ),
            None,
        )
        lifetime.callback(vk.vkDestroyInstance, instance, None)
        surface = None
        # the device's surface, which replace_surface may change
        opened: list[ComputeDevice] = []
        if surface_factory is not None:
            surface = surface_factory.create(vk, instance)
            destroy_surface = vk.vkGetInstanceProcAddr(instance, "vkDestroySurfaceKHR")

            def destroy() -> None:
                current = opened[0].surface if opened else surface
                if current is not None:
                    destroy_surface(instance, current, None)

            lifetime.callback(destroy)
        device_extensions = set(RAY_QUERY_EXTENSIONS)
        if surface is not None:
            device_extensions.add(SWAPCHAIN_EXTENSION)
        for physical in vk.vkEnumeratePhysicalDevices(instance):
            if vk.vkGetPhysicalDeviceProperties(physical).apiVersion < api_version:
                continue
            extensions = {
                extension.extensionName
                for extension in vk.vkEnumerateDeviceExtensionProperties(physical, None)
            }
            if not device_extensions <= extensions:
                continue
            index = _queue_family(vk, physical, instance, surface)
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
                ppEnabledExtensionNames=sorted(device_extensions),
            )
            device = vk.vkCreateDevice(physical, create, None)
            lifetime.callback(vk.vkDestroyDevice, device, None)
            queue = vk.vkGetDeviceQueue(device, index, 0)
            pool = vk.vkCreateCommandPool(
                device,
                vk.VkCommandPoolCreateInfo(
                    flags=vk.VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT,
                    queueFamilyIndex=index,
                ),
                None,
            )
            lifetime.callback(vk.vkDestroyCommandPool, device, pool, None)
            # Nothing may still run on the device when its objects are destroyed.
            lifetime.callback(vk.vkDeviceWaitIdle, device)
            opened.append(
                ComputeDevice(vk, physical, device, queue, pool, instance, surface, index),
            )
            yield opened[0]
            return

        raise VulkanDeviceError(
            "No Vulkan 1.2 device supports the required ray-query features"
            + (" and presents to the window" if surface is not None else "")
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
