"""The 2D drawing: textured, tinted quads in the window's pixels, collected
through the frame in order and drawn in the swapchain's render pass. Quads in
a row with the same texture are drawn together."""

import struct
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from quake2.client.renderer.vulkan.buffer import Buffer, allocate_buffer
from quake2.client.renderer.vulkan.device import ComputeDevice

VERTEX = np.dtype([("position", "<f4", 2), ("texcoord", "<f4", 2), ("color", "u1", 4)])
QUAD_CORNERS = (0, 1, 2, 2, 1, 3)  # two triangles of (x1 y1, x2 y1, x1 y2, x2 y2)
PUSH_CONSTANT_BYTES = 16
WHITE = (255, 255, 255, 255)

SHADERS = Path(__file__).parent / "shaders"


@dataclass(slots=True)
class Batch:
    """Quads drawn with one texture, in order."""

    texture: Any
    vertices: list[tuple[float, float, float, float, tuple[int, int, int, int]]] = field(
        default_factory=list,
    )


def quad_vertices(x: float, y: float, width: float, height: float, s1: float, t1: float,
                  s2: float, t2: float, color: tuple[int, int, int, int]) -> list[Any]:
    """The six vertices of a quad's two triangles."""
    corners = ((x, y, s1, t1), (x + width, y, s2, t1), (x, y + height, s1, t2),
               (x + width, y + height, s2, t2))
    return [(*corners[i], color) for i in QUAD_CORNERS]


def pack_vertices(batches: list[Batch]) -> np.ndarray:
    """The batches' vertices, one after another, as the vertex buffer holds them."""
    count = sum(len(batch.vertices) for batch in batches)
    packed = np.zeros(count, dtype=VERTEX)
    at = 0
    for batch in batches:
        for x, y, s, t, color in batch.vertices:
            packed[at] = ((x, y), (s, t), color)
            at += 1
    return packed


