"""The 2D drawing: textured, tinted quads in the window's pixels, collected
through the frame in order and drawn in the swapchain's render pass. Quads in
a row with the same texture are drawn together. The 3D views are recorded in
their place among them (scene.py). A view under water is drawn off screen
first, then warped into its place, as GL3 does with a framebuffer object."""

import itertools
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
WARP_PUSH_BYTES = 64  # draw2d's, the view's texture coordinates, the blend, the time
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
    first: int = 0  # its first vertex in the frame's buffer
    # False draws the texture as it is, without the 2D drawing's intensity
    # and gamma: Q2RTX shows its traced view so.
    graded: bool = True


@dataclass(slots=True)
class Warp:
    """The off-screen view, warped into its place in the frame as GL3's
    underwater post-processing shader does, with the screen blend mixed in."""

    quad: Batch  # the view's rectangle (its texture is the off-screen target)
    coords: tuple[float, float, float, float]  # its texture coordinates: s1 t1 s2 t2
    time: float
    blend: tuple[float, float, float, float]


def warp_constants(width: int, height: int, warp: Warp) -> bytes:
    """The warp shader's push constants (no gamma or intensity: the view has
    been drawn with them)."""
    return struct.pack("<4f4f4f4f", 2.0 / width, 2.0 / height, 1.0, 1.0, *warp.coords,
                       *warp.blend, warp.time, 0.0, 0.0, 0.0)


def quad_vertices(x: float, y: float, width: float, height: float, s1: float, t1: float,
                  s2: float, t2: float, color: tuple[int, int, int, int]) -> list[Any]:
    """The six vertices of a quad's two triangles."""
    corners = ((x, y, s1, t1), (x + width, y, s2, t1), (x, y + height, s1, t2),
               (x + width, y + height, s2, t2))
    return [(*corners[i], color) for i in QUAD_CORNERS]


def pack_vertices(batches: list[Batch]) -> np.ndarray:
    """The batches' vertices, one after another, as the vertex buffer holds
    them; each batch's first is set to where its own start."""
    count = sum(len(batch.vertices) for batch in batches)
    packed = np.zeros(count, dtype=VERTEX)
    at = 0
    for batch in batches:
        batch.first = at
        for x, y, s, t, color in batch.vertices:
            packed[at] = ((x, y), (s, t), color)
            at += 1
    return packed


type Item = Batch | Warp | ViewRecorder


