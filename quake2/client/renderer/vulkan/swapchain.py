"""The window's swapchain: its images, the render pass the frame draws in,
and acquiring and presenting them."""

from contextlib import ExitStack
from typing import Any

from quake2.client.renderer.vulkan.device import ComputeDevice, VulkanDeviceError
from quake2.client.renderer.vulkan.textures import device_local_image

# VK_FORMAT_B8G8R8A8_UNORM and R8G8B8A8_UNORM: the shaders apply the gamma,
# as GL's renderers do, so the swapchain stores what they write
UNORM_FORMATS = (44, 37)
# the raster drawing's depth: the traced view's is filled in, then tested
DEPTH_FORMAT = 126  # VK_FORMAT_D32_SFLOAT
TIMEOUT = 2**63 - 1


class SwapchainOutOfDateError(Exception):
    """The surface changed (resized, or lost): make the swapchain again."""


def choose_present_mode(vk: Any, modes: list[int], vsync: bool) -> int:
    """FIFO with vsync (always there); else the first of immediate and mailbox."""
    if not vsync:
        for mode in (vk.VK_PRESENT_MODE_IMMEDIATE_KHR, vk.VK_PRESENT_MODE_MAILBOX_KHR):
            if mode in modes:
                return mode
    return vk.VK_PRESENT_MODE_FIFO_KHR


def choose_extent(capabilities: Any, width: int, height: int) -> tuple[int, int]:
    """The surface's size, or the window's within the surface's limits."""
    current = capabilities.currentExtent
    if current.width != 0xFFFFFFFF:
        return current.width, current.height
    low, high = capabilities.minImageExtent, capabilities.maxImageExtent
    return (max(low.width, min(high.width, width)), max(low.height, min(high.height, height)))


