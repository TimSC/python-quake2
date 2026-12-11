"""Sampled RGBA textures for the 2D drawing: pics, the console's characters,
cinematic frames and the traced view. Each has its own descriptor set, which
the 2D pass binds for its quads, as GL binds a texture."""

from contextlib import ExitStack
from typing import Any

import numpy as np

from quake2.client.renderer.vulkan.buffer import Buffer, allocate_buffer
from quake2.client.renderer.vulkan.device import ComputeDevice

RGBA8 = 37  # VK_FORMAT_R8G8B8A8_UNORM
MAX_TEXTURES = 4096


class Samplers:
    """Linear and nearest filtering, clamped (the 2D drawing never repeats:
    tiles are drawn as one quad each); and for the mipmapped textures of the
    3D drawing, repeated, linear and nearest filtered between the nearest
    mipmap's texels (GL3's default gl_texturemode, GL_LINEAR_MIPMAP_NEAREST)."""

    def __init__(self, device: ComputeDevice, lifetime: ExitStack) -> None:
        vk = device.vk
        clamp, repeat = (vk.VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE,
                         vk.VK_SAMPLER_ADDRESS_MODE_REPEAT)
        self.linear, self.nearest, self.mipmapped, self.mipmapped_nearest = (
            vk.vkCreateSampler(
                device.handle,
                vk.VkSamplerCreateInfo(
                    magFilter=filtering,
                    minFilter=filtering,
                    mipmapMode=vk.VK_SAMPLER_MIPMAP_MODE_NEAREST,
                    addressModeU=address,
                    addressModeV=address,
                    addressModeW=address,
                    maxLod=vk.VK_LOD_CLAMP_NONE if address == repeat else 0.0,
                ),
                None,
            )
            for filtering, address in ((vk.VK_FILTER_LINEAR, clamp),
                                       (vk.VK_FILTER_NEAREST, clamp),
                                       (vk.VK_FILTER_LINEAR, repeat),
                                       (vk.VK_FILTER_NEAREST, repeat))
        )
        for sampler in (self.linear, self.nearest, self.mipmapped, self.mipmapped_nearest):
            lifetime.callback(vk.vkDestroySampler, device.handle, sampler, None)


class TextureSets:
    """The descriptor set layout of a texture, and the pool its sets come from."""

    def __init__(self, device: ComputeDevice, lifetime: ExitStack) -> None:
        vk = device.vk
        self.device = device
        self.layout = vk.vkCreateDescriptorSetLayout(
            device.handle,
            vk.VkDescriptorSetLayoutCreateInfo(
                pBindings=[
                    vk.VkDescriptorSetLayoutBinding(
                        binding=0,
                        descriptorType=vk.VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,
                        descriptorCount=1,
                        stageFlags=vk.VK_SHADER_STAGE_FRAGMENT_BIT,
                    )
                ]
            ),
            None,
        )
        lifetime.callback(vk.vkDestroyDescriptorSetLayout, device.handle, self.layout, None)
        self.pool = vk.vkCreateDescriptorPool(
            device.handle,
            vk.VkDescriptorPoolCreateInfo(
                flags=vk.VK_DESCRIPTOR_POOL_CREATE_FREE_DESCRIPTOR_SET_BIT,
                maxSets=MAX_TEXTURES,
                pPoolSizes=[
                    vk.VkDescriptorPoolSize(
                        type=vk.VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,
                        descriptorCount=MAX_TEXTURES,
                    )
                ],
            ),
            None,
        )
        lifetime.callback(vk.vkDestroyDescriptorPool, device.handle, self.pool, None)

    def allocate(self, view: Any, sampler: Any) -> Any:
        vk = self.device.vk
        descriptor = vk.vkAllocateDescriptorSets(
            self.device.handle,
            vk.VkDescriptorSetAllocateInfo(descriptorPool=self.pool, pSetLayouts=[self.layout]),
        )[0]
        self.write(descriptor, view, sampler)
        return descriptor

    def write(self, descriptor: Any, view: Any, sampler: Any) -> None:
        vk = self.device.vk
        image_info = vk.VkDescriptorImageInfo(
            sampler=sampler,
            imageView=view,
            imageLayout=vk.VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
        )
        vk.vkUpdateDescriptorSets(
            self.device.handle,
            1,
            [
                vk.VkWriteDescriptorSet(
                    dstSet=descriptor,
                    dstBinding=0,
                    descriptorCount=1,
                    descriptorType=vk.VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,
                    pImageInfo=[image_info],
                )
            ],
            0,
            None,
        )

    def free(self, descriptor: Any) -> None:
        vk = self.device.vk
        vk.vkFreeDescriptorSets(self.device.handle, self.pool, 1, [descriptor])