class Draw2D:
    """The 2D pipeline, and the quads of the frame being drawn."""

    def __init__(self, device: ComputeDevice, lifetime: ExitStack, render_pass: Any,
                 texture_layout: Any) -> None:
        self.device = device
        self.batches: list[Batch] = []
        self.vertex_buffer: Buffer | None = None
        self.vertex_resources = ExitStack()
        lifetime.callback(self.vertex_resources.close)
        vk = device.vk
        self.layout = vk.vkCreatePipelineLayout(
            device.handle,
            vk.VkPipelineLayoutCreateInfo(
                pSetLayouts=[texture_layout],
                pPushConstantRanges=[
                    vk.VkPushConstantRange(
                        stageFlags=vk.VK_SHADER_STAGE_VERTEX_BIT | vk.VK_SHADER_STAGE_FRAGMENT_BIT,
                        size=PUSH_CONSTANT_BYTES,
                    )
                ],
            ),
            None,
        )
        lifetime.callback(vk.vkDestroyPipelineLayout, device.handle, self.layout, None)
        self.pipeline = self._make_pipeline(render_pass)
        lifetime.callback(vk.vkDestroyPipeline, device.handle, self.pipeline, None)

    def _make_pipeline(self, render_pass: Any) -> Any:
        vk = self.device.vk
        modules = []
        try:
            stages = []
            for name, stage in (("draw2d.vert.spv", vk.VK_SHADER_STAGE_VERTEX_BIT),
                                ("draw2d.frag.spv", vk.VK_SHADER_STAGE_FRAGMENT_BIT)):
                code = (SHADERS / name).read_bytes()
                module = vk.vkCreateShaderModule(
                    self.device.handle,
                    vk.VkShaderModuleCreateInfo(codeSize=len(code), pCode=code),
                    None,
                )
                modules.append(module)
                stages.append(vk.VkPipelineShaderStageCreateInfo(
                    stage=stage, module=module, pName="main",
                ))
            vertex_input = vk.VkPipelineVertexInputStateCreateInfo(
                pVertexBindingDescriptions=[
                    vk.VkVertexInputBindingDescription(
                        binding=0, stride=VERTEX.itemsize,
                        inputRate=vk.VK_VERTEX_INPUT_RATE_VERTEX,
                    )
                ],
                pVertexAttributeDescriptions=[
                    vk.VkVertexInputAttributeDescription(
                        location=0, binding=0, format=vk.VK_FORMAT_R32G32_SFLOAT,
                        offset=VERTEX.fields["position"][1],
                    ),
                    vk.VkVertexInputAttributeDescription(
                        location=1, binding=0, format=vk.VK_FORMAT_R32G32_SFLOAT,
                        offset=VERTEX.fields["texcoord"][1],
                    ),
                    vk.VkVertexInputAttributeDescription(
                        location=2, binding=0, format=vk.VK_FORMAT_R8G8B8A8_UNORM,
                        offset=VERTEX.fields["color"][1],
                    ),
                ],
            )
            blend = vk.VkPipelineColorBlendAttachmentState(
                blendEnable=True,
                srcColorBlendFactor=vk.VK_BLEND_FACTOR_SRC_ALPHA,
                dstColorBlendFactor=vk.VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA,
                colorBlendOp=vk.VK_BLEND_OP_ADD,
                srcAlphaBlendFactor=vk.VK_BLEND_FACTOR_ONE,
                dstAlphaBlendFactor=vk.VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA,
                alphaBlendOp=vk.VK_BLEND_OP_ADD,
                colorWriteMask=0xF,
            )
            info = vk.VkGraphicsPipelineCreateInfo(
                pStages=stages,
                pVertexInputState=vertex_input,
                pInputAssemblyState=vk.VkPipelineInputAssemblyStateCreateInfo(
                    topology=vk.VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST,
                ),
                pViewportState=vk.VkPipelineViewportStateCreateInfo(
                    viewportCount=1, scissorCount=1,
                ),
                pRasterizationState=vk.VkPipelineRasterizationStateCreateInfo(
                    polygonMode=vk.VK_POLYGON_MODE_FILL,
                    cullMode=vk.VK_CULL_MODE_NONE,
                    frontFace=vk.VK_FRONT_FACE_COUNTER_CLOCKWISE,
                    lineWidth=1.0,
                ),
                pMultisampleState=vk.VkPipelineMultisampleStateCreateInfo(
                    rasterizationSamples=vk.VK_SAMPLE_COUNT_1_BIT,
                ),
                pColorBlendState=vk.VkPipelineColorBlendStateCreateInfo(
                    pAttachments=[blend],
                ),
                pDynamicState=vk.VkPipelineDynamicStateCreateInfo(
                    pDynamicStates=[vk.VK_DYNAMIC_STATE_VIEWPORT, vk.VK_DYNAMIC_STATE_SCISSOR],
                ),
                layout=self.layout,
                renderPass=render_pass,
                subpass=0,
            )
            return vk.vkCreateGraphicsPipelines(
                self.device.handle, vk.VK_NULL_HANDLE, 1, [info], None,
            )[0]
        finally:
            for module in modules:
                vk.vkDestroyShaderModule(self.device.handle, module, None)

    # The frame's quads

    def begin(self) -> None:
        self.batches = []

    def quad(self, texture: Any, x: float, y: float, width: float, height: float,
             s1: float = 0.0, t1: float = 0.0, s2: float = 1.0, t2: float = 1.0,
             color: tuple[int, int, int, int] = WHITE) -> None:
        """A quad of the texture (a Texture), after those already drawn."""
        if not self.batches or self.batches[-1].texture is not texture:
            self.batches.append(Batch(texture))
        self.batches[-1].vertices.extend(
            quad_vertices(x, y, width, height, s1, t1, s2, t2, color),
        )

    def _vertex_buffer(self, size: int) -> Buffer:
        """A host-visible buffer of at least size bytes (the last frame is done
        with the old one: the renderer waits for each frame)."""
        if self.vertex_buffer is None or self.vertex_buffer.size < size:
            self.vertex_resources.close()
            self.vertex_resources = ExitStack()
            capacity = max(size, 64 * 1024, (self.vertex_buffer.size * 2) if self.vertex_buffer
                           else 0)
            self.vertex_buffer = self.vertex_resources.enter_context(
                allocate_buffer(
                    self.device, capacity, self.device.vk.VK_BUFFER_USAGE_VERTEX_BUFFER_BIT,
                    host_visible=True,
                )
            )
        return self.vertex_buffer

    def record(self, command: Any, width: int, height: int, gamma: float,
               intensity: float) -> None:
        """Draw the frame's quads, inside the render pass of a width x height target."""
        vk = self.device.vk
        batches = [batch for batch in self.batches if batch.vertices]
        if not batches:
            return
        vertices = pack_vertices(batches)
        buffer = self._vertex_buffer(vertices.nbytes)
        with buffer.mapped() as mapped:
            mapped[: vertices.nbytes] = vertices.tobytes()
        vk.vkCmdBindPipeline(command, vk.VK_PIPELINE_BIND_POINT_GRAPHICS, self.pipeline)
        vk.vkCmdSetViewport(command, 0, 1, [
            vk.VkViewport(x=0, y=0, width=width, height=height, minDepth=0.0, maxDepth=1.0),
        ])
        vk.vkCmdSetScissor(command, 0, 1, [
            vk.VkRect2D(offset=vk.VkOffset2D(x=0, y=0),
                        extent=vk.VkExtent2D(width=width, height=height)),
        ])
        constants = struct.pack("<4f", 2.0 / width, 2.0 / height, gamma, intensity)
        vk.vkCmdPushConstants(
            command, self.layout,
            vk.VK_SHADER_STAGE_VERTEX_BIT | vk.VK_SHADER_STAGE_FRAGMENT_BIT,
            0, PUSH_CONSTANT_BYTES, vk.ffi.from_buffer(constants),
        )
        vk.vkCmdBindVertexBuffers(command, 0, 1, [buffer.handle], [0])
        first = 0
        for batch in batches:
            vk.vkCmdBindDescriptorSets(
                command, vk.VK_PIPELINE_BIND_POINT_GRAPHICS, self.layout, 0, 1,
                [batch.texture.descriptor], 0, None,
            )
            vk.vkCmdDraw(command, len(batch.vertices), 1, first, 0)
            first += len(batch.vertices)
