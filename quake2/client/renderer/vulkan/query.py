"""Compute pipeline and dispatch for the Vulkan ray-query path."""

from contextlib import ExitStack
from typing import Any

from quake2.client.renderer.vulkan.acceleration import AccelerationBuild, record_builds
from quake2.client.renderer.vulkan.buffer import Buffer
from quake2.client.renderer.vulkan.device import ComputeDevice


def create_query_pipeline(
    device: ComputeDevice,
    lifetime: ExitStack,
    scene: Any,
    shader: bytes,
    storage: list[Buffer],
) -> tuple[Any, Any, Any]:
    """Bind one scene and its storage buffers to a compute shader."""
    vk = device.vk
    descriptor_types = (
        vk.VK_DESCRIPTOR_TYPE_ACCELERATION_STRUCTURE_KHR,
        *[vk.VK_DESCRIPTOR_TYPE_STORAGE_BUFFER] * len(storage),
    )
    bindings = [
        vk.VkDescriptorSetLayoutBinding(
            binding=index,
            descriptorType=kind,
            descriptorCount=1,
            stageFlags=vk.VK_SHADER_STAGE_COMPUTE_BIT,
        )
        for index, kind in enumerate(descriptor_types)
    ]
    layout = vk.vkCreateDescriptorSetLayout(
        device.handle,
        vk.VkDescriptorSetLayoutCreateInfo(pBindings=bindings),
        None,
    )
    lifetime.callback(vk.vkDestroyDescriptorSetLayout, device.handle, layout, None)
    pool = vk.vkCreateDescriptorPool(
        device.handle,
        vk.VkDescriptorPoolCreateInfo(
            maxSets=1,
            pPoolSizes=[
                vk.VkDescriptorPoolSize(type=descriptor_types[0], descriptorCount=1),
                vk.VkDescriptorPoolSize(type=descriptor_types[1], descriptorCount=len(storage)),
            ],
        ),
        None,
    )
    lifetime.callback(vk.vkDestroyDescriptorPool, device.handle, pool, None)
    descriptors = vk.vkAllocateDescriptorSets(
        device.handle,
        vk.VkDescriptorSetAllocateInfo(
            descriptorPool=pool,
            pSetLayouts=[layout],
        ),
    )
    acceleration = vk.VkWriteDescriptorSetAccelerationStructureKHR(
        accelerationStructureCount=1,
        pAccelerationStructures=[scene],
    )
    writes = [
        vk.VkWriteDescriptorSet(
            pNext=vk.ffi.addressof(acceleration),
            dstSet=descriptors[0],
            dstBinding=0,
            descriptorCount=1,
            descriptorType=descriptor_types[0],
        ),
    ]
    for index, buffer in enumerate(storage, start=1):
        buffer_info = vk.VkDescriptorBufferInfo(buffer=buffer.handle, range=buffer.size)
        writes.append(
            vk.VkWriteDescriptorSet(
                dstSet=descriptors[0],
                dstBinding=index,
                descriptorCount=1,
                descriptorType=descriptor_types[index],
                pBufferInfo=[buffer_info],
            )
        )
    vk.vkUpdateDescriptorSets(device.handle, len(writes), writes, 0, None)

    pipeline_layout = vk.vkCreatePipelineLayout(
        device.handle,
        vk.VkPipelineLayoutCreateInfo(pSetLayouts=[layout]),
        None,
    )
    lifetime.callback(vk.vkDestroyPipelineLayout, device.handle, pipeline_layout, None)
    module = vk.vkCreateShaderModule(
        device.handle,
        vk.VkShaderModuleCreateInfo(codeSize=len(shader), pCode=shader),
        None,
    )
    lifetime.callback(vk.vkDestroyShaderModule, device.handle, module, None)
    stage = vk.VkPipelineShaderStageCreateInfo(
        stage=vk.VK_SHADER_STAGE_COMPUTE_BIT,
        module=module,
        pName="main",
    )
    pipelines = vk.vkCreateComputePipelines(
        device.handle,
        vk.ffi.NULL,
        1,
        [vk.VkComputePipelineCreateInfo(stage=stage, layout=pipeline_layout)],
        None,
    )
    pipeline = pipelines[0]
    lifetime.callback(vk.vkDestroyPipeline, device.handle, pipeline, None)
    return pipeline, pipeline_layout, descriptors


def dispatch_query(
    device: ComputeDevice,
    query: tuple[Any, Any, Any],
    groups: tuple[int, int, int],
    builds: tuple[tuple[AccelerationBuild, ...], AccelerationBuild] | None = None,
    resolve: tuple[Any, Any, Any] | None = None,
) -> None:
    """Build the scene, dispatch a compute shader and synchronize host readback."""
    vk = device.vk
    build_stage = vk.VK_PIPELINE_STAGE_ACCELERATION_STRUCTURE_BUILD_BIT_KHR
    compute_stage = vk.VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT
    build_barrier = vk.VkMemoryBarrier(
        srcAccessMask=vk.VK_ACCESS_ACCELERATION_STRUCTURE_WRITE_BIT_KHR,
        dstAccessMask=vk.VK_ACCESS_ACCELERATION_STRUCTURE_READ_BIT_KHR,
    )
    readback = vk.VkMemoryBarrier(
        srcAccessMask=vk.VK_ACCESS_SHADER_WRITE_BIT,
        dstAccessMask=(
            vk.VK_ACCESS_HOST_READ_BIT
            | vk.VK_ACCESS_SHADER_READ_BIT
            | vk.VK_ACCESS_SHADER_WRITE_BIT
        ),
    )
    between_passes = vk.VkMemoryBarrier(
        srcAccessMask=vk.VK_ACCESS_SHADER_WRITE_BIT,
        dstAccessMask=vk.VK_ACCESS_SHADER_READ_BIT,
    )
    with device.commands() as command:
        if builds is not None:
            bottom, top = builds
            if bottom:
                record_builds(device, command, bottom)
                vk.vkCmdPipelineBarrier(
                    command, build_stage, build_stage, 0, 1, [build_barrier], 0, None, 0, None
                )
            record_builds(device, command, (top,))
            vk.vkCmdPipelineBarrier(
                command, build_stage, compute_stage, 0, 1, [build_barrier], 0, None, 0, None
            )
        for index, (pipeline, layout, descriptors) in enumerate(
            (query,) if resolve is None else (query, resolve),
        ):
            if index:
                vk.vkCmdPipelineBarrier(
                    command,
                    compute_stage,
                    compute_stage,
                    0,
                    1,
                    [between_passes],
                    0,
                    None,
                    0,
                    None,
                )
            vk.vkCmdBindPipeline(command, vk.VK_PIPELINE_BIND_POINT_COMPUTE, pipeline)
            vk.vkCmdBindDescriptorSets(
                command, vk.VK_PIPELINE_BIND_POINT_COMPUTE, layout, 0, 1, descriptors, 0, None
            )
            vk.vkCmdDispatch(command, *groups)
        vk.vkCmdPipelineBarrier(
            command,
            compute_stage,
            vk.VK_PIPELINE_STAGE_HOST_BIT | compute_stage,
            0,
            1,
            [readback],
            0,
            None,
            0,
            None,
        )
