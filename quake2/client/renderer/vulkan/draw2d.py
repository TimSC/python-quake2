"""The 2D drawing: textured, tinted quads in the window's pixels, collected
through the frame in order and drawn in the swapchain's render pass. Quads in
a row with the same texture are drawn together. The 3D views are recorded in
their place among them (scene.py)."""

import struct
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from quake2.client.renderer.vulkan.buffer import Buffer, allocate_buffer
from quake2.client.renderer.vulkan.device import ComputeDevice
from quake2.client.renderer.vulkan.pipelines import (
    PipelineState,
    make_graphics_pipeline,
    pipeline_layout,
)

VERTEX = np.dtype([("position", "<f4", 2), ("texcoord", "<f4", 2), ("color", "u1", 4)])
QUAD_CORNERS = (0, 1, 2, 2, 1, 3)  # two triangles of (x1 y1, x2 y1, x1 y2, x2 y2)
PUSH_CONSTANT_BYTES = 16
WHITE = (255, 255, 255, 255)


# records a 3D view in the render pass: (command buffer, vertex stream)
type ViewRecorder = Callable[[Any, "StreamBuffer"], None]


class StreamBuffer:
    """A host-visible vertex buffer written again each frame, grown as needed
    (the last frame is done with it: the renderer waits for each frame)."""

    def __init__(self, device: ComputeDevice, lifetime: ExitStack) -> None:
        self.device = device
        self.buffer: Buffer | None = None
        self.resources = ExitStack()
        self.used = 0
        lifetime.callback(lambda: self.resources.close())

    def reserve(self, size: int) -> Buffer:
        """The buffer, holding at least size bytes, with nothing used yet."""
        if self.buffer is None or self.buffer.size < size:
            capacity = max(size, 256 * 1024, self.buffer.size * 2 if self.buffer else 0)
            self.resources.close()
            self.resources = ExitStack()
            self.buffer = self.resources.enter_context(
                allocate_buffer(
                    self.device, capacity, self.device.vk.VK_BUFFER_USAGE_VERTEX_BUFFER_BIT,
                    host_visible=True,
                )
            )
        self.used = 0
        return self.buffer

    def append(self, data: np.ndarray) -> int:
        """Put data after what's used; its offset."""
        assert self.buffer is not None
        offset = self.used
        if offset + data.nbytes > self.buffer.size:
            raise ValueError("The frame's vertices overflow their buffer")
        with self.buffer.mapped() as mapped:
            mapped[offset: offset + data.nbytes] = data.tobytes()
        self.used = offset + data.nbytes + (-data.nbytes) % 16
        return offset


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
        self.batches: list[Batch | ViewRecorder] = []
        self.stream = StreamBuffer(device, lifetime)
        # the 3D views' vertices (their size is known when the frame is drawn)
        self.view_bytes = 0
        vk = device.vk
        stages = vk.VK_SHADER_STAGE_VERTEX_BIT | vk.VK_SHADER_STAGE_FRAGMENT_BIT
        self.layout = pipeline_layout(device, [texture_layout], PUSH_CONSTANT_BYTES, stages)
        lifetime.callback(vk.vkDestroyPipelineLayout, device.handle, self.layout, None)
        self.pipeline = make_graphics_pipeline(device, self.layout, render_pass, "draw2d",
                                               VERTEX, PipelineState(blend=True))
        lifetime.callback(vk.vkDestroyPipeline, device.handle, self.pipeline, None)

    # The frame's quads

    def begin(self) -> None:
        self.batches = []
        self.view_bytes = 0

    def view(self, recorder: ViewRecorder, vertex_bytes: int) -> None:
        """A 3D view, after what is already drawn; it writes vertex_bytes of
        vertices into the stream."""
        self.batches.append(recorder)
        self.view_bytes += vertex_bytes + 64 * 16  # each draw's alignment too

    def quad(self, texture: Any, x: float, y: float, width: float, height: float,
             s1: float = 0.0, t1: float = 0.0, s2: float = 1.0, t2: float = 1.0,
             color: tuple[int, int, int, int] = WHITE) -> None:
        """A quad of the texture (a Texture), after those already drawn."""
        last = self.batches[-1] if self.batches else None
        if not isinstance(last, Batch) or last.texture is not texture:
            last = Batch(texture)
            self.batches.append(last)
        last.vertices.extend(
            quad_vertices(x, y, width, height, s1, t1, s2, t2, color),
        )

    def record(self, command: Any, width: int, height: int, gamma: float,
               intensity: float) -> None:
        """Draw the frame's quads and views, inside the render pass of a width x
        height target."""
        vk = self.device.vk
        quads = [batch for batch in self.batches if isinstance(batch, Batch)]
        vertices = pack_vertices(quads)
        buffer = self.stream.reserve(vertices.nbytes + self.view_bytes)
        self.stream.append(vertices)
        constants = struct.pack("<4f", 2.0 / width, 2.0 / height, gamma, intensity)
        first = 0
        bound = False  # the 2D pipeline, its constants and the quads' buffer
        for batch in self.batches:
            if not isinstance(batch, Batch):
                batch(command, self.stream)
                bound = False
                continue
            if not batch.vertices:
                continue
            if not bound:
                self._bind(command, width, height, constants, buffer)
                bound = True
            vk.vkCmdBindDescriptorSets(
                command, vk.VK_PIPELINE_BIND_POINT_GRAPHICS, self.layout, 0, 1,
                [batch.texture.descriptor], 0, None,
            )
            vk.vkCmdDraw(command, len(batch.vertices), 1, first, 0)
            first += len(batch.vertices)

    def _bind(self, command: Any, width: int, height: int, constants: bytes,
              buffer: Buffer) -> None:
        vk = self.device.vk
        vk.vkCmdBindPipeline(command, vk.VK_PIPELINE_BIND_POINT_GRAPHICS, self.pipeline)
        vk.vkCmdSetViewport(command, 0, 1, [
            vk.VkViewport(x=0, y=0, width=width, height=height, minDepth=0.0, maxDepth=1.0),
        ])
        vk.vkCmdSetScissor(command, 0, 1, [
            vk.VkRect2D(offset=vk.VkOffset2D(x=0, y=0),
                        extent=vk.VkExtent2D(width=width, height=height)),
        ])
        vk.vkCmdPushConstants(
            command, self.layout,
            vk.VK_SHADER_STAGE_VERTEX_BIT | vk.VK_SHADER_STAGE_FRAGMENT_BIT,
            0, PUSH_CONSTANT_BYTES, vk.ffi.from_buffer(constants),
        )
        vk.vkCmdBindVertexBuffers(command, 0, 1, [buffer.handle], [0])