def mip_levels(width: int, height: int) -> int:
    """The number of mipmaps down to 1x1 (the image itself the first)."""
    return max(width, height).bit_length()


def _halve(level: np.ndarray) -> np.ndarray:
    """Sum each 2x2 block (an axis of size 1 counts twice)."""
    height, width = level.shape[:2]
    if height > 1:
        level = level[: height // 2 * 2]
        level = level[0::2] + level[1::2]
    else:
        level = level * 2
    if width > 1:
        level = level[:, : width // 2 * 2]
        level = level[:, 0::2] + level[:, 1::2]
    else:
        level = level * 2
    return level


# sRGB byte -> linear light, the exact curve.
_SRGB_TO_LINEAR = np.where(
    np.arange(256) / 255 < 0.04045,
    np.arange(256) / 255 / 12.92,
    ((np.arange(256) / 255 + 0.055) / 1.055) ** 2.4,
)


def _linear_to_srgb(linear: np.ndarray) -> np.ndarray:
    encoded = np.where(linear < 0.0031308, linear * 12.92,
                       1.055 * np.power(np.maximum(linear, 0.0031308), 1 / 2.4) - 0.055)
    return np.clip(np.rint(encoded * 255), 0, 255).astype(np.uint8)


def mip_chain(pixels: np.ndarray, levels: int, srgb: bool = False) -> list[np.ndarray]:
    """The image (RGBA rows) and its mipmaps, each half the last's size (at
    least 1), its texels the means of 2x2 blocks. With srgb, the colour
    channels are averaged as linear light, as Q2RTX's blits of its sRGB
    images do; alpha, and every channel of other images, average as stored."""
    chain = [pixels]
    if srgb:
        level = np.dstack((_SRGB_TO_LINEAR[pixels[..., :3]], pixels[..., 3] / 255))
        for _ in range(levels - 1):
            level = _halve(level) / 4
            chain.append(np.dstack((
                _linear_to_srgb(level[..., :3]),
                np.clip(np.rint(level[..., 3] * 255), 0, 255).astype(np.uint8),
            )))
        return chain
    for _ in range(levels - 1):
        chain.append(((_halve(chain[-1].astype(np.uint16)) + 2) // 4).astype(np.uint8))
    return chain


def device_local_image(device: ComputeDevice, resources: ExitStack, width: int, height: int,
                       image_format: int, usage: int, aspect: int,
                       levels: int = 1) -> tuple[Any, Any]:
    """A 2D image in device memory (with levels mipmaps) and its view, freed
    with resources."""
    vk = device.vk
    image = vk.vkCreateImage(
        device.handle,
        vk.VkImageCreateInfo(
            imageType=vk.VK_IMAGE_TYPE_2D,
            format=image_format,
            extent=vk.VkExtent3D(width=width, height=height, depth=1),
            mipLevels=levels,
            arrayLayers=1,
            samples=vk.VK_SAMPLE_COUNT_1_BIT,
            tiling=vk.VK_IMAGE_TILING_OPTIMAL,
            usage=usage,
            sharingMode=vk.VK_SHARING_MODE_EXCLUSIVE,
            initialLayout=vk.VK_IMAGE_LAYOUT_UNDEFINED,
        ),
        None,
    )
    resources.callback(vk.vkDestroyImage, device.handle, image, None)
    requirements = vk.vkGetImageMemoryRequirements(device.handle, image)
    properties = vk.vkGetPhysicalDeviceMemoryProperties(device.physical)
    local = vk.VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT
    memory_type = next(
        index
        for index in range(properties.memoryTypeCount)
        if requirements.memoryTypeBits & (1 << index)
        and properties.memoryTypes[index].propertyFlags & local
    )
    memory = vk.vkAllocateMemory(
        device.handle,
        vk.VkMemoryAllocateInfo(allocationSize=requirements.size, memoryTypeIndex=memory_type),
        None,
    )
    resources.callback(vk.vkFreeMemory, device.handle, memory, None)
    vk.vkBindImageMemory(device.handle, image, memory, 0)
    view = vk.vkCreateImageView(
        device.handle,
        vk.VkImageViewCreateInfo(
            image=image,
            viewType=vk.VK_IMAGE_VIEW_TYPE_2D,
            format=image_format,
            subresourceRange=vk.VkImageSubresourceRange(
                aspectMask=aspect, levelCount=levels, layerCount=1,
            ),
        ),
        None,
    )
    # the view goes before the image (callbacks run last first)
    resources.callback(vk.vkDestroyImageView, device.handle, view, None)
    return image, view


def _barrier(vk: Any, command: Any, image: Any, old: int, new: int, source_stage: int,
             destination_stage: int, source_access: int, destination_access: int,
             levels: int = 1) -> None:
    vk.vkCmdPipelineBarrier(
        command,
        source_stage,
        destination_stage,
        0,
        0,
        None,
        0,
        None,
        1,
        [
            vk.VkImageMemoryBarrier(
                srcAccessMask=source_access,
                dstAccessMask=destination_access,
                oldLayout=old,
                newLayout=new,
                srcQueueFamilyIndex=vk.VK_QUEUE_FAMILY_IGNORED,
                dstQueueFamilyIndex=vk.VK_QUEUE_FAMILY_IGNORED,
                image=image,
                subresourceRange=vk.VkImageSubresourceRange(
                    aspectMask=vk.VK_IMAGE_ASPECT_COLOR_BIT, levelCount=levels, layerCount=1,
                ),
            )
        ],
    )


class Texture:
    """An RGBA8 image (with mipmaps, if mipmapped), its view and its descriptor
    set; ``close`` frees them."""

    def __init__(self, device: ComputeDevice, sets: TextureSets, sampler: Any, width: int,
                 height: int, mipmapped: bool = False) -> None:
        vk = device.vk
        self.device = device
        self.sets = sets
        self.width, self.height = width, height
        self.levels = mip_levels(width, height) if mipmapped else 1
        self.resources = ExitStack()
        self.image, self.view = device_local_image(
            device, self.resources, width, height, RGBA8,
            vk.VK_IMAGE_USAGE_SAMPLED_BIT | vk.VK_IMAGE_USAGE_TRANSFER_DST_BIT,
            vk.VK_IMAGE_ASPECT_COLOR_BIT, self.levels,
        )
        self.descriptor = sets.allocate(self.view, sampler)
        self.resources.callback(sets.free, self.descriptor)
        self.initialized = False

    def set_sampler(self, sampler: Any) -> None:
        self.sets.write(self.descriptor, self.view, sampler)

    def record_copy(self, command: Any, source: Buffer, offset: int = 0) -> None:
        """Record copying tightly packed RGBA rows from a buffer (each mipmap
        after the last), leaving the image ready for the fragment shader."""
        vk = self.device.vk
        transfer = vk.VK_PIPELINE_STAGE_TRANSFER_BIT
        fragment = vk.VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT
        # earlier frames' reads of the image finish before it's overwritten
        old = (
            vk.VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL
            if self.initialized
            else vk.VK_IMAGE_LAYOUT_UNDEFINED
        )
        _barrier(vk, command, self.image, old, vk.VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                 fragment | vk.VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, transfer, 0,
                 vk.VK_ACCESS_TRANSFER_WRITE_BIT, self.levels)
        regions = []
        for level, (width, height) in enumerate(self.level_sizes()):
            regions.append(vk.VkBufferImageCopy(
                bufferOffset=offset,
                imageSubresource=vk.VkImageSubresourceLayers(
                    aspectMask=vk.VK_IMAGE_ASPECT_COLOR_BIT, mipLevel=level, layerCount=1,
                ),
                imageExtent=vk.VkExtent3D(width=width, height=height, depth=1),
            ))
            offset += width * height * 4
        vk.vkCmdCopyBufferToImage(command, source.handle, self.image,
                                  vk.VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, len(regions), regions)
        _barrier(vk, command, self.image, vk.VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                 vk.VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL, transfer, fragment,
                 vk.VK_ACCESS_TRANSFER_WRITE_BIT, vk.VK_ACCESS_SHADER_READ_BIT, self.levels)
        self.initialized = True

    def level_sizes(self) -> list[tuple[int, int]]:
        return [(max(1, self.width >> level), max(1, self.height >> level))
                for level in range(self.levels)]

    def upload(self, pixels: np.ndarray | bytes) -> None:
        """Replace the texels (RGBA rows, top first; the mipmaps are made from
        them) and wait for the copy."""
        data = pixels.tobytes() if isinstance(pixels, np.ndarray) else bytes(pixels)
        if len(data) != self.width * self.height * 4:
            raise ValueError("Texture data does not match its size")
        if self.levels > 1:
            image = np.frombuffer(data, dtype=np.uint8).reshape(self.height, self.width, 4)
            data = b"".join(level.tobytes() for level in mip_chain(image, self.levels))
        device = self.device
        with allocate_buffer(
            device, len(data), device.vk.VK_BUFFER_USAGE_TRANSFER_SRC_BIT, host_visible=True,
        ) as staging:
            with staging.mapped() as mapped:
                mapped[:] = data
            with device.commands() as command:
                self.record_copy(command, staging)

    def close(self) -> None:
        # a frame still drawing may sample it
        self.device.finish()
        self.resources.close()