class Swapchain:
    """The swapchain of the device's surface, made again on resize."""

    def __init__(self, device: ComputeDevice, width: int, height: int, vsync: bool) -> None:
        self.device = device
        self.vsync = vsync
        self.resources = ExitStack()
        self.handle: Any = None
        self.images: list[Any] = []
        self.framebuffers: list[Any] = []
        self.extent = (0, 0)
        vk = device.vk
        self._capabilities = device.instance_function("vkGetPhysicalDeviceSurfaceCapabilitiesKHR")
        self._formats = device.instance_function("vkGetPhysicalDeviceSurfaceFormatsKHR")
        self._modes = device.instance_function("vkGetPhysicalDeviceSurfacePresentModesKHR")
        self._create = device.device_function("vkCreateSwapchainKHR")
        self._destroy = device.device_function("vkDestroySwapchainKHR")
        self._get_images = device.device_function("vkGetSwapchainImagesKHR")
        self._acquire = device.device_function("vkAcquireNextImageKHR")
        self._present = device.device_function("vkQueuePresentKHR")
        formats = self._formats(device.physical, device.surface)
        chosen = next((f for f in formats if f.format in UNORM_FORMATS), None)
        if chosen is None:
            raise VulkanDeviceError("The window surface has no 8-bit UNORM format")
        self.format, self.color_space = chosen.format, chosen.colorSpace
        self.render_pass = self._make_render_pass()
        self.lifetime = ExitStack()
        self.lifetime.callback(vk.vkDestroyRenderPass, device.handle, self.render_pass, None)
        self.offscreen_pass = self._make_render_pass(sampled=True)
        self.lifetime.callback(vk.vkDestroyRenderPass, device.handle, self.offscreen_pass, None)
        self.lifetime.callback(self._release)
        self.create(width, height)

    def _make_render_pass(self, sampled: bool = False) -> Any:
        """A colour attachment, cleared to black and presented after, and a
        depth attachment cleared to the far plane. With sampled, the colour is
        read by a later fragment shader instead (the off-screen view): the
        two passes are compatible, so the pipelines draw in both."""
        vk = self.device.vk
        attachment = vk.VkAttachmentDescription(
            format=self.format,
            samples=vk.VK_SAMPLE_COUNT_1_BIT,
            loadOp=vk.VK_ATTACHMENT_LOAD_OP_CLEAR,
            storeOp=vk.VK_ATTACHMENT_STORE_OP_STORE,
            stencilLoadOp=vk.VK_ATTACHMENT_LOAD_OP_DONT_CARE,
            stencilStoreOp=vk.VK_ATTACHMENT_STORE_OP_DONT_CARE,
            initialLayout=vk.VK_IMAGE_LAYOUT_UNDEFINED,
            finalLayout=(vk.VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL if sampled
                         else vk.VK_IMAGE_LAYOUT_PRESENT_SRC_KHR),
        )
        depth = vk.VkAttachmentDescription(
            format=DEPTH_FORMAT,
            samples=vk.VK_SAMPLE_COUNT_1_BIT,
            loadOp=vk.VK_ATTACHMENT_LOAD_OP_CLEAR,
            storeOp=vk.VK_ATTACHMENT_STORE_OP_DONT_CARE,
            stencilLoadOp=vk.VK_ATTACHMENT_LOAD_OP_DONT_CARE,
            stencilStoreOp=vk.VK_ATTACHMENT_STORE_OP_DONT_CARE,
            initialLayout=vk.VK_IMAGE_LAYOUT_UNDEFINED,
            finalLayout=vk.VK_IMAGE_LAYOUT_DEPTH_STENCIL_ATTACHMENT_OPTIMAL,
        )
        reference = vk.VkAttachmentReference(
            attachment=0, layout=vk.VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,
        )
        depth_reference = vk.VkAttachmentReference(
            attachment=1, layout=vk.VK_IMAGE_LAYOUT_DEPTH_STENCIL_ATTACHMENT_OPTIMAL,
        )
        subpass = vk.VkSubpassDescription(
            pipelineBindPoint=vk.VK_PIPELINE_BIND_POINT_GRAPHICS,
            pColorAttachments=[reference],
            pDepthStencilAttachment=depth_reference,
        )
        # the image is written after the acquire semaphore's wait (at this
        # stage), and after the last frame's reads of it; the depth image after
        # the last frame's tests. The off-screen view's colour is read after
        # it's drawn. (Both passes have both: compatible passes' dependencies
        # are the same.)
        tests = (vk.VK_PIPELINE_STAGE_EARLY_FRAGMENT_TESTS_BIT
                 | vk.VK_PIPELINE_STAGE_LATE_FRAGMENT_TESTS_BIT)
        color_output = vk.VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT
        fragment = vk.VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT
        dependencies = [
            vk.VkSubpassDependency(
                srcSubpass=vk.VK_SUBPASS_EXTERNAL,
                dstSubpass=0,
                srcStageMask=color_output | tests | fragment,
                dstStageMask=color_output | tests,
                srcAccessMask=vk.VK_ACCESS_DEPTH_STENCIL_ATTACHMENT_WRITE_BIT,
                dstAccessMask=(vk.VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT
                               | vk.VK_ACCESS_DEPTH_STENCIL_ATTACHMENT_READ_BIT
                               | vk.VK_ACCESS_DEPTH_STENCIL_ATTACHMENT_WRITE_BIT),
            ),
            vk.VkSubpassDependency(
                srcSubpass=0,
                dstSubpass=vk.VK_SUBPASS_EXTERNAL,
                srcStageMask=color_output,
                dstStageMask=fragment,
                srcAccessMask=vk.VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT,
                dstAccessMask=vk.VK_ACCESS_SHADER_READ_BIT,
            ),
        ]
        return vk.vkCreateRenderPass(
            self.device.handle,
            vk.VkRenderPassCreateInfo(
                pAttachments=[attachment, depth], pSubpasses=[subpass],
                pDependencies=dependencies,
            ),
            None,
        )

    def create(self, width: int, height: int) -> None:
        """(Re)make the swapchain at the window's size."""
        device = self.device
        vk = device.vk
        vk.vkDeviceWaitIdle(device.handle)
        capabilities = self._capabilities(device.physical, device.surface)
        extent = choose_extent(capabilities, width, height)
        if 0 in extent:
            raise SwapchainOutOfDateError("The window has no area (minimized)")
        count = capabilities.minImageCount + 1
        if capabilities.maxImageCount:
            count = min(count, capabilities.maxImageCount)
        mode = choose_present_mode(
            vk, list(self._modes(device.physical, device.surface)), self.vsync,
        )
        old = self.handle
        handle = self._create(
            device.handle,
            vk.VkSwapchainCreateInfoKHR(
                surface=device.surface,
                minImageCount=count,
                imageFormat=self.format,
                imageColorSpace=self.color_space,
                imageExtent=vk.VkExtent2D(width=extent[0], height=extent[1]),
                imageArrayLayers=1,
                imageUsage=(
                    vk.VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | vk.VK_IMAGE_USAGE_TRANSFER_SRC_BIT
                ),
                imageSharingMode=vk.VK_SHARING_MODE_EXCLUSIVE,
                preTransform=capabilities.currentTransform,
                compositeAlpha=vk.VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR,
                presentMode=mode,
                clipped=True,
                oldSwapchain=old if old is not None else vk.VK_NULL_HANDLE,
            ),
            None,
        )
        self._release()
        self.handle = handle
        self.extent = extent
        self.present_mode = mode
        self.images = list(self._get_images(device.handle, handle))
        resources = self.resources
        # one depth image for every framebuffer: one frame is drawn at a time
        _, depth_view = device_local_image(
            device, resources, extent[0], extent[1], DEPTH_FORMAT,
            vk.VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT, vk.VK_IMAGE_ASPECT_DEPTH_BIT,
        )
        for image in self.images:
            view = vk.vkCreateImageView(
                device.handle,
                vk.VkImageViewCreateInfo(
                    image=image,
                    viewType=vk.VK_IMAGE_VIEW_TYPE_2D,
                    format=self.format,
                    subresourceRange=vk.VkImageSubresourceRange(
                        aspectMask=vk.VK_IMAGE_ASPECT_COLOR_BIT, levelCount=1, layerCount=1,
                    ),
                ),
                None,
            )
            resources.callback(vk.vkDestroyImageView, device.handle, view, None)
            framebuffer = vk.vkCreateFramebuffer(
                device.handle,
                vk.VkFramebufferCreateInfo(
                    renderPass=self.render_pass,
                    pAttachments=[view, depth_view],
                    width=extent[0],
                    height=extent[1],
                    layers=1,
                ),
                None,
            )
            resources.callback(vk.vkDestroyFramebuffer, device.handle, framebuffer, None)
            self.framebuffers.append(framebuffer)
        # a semaphore for each image, signalled when its frame is drawn: the
        # present waits on it, and the image's next frame comes after that present
        self.rendered = []
        for _ in self.images:
            semaphore = vk.vkCreateSemaphore(device.handle, vk.VkSemaphoreCreateInfo(), None)
            resources.callback(vk.vkDestroySemaphore, device.handle, semaphore, None)
            self.rendered.append(semaphore)
        resources.callback(self._destroy, device.handle, handle, None)

    def _release(self) -> None:
        """The swapchain's objects (the old swapchain once replaced)."""
        self.resources.close()
        self.resources = ExitStack()
        self.handle = None
        self.images = []
        self.framebuffers = []

    def acquire(self, semaphore: Any) -> tuple[int, bool]:
        """The next image's index, and whether the swapchain should be made
        again after this frame (suboptimal); the semaphore is signalled when
        the image is free."""
        vk = self.device.vk
        index = vk.ffi.new("uint32_t *")
        # the binding raises for VK_SUBOPTIMAL_KHR, though the image is acquired
        try:
            self._acquire(self.device.handle, self.handle, TIMEOUT, semaphore,
                          vk.VK_NULL_HANDLE, index)
        except vk.VkSuboptimalKhr:
            return int(index[0]), True
        except (vk.VkErrorOutOfDateKhr, vk.VkErrorSurfaceLostKhr) as error:
            raise SwapchainOutOfDateError(type(error).__name__) from error
        return int(index[0]), False

    def present(self, index: int) -> bool:
        """Show the image once it's drawn; False if the swapchain needs remaking."""
        vk = self.device.vk
        try:
            self._present(
                self.device.queue,
                vk.VkPresentInfoKHR(
                    pWaitSemaphores=[self.rendered[index]],
                    pSwapchains=[self.handle],
                    pImageIndices=[index],
                ),
            )
        except (vk.VkSuboptimalKhr, vk.VkErrorOutOfDateKhr, vk.VkErrorSurfaceLostKhr):
            return False
        return True

    def close(self) -> None:
        vk = self.device.vk
        vk.vkDeviceWaitIdle(self.device.handle)
        self.lifetime.close()


