"""Graphics pipelines in the swapchain's render pass: their shaders, vertex
layout, blending and depth, with the viewport and scissor set when drawing."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from quake2.client.renderer.vulkan.device import ComputeDevice

SHADERS = Path(__file__).parent / "shaders"

# numpy field types and the vertex attribute formats they are read as
ATTRIBUTE_FORMATS = {
    ("<f4", 2): 103,  # VK_FORMAT_R32G32_SFLOAT
    ("<f4", 3): 106,  # VK_FORMAT_R32G32B32_SFLOAT
    ("<f4", 4): 109,  # VK_FORMAT_R32G32B32A32_SFLOAT
    ("|u1", 4): 37,  # VK_FORMAT_R8G8B8A8_UNORM: colours as bytes
}


@dataclass(frozen=True, slots=True)
class PipelineState:
    """How a pipeline blends and tests depth."""

    blend: bool = False  # alpha blending
    depth_test: bool = False
    depth_write: bool = False
    always_pass: bool = False  # the depth test always passes (it only writes)
    color_write: bool = True


def vertex_attributes(vk: Any, vertex: np.dtype | None) -> Any:
    """The vertex input of one buffer of vertex records (or none)."""
    if vertex is None:
        return vk.VkPipelineVertexInputStateCreateInfo()
    attributes = []
    for location, name in enumerate(vertex.names):
        field_type, offset = vertex.fields[name][:2]
        key = (field_type.base.str, field_type.shape[0] if field_type.shape else 1)
        attributes.append(vk.VkVertexInputAttributeDescription(
            location=location, binding=0, format=ATTRIBUTE_FORMATS[key], offset=offset,
        ))
    return vk.VkPipelineVertexInputStateCreateInfo(
        pVertexBindingDescriptions=[
            vk.VkVertexInputBindingDescription(
                binding=0, stride=vertex.itemsize, inputRate=vk.VK_VERTEX_INPUT_RATE_VERTEX,
            )
        ],
        pVertexAttributeDescriptions=attributes,
    )


def make_graphics_pipeline(device: ComputeDevice, layout: Any, render_pass: Any, shader: str,
                           vertex: np.dtype | None, state: PipelineState,
                           vertex_shader: str | None = None) -> Any:
    """A triangle-list pipeline of shaders/<shader>.vert.spv and .frag.spv
    (or <vertex_shader>.vert.spv)."""
    vk = device.vk
    modules = []
    try:
        stages = []
        for name, stage in ((f"{vertex_shader or shader}.vert.spv",
                             vk.VK_SHADER_STAGE_VERTEX_BIT),
                            (f"{shader}.frag.spv", vk.VK_SHADER_STAGE_FRAGMENT_BIT)):
            code = (SHADERS / name).read_bytes()
            module = vk.vkCreateShaderModule(
                device.handle, vk.VkShaderModuleCreateInfo(codeSize=len(code), pCode=code), None,
            )
            modules.append(module)
            stages.append(vk.VkPipelineShaderStageCreateInfo(
                stage=stage, module=module, pName="main",
            ))
        blend = vk.VkPipelineColorBlendAttachmentState(
            blendEnable=state.blend,
            srcColorBlendFactor=vk.VK_BLEND_FACTOR_SRC_ALPHA,
            dstColorBlendFactor=vk.VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA,
            colorBlendOp=vk.VK_BLEND_OP_ADD,
            srcAlphaBlendFactor=vk.VK_BLEND_FACTOR_ONE,
            dstAlphaBlendFactor=vk.VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA,
            alphaBlendOp=vk.VK_BLEND_OP_ADD,
            colorWriteMask=0xF if state.color_write else 0,
        )
        compare = vk.VK_COMPARE_OP_ALWAYS if state.always_pass else vk.VK_COMPARE_OP_LESS_OR_EQUAL
        info = vk.VkGraphicsPipelineCreateInfo(
            pStages=stages,
            pVertexInputState=vertex_attributes(vk, vertex),
            pInputAssemblyState=vk.VkPipelineInputAssemblyStateCreateInfo(
                topology=vk.VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST,
            ),
            pViewportState=vk.VkPipelineViewportStateCreateInfo(viewportCount=1, scissorCount=1),
            pRasterizationState=vk.VkPipelineRasterizationStateCreateInfo(
                polygonMode=vk.VK_POLYGON_MODE_FILL,
                cullMode=vk.VK_CULL_MODE_NONE,
                frontFace=vk.VK_FRONT_FACE_COUNTER_CLOCKWISE,
                lineWidth=1.0,
            ),
            pMultisampleState=vk.VkPipelineMultisampleStateCreateInfo(
                rasterizationSamples=vk.VK_SAMPLE_COUNT_1_BIT,
            ),
            pDepthStencilState=vk.VkPipelineDepthStencilStateCreateInfo(
                depthTestEnable=state.depth_test,
                depthWriteEnable=state.depth_write,
                depthCompareOp=compare,
            ),
            pColorBlendState=vk.VkPipelineColorBlendStateCreateInfo(pAttachments=[blend]),
            pDynamicState=vk.VkPipelineDynamicStateCreateInfo(
                pDynamicStates=[vk.VK_DYNAMIC_STATE_VIEWPORT, vk.VK_DYNAMIC_STATE_SCISSOR],
            ),
            layout=layout,
            renderPass=render_pass,
            subpass=0,
        )
        return vk.vkCreateGraphicsPipelines(device.handle, vk.VK_NULL_HANDLE, 1, [info], None)[0]
    finally:
        for module in modules:
            vk.vkDestroyShaderModule(device.handle, module, None)


def pipeline_layout(device: ComputeDevice, set_layouts: list[Any], push_bytes: int,
                    stages: int) -> Any:
    vk = device.vk
    return vk.vkCreatePipelineLayout(
        device.handle,
        vk.VkPipelineLayoutCreateInfo(
            pSetLayouts=set_layouts,
            pPushConstantRanges=[vk.VkPushConstantRange(stageFlags=stages, size=push_bytes)],
        ),
        None,
    )
