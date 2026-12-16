"""Compute pipeline and dispatch for the Vulkan ray-query path."""

from contextlib import ExitStack
from typing import Any

from quake2.client.renderer.vulkan.acceleration import AccelerationBuild, record_builds
from quake2.client.renderer.vulkan.buffer import Buffer
from quake2.client.renderer.vulkan.device import ComputeDevice

type ComputePass = tuple[tuple[Any, Any, Any], tuple[int, int, int]]


def create_query_pipelines(
    device: ComputeDevice,
    lifetime: ExitStack,
    scene: Any,
    shaders: tuple[bytes, ...],
    storage_sets: tuple[tuple[Buffer, ...], ...],
    *,
    reflections: bool = False,
    variants: dict[int, int] | None = None,
    fixed: tuple[tuple[int, Buffer], ...] = (),
) -> list[tuple[tuple[Any, Any, Any], ...]]:
    """Create each shader pipeline once, then bind it to every buffer set.
    A set's buffers take the bindings from 1; fixed adds buffers at given
    bindings past them, the same in every set."""
    vk = device.vk
    set_count = len(storage_sets)
    storage_sets = tuple((*storage, *(buffer for _, buffer in fixed)) for storage in storage_sets)
    storage_count = len(storage_sets[0])
    bindings = [*range(1, storage_count - len(fixed) + 1), *(binding for binding, _ in fixed)]
    layout = vk.vkCreateDescriptorSetLayout(
        device.handle,
        vk.VkDescriptorSetLayoutCreateInfo(
            pBindings=[
                vk.VkDescriptorSetLayoutBinding(
                    binding=index,
                    descriptorType=kind,
                    descriptorCount=1,
                    stageFlags=vk.VK_SHADER_STAGE_COMPUTE_BIT,
                )
                for index, kind in (
                    (0, vk.VK_DESCRIPTOR_TYPE_ACCELERATION_STRUCTURE_KHR),
                    *((binding, vk.VK_DESCRIPTOR_TYPE_STORAGE_BUFFER) for binding in bindings),
                )
            ]
        ),
        None,
    )
    lifetime.callback(vk.vkDestroyDescriptorSetLayout, device.handle, layout, None)
    pool = vk.vkCreateDescriptorPool(
        device.handle,
        vk.VkDescriptorPoolCreateInfo(
            maxSets=set_count,
            pPoolSizes=[
                vk.VkDescriptorPoolSize(
                    type=vk.VK_DESCRIPTOR_TYPE_ACCELERATION_STRUCTURE_KHR,
                    descriptorCount=set_count,
                ),
                vk.VkDescriptorPoolSize(
                    type=vk.VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,
                    descriptorCount=storage_count * set_count,
                ),
            ],
        ),
        None,
    )
    lifetime.callback(vk.vkDestroyDescriptorPool, device.handle, pool, None)
    descriptors = vk.vkAllocateDescriptorSets(
        device.handle,
        vk.VkDescriptorSetAllocateInfo(descriptorPool=pool, pSetLayouts=[layout] * set_count),
    )
    acceleration = vk.VkWriteDescriptorSetAccelerationStructureKHR(
        accelerationStructureCount=1,
        pAccelerationStructures=[scene],
    )
    for bound, storage in zip(descriptors, storage_sets, strict=True):
        writes = [
            vk.VkWriteDescriptorSet(
                pNext=vk.ffi.addressof(acceleration),
                dstSet=bound,
                dstBinding=0,
                descriptorCount=1,
                descriptorType=vk.VK_DESCRIPTOR_TYPE_ACCELERATION_STRUCTURE_KHR,
            ),
        ]
        for index, buffer in zip(bindings, storage, strict=True):
            buffer_info = vk.VkDescriptorBufferInfo(buffer=buffer.handle, range=buffer.size)
            writes.append(
                vk.VkWriteDescriptorSet(
                    dstSet=bound,
                    dstBinding=index,
                    descriptorCount=1,
                    descriptorType=vk.VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,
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
    specialization = None
    if reflections:
        enabled = vk.ffi.new("uint32_t *", 1)
        specialization = vk.VkSpecializationInfo(
            pMapEntries=[vk.VkSpecializationMapEntry(constantID=0, offset=0, size=4)],
            dataSize=4,
            pData=enabled,
        )
    pipelines = []
    for index, shader in enumerate(shaders):
        pipeline_specialization = specialization
        if variants is not None and index in variants:
            values = [variants[index]]
            entries = [vk.VkSpecializationMapEntry(constantID=1, offset=0, size=4)]
            if reflections:
                values.append(1)
                entries.append(vk.VkSpecializationMapEntry(constantID=0, offset=4, size=4))
            variant = vk.ffi.new("uint32_t[]", values)
            pipeline_specialization = vk.VkSpecializationInfo(
                pMapEntries=entries,
                dataSize=4 * len(values),
                pData=variant,
            )
        module = vk.vkCreateShaderModule(
            device.handle,
            vk.VkShaderModuleCreateInfo(codeSize=len(shader), pCode=shader),
            None,
        )
        try:
            stage = vk.VkPipelineShaderStageCreateInfo(
                stage=vk.VK_SHADER_STAGE_COMPUTE_BIT,
                module=module,
                pName="main",
                pSpecializationInfo=vk.ffi.addressof(pipeline_specialization)
                if pipeline_specialization is not None
                else None,
            )
            pipeline = vk.vkCreateComputePipelines(
                device.handle,
                vk.ffi.NULL,
                1,
                [vk.VkComputePipelineCreateInfo(stage=stage, layout=pipeline_layout)],
                None,
            )[0]
            lifetime.callback(vk.vkDestroyPipeline, device.handle, pipeline, None)
            pipelines.append(pipeline)
        finally:
            vk.vkDestroyShaderModule(device.handle, module, None)

    passes = []
    for descriptor in descriptors:
        bound = vk.ffi.new("VkDescriptorSet[]", [descriptor])
        passes.append(tuple((pipeline, pipeline_layout, bound) for pipeline in pipelines))
    return passes


def dispatch_query(
    device: ComputeDevice,
    query: tuple[Any, Any, Any],
    groups: tuple[int, int, int],
    builds: tuple[tuple[AccelerationBuild, ...], AccelerationBuild] | None = None,
    resolve: tuple[Any, Any, Any] | None = None,
    *,
    exposure: tuple[Any, Any, Any] | None = None,
    postprocess: tuple[ComputePass, ...] = (),
    clear: tuple[Buffer, int, int] | None = None,
    animate: ComputePass | None = None,
    timestamps: Any = None,
    wait: bool = True,
) -> None:
    """Build the scene, dispatch a compute shader and synchronize host
    readback. clear zeroes a buffer's range (offset and size) first, and
    animate runs before the builds (the models' poses, whose vertices they
    take). timestamps, a query pool of two, gets the GPU's time at the
    work's start and end. Without wait, the work is left pending on the
    device (device.finish)."""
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
        dstAccessMask=vk.VK_ACCESS_SHADER_READ_BIT | vk.VK_ACCESS_SHADER_WRITE_BIT,
    )
    with device.commands(wait) as command:
        if timestamps is not None:
            vk.vkCmdResetQueryPool(command, timestamps, 0, 2)
            vk.vkCmdWriteTimestamp(command, vk.VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, timestamps, 0)
        if clear is not None:
            buffer, offset, size = clear
            vk.vkCmdFillBuffer(command, buffer.handle, offset, size, 0)
            cleared = vk.VkMemoryBarrier(
                srcAccessMask=vk.VK_ACCESS_TRANSFER_WRITE_BIT,
                dstAccessMask=vk.VK_ACCESS_SHADER_READ_BIT | vk.VK_ACCESS_SHADER_WRITE_BIT,
            )
            vk.vkCmdPipelineBarrier(
                command, vk.VK_PIPELINE_STAGE_TRANSFER_BIT, compute_stage,
                0, 1, [cleared], 0, None, 0, None,
            )
        if animate is not None:
            (pipeline, layout, descriptors), dispatch_size = animate
            vk.vkCmdBindPipeline(command, vk.VK_PIPELINE_BIND_POINT_COMPUTE, pipeline)
            vk.vkCmdBindDescriptorSets(
                command, vk.VK_PIPELINE_BIND_POINT_COMPUTE, layout, 0, 1, descriptors, 0, None
            )
            vk.vkCmdDispatch(command, *dispatch_size)
            animated = vk.VkMemoryBarrier(
                srcAccessMask=vk.VK_ACCESS_SHADER_WRITE_BIT,
                dstAccessMask=(
                    vk.VK_ACCESS_SHADER_READ_BIT
                    | vk.VK_ACCESS_SHADER_WRITE_BIT
                    | vk.VK_ACCESS_ACCELERATION_STRUCTURE_READ_BIT_KHR
                ),
            )
            vk.vkCmdPipelineBarrier(
                command, compute_stage, build_stage | compute_stage,
                0, 1, [animated], 0, None, 0, None,
            )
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
        passes = [(query, groups)]
        if exposure is not None:
            passes.append((exposure, (1, 1, 1)))
        if resolve is not None:
            passes.append((resolve, groups))
        passes.extend(postprocess)
        for index, ((pipeline, layout, descriptors), dispatch_size) in enumerate(passes):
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
            vk.vkCmdDispatch(command, *dispatch_size)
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
        if timestamps is not None:
            vk.vkCmdWriteTimestamp(command, vk.VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT,
                                   timestamps, 1)