class Draw2D:
    """The 2D pipeline, and the quads of the frame being drawn."""

    def __init__(self, device: ComputeDevice, lifetime: ExitStack, render_pass: Any,
                 texture_layout: Any) -> None:
        self.device = device
        self.batches: list[Item] = []
        self.offscreen: list[Item] = []  # drawn before the frame, for its Warp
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
        self.warp_layout = pipeline_layout(device, [texture_layout], WARP_PUSH_BYTES, stages)
        lifetime.callback(vk.vkDestroyPipelineLayout, device.handle, self.warp_layout, None)
        self.warp_pipeline = make_graphics_pipeline(device, self.warp_layout, render_pass,
                                                    "warp", VERTEX, PipelineState(),
                                                    vertex_shader="draw2d")
        lifetime.callback(vk.vkDestroyPipeline, device.handle, self.warp_pipeline, None)

    # The frame's quads

    def begin(self) -> None:
        self.batches = []
        self.offscreen = []
        self.view_bytes = 0

    def view(self, recorder: ViewRecorder, vertex_bytes: int) -> None:
        """A 3D view, after what is already drawn; it writes vertex_bytes of
        vertices into the stream."""
        self.batches.append(recorder)
        self.view_bytes += vertex_bytes + 64 * 16  # each draw's alignment too

    def quad(self, texture: Any, x: float, y: float, width: float, height: float,
             s1: float = 0.0, t1: float = 0.0, s2: float = 1.0, t2: float = 1.0,
             color: tuple[int, int, int, int] = WHITE, graded: bool = True) -> None:
        """A quad of the texture (a Texture), after those already drawn;
        graded False leaves out the intensity and gamma."""
        last = self.batches[-1] if self.batches else None
        if not isinstance(last, Batch) or last.texture is not texture or last.graded != graded:
            last = Batch(texture, graded=graded)
            self.batches.append(last)
        last.vertices.extend(
            quad_vertices(x, y, width, height, s1, t1, s2, t2, color),
        )

    def mark(self) -> int:
        """Where what is drawn next starts (for warp): nothing after it joins
        what came before."""
        self.batches.append(Batch(None))
        return len(self.batches)

    def warp(self, start: int, target_size: tuple[int, int], x: int, y: int, width: int,
             height: int, time: float, blend: tuple[float, float, float, float]) -> bool:
        """Draw what was drawn since start off screen, at the same place in a
        target of target_size, and warp the rectangle into the frame instead.
        One a frame: False (and drawn as it was) for another."""
        if self.offscreen:
            return False
        self.offscreen = self.batches[start:]
        del self.batches[start:]
        target_width, target_height = target_size
        coords = (x / target_width, y / target_height, (x + width) / target_width,
                  (y + height) / target_height)
        quad = Batch(None, quad_vertices(x, y, width, height, *coords, WHITE))
        self.batches.append(Warp(quad, coords, time, blend))
        return True

    def record_offscreen(self, command: Any, target: Any, gamma: float,
                         intensity: float) -> None:
        """Draw the off-screen items into the target (an OffscreenTarget), before
        the frame's render pass: prepare first."""
        if not self.offscreen:
            return
        vk = self.device.vk
        width, height = target.extent
        vk.vkCmdBeginRenderPass(
            command,
            vk.VkRenderPassBeginInfo(
                renderPass=target.render_pass,
                framebuffer=target.framebuffer,
                renderArea=vk.VkRect2D(offset=vk.VkOffset2D(x=0, y=0),
                                       extent=vk.VkExtent2D(width=width, height=height)),
                pClearValues=[
                    vk.VkClearValue(color=vk.VkClearColorValue(float32=[0.0, 0.0, 0.0, 1.0])),
                    vk.VkClearValue(depthStencil=vk.VkClearDepthStencilValue(depth=1.0)),
                ],
            ),
            vk.VK_SUBPASS_CONTENTS_INLINE,
        )
        self._record_items(command, self.offscreen, width, height, gamma, intensity, target)
        vk.vkCmdEndRenderPass(command)

    def prepare(self) -> None:
        """Write the frame's quads (on screen and off) into the stream, before
        recording."""
        quads = [item.quad if isinstance(item, Warp) else item
                 for item in itertools.chain(self.offscreen, self.batches)
                 if isinstance(item, Batch | Warp)]
        vertices = pack_vertices(quads)
        self.stream.reserve(vertices.nbytes + self.view_bytes)
        self.stream.append(vertices)

    def record(self, command: Any, width: int, height: int, gamma: float,
               intensity: float, target: Any = None) -> None:
        """Draw the frame's quads and views, inside the render pass of a width x
        height target: prepare first. target is the off-screen view's."""
        self._record_items(command, self.batches, width, height, gamma, intensity, target)

    def _record_items(self, command: Any, items: list[Item], width: int, height: int,
                      gamma: float, intensity: float, target: Any) -> None:
        vk = self.device.vk
        buffer = self.stream.buffer
        assert buffer is not None
        constants = {
            True: struct.pack("<4f", 2.0 / width, 2.0 / height, gamma, intensity),
            False: struct.pack("<4f", 2.0 / width, 2.0 / height, 1.0, 1.0),
        }
        bound = False  # the 2D pipeline and the quads' buffer
        pushed: bool | None = None  # whose constants are pushed: graded or not
        for item in items:
            if isinstance(item, Warp):
                self._record_warp(command, item, width, height, target, buffer)
                bound = False
                continue
            if not isinstance(item, Batch):
                item(command, self.stream)
                bound = False
                continue
            if not item.vertices:
                continue
            if not bound:
                self._bind(command, self.pipeline, self.layout, width, height, buffer)
                bound = True
                pushed = None
            if pushed != item.graded:
                self._push(command, self.layout, constants[item.graded])
                pushed = item.graded
            vk.vkCmdBindDescriptorSets(
                command, vk.VK_PIPELINE_BIND_POINT_GRAPHICS, self.layout, 0, 1,
                [item.texture.descriptor], 0, None,
            )
            vk.vkCmdDraw(command, len(item.vertices), 1, item.first, 0)

    def _record_warp(self, command: Any, warp: Warp, width: int, height: int, target: Any,
                     buffer: Buffer) -> None:
        vk = self.device.vk
        self._bind(command, self.warp_pipeline, self.warp_layout, width, height, buffer)
        self._push(command, self.warp_layout, warp_constants(width, height, warp))
        vk.vkCmdBindDescriptorSets(command, vk.VK_PIPELINE_BIND_POINT_GRAPHICS,
                                   self.warp_layout, 0, 1, [target.descriptor], 0, None)
        vk.vkCmdDraw(command, len(warp.quad.vertices), 1, warp.quad.first, 0)

    def _bind(self, command: Any, pipeline: Any, layout: Any, width: int, height: int,
              buffer: Buffer) -> None:
        vk = self.device.vk
        vk.vkCmdBindPipeline(command, vk.VK_PIPELINE_BIND_POINT_GRAPHICS, pipeline)
        vk.vkCmdSetViewport(command, 0, 1, [
            vk.VkViewport(x=0, y=0, width=width, height=height, minDepth=0.0, maxDepth=1.0),
        ])
        vk.vkCmdSetScissor(command, 0, 1, [
            vk.VkRect2D(offset=vk.VkOffset2D(x=0, y=0),
                        extent=vk.VkExtent2D(width=width, height=height)),
        ])
        vk.vkCmdBindVertexBuffers(command, 0, 1, [buffer.handle], [0])

    def _push(self, command: Any, layout: Any, constants: bytes) -> None:
        vk = self.device.vk
        vk.vkCmdPushConstants(
            command, layout, vk.VK_SHADER_STAGE_VERTEX_BIT | vk.VK_SHADER_STAGE_FRAGMENT_BIT,
            0, len(constants), vk.ffi.from_buffer(constants),
        )