class OffscreenTarget:
    """A colour and a depth image the size of the swapchain's, drawn in its
    off-screen pass and then sampled: the 3D view under water, which is
    warped as it is drawn in the frame (GL3's framebuffer object)."""

    def __init__(self, device: ComputeDevice, swapchain: Swapchain, sets: Any,
                 sampler: Any) -> None:
        vk = device.vk
        self.render_pass = swapchain.offscreen_pass
        self.extent = width, height = swapchain.extent
        self.resources = ExitStack()
        with self.resources as resources:
            _, view = device_local_image(
                device, resources, width, height, swapchain.format,
                vk.VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | vk.VK_IMAGE_USAGE_SAMPLED_BIT,
                vk.VK_IMAGE_ASPECT_COLOR_BIT,
            )
            _, depth_view = device_local_image(
                device, resources, width, height, DEPTH_FORMAT,
                vk.VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT, vk.VK_IMAGE_ASPECT_DEPTH_BIT,
            )
            self.framebuffer = vk.vkCreateFramebuffer(
                device.handle,
                vk.VkFramebufferCreateInfo(
                    renderPass=self.render_pass, pAttachments=[view, depth_view],
                    width=width, height=height, layers=1,
                ),
                None,
            )
            resources.callback(vk.vkDestroyFramebuffer, device.handle, self.framebuffer, None)
            # drawn as a texture is (draw2d.py binds its descriptor)
            self.descriptor = sets.allocate(view, sampler)
            resources.callback(sets.free, self.descriptor)
            self.resources = resources.pop_all()

    def close(self) -> None:
        self.resources.close()
