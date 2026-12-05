"""The gl3 renderer's batches (the port's, not Yamagi's): the 3D draw
commands, merged where their state is the same and drawn together.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import ctypes
from typing import TYPE_CHECKING

import numpy as np
import OpenGL.GL as GL

from quake2.client.renderer.gl3 import image, main, shaders
from quake2.client.renderer.gl3 import state as local
from quake2.client.renderer.gl3 import vertices as model
from quake2.client.renderer.gl3.state import DrawCommand, DrawFlag
from quake2.engine import printing

if TYPE_CHECKING:
    from quake2.client.renderer.gl3.main import Gl3Renderer

# the vertices of the 3D batches
BRUSH_VERTEX = model.BRUSH_VERTEX


def _styles_equal(a: list[int], b: list[int]) -> bool:
    """Whether two surfaces' light styles agree (up to the first 255, which
    ends them)."""
    for i in range(local.MAX_LIGHTMAPS_PER_SURFACE):
        style = a[i]
        if style != b[i]:
            return False
        if style == 255:
            break
    return True


def _same_draw_state(a: DrawCommand, b: DrawCommand) -> bool:
    """Whether b can be drawn in the same call as a."""
    if (a.flags != b.flags or a.shader is not b.shader or a.texnum != b.texnum
        or a.lightmap != b.lightmap or a.model_matrix != b.model_matrix):
        return False
    flags = a.flags
    if flags & DrawFlag.USE_SCROLL and a.scroll != b.scroll:
        return False
    if (flags & DrawFlag.USE_LIGHT_SCALE_FOR_TURB
        and a.light_scale_for_turb != b.light_scale_for_turb):
        return False
    if flags & DrawFlag.USE_COLOR and a.color != b.color:
        return False
    if a.alpha != b.alpha:
        return False
    return not (flags & DrawFlag.USE_LIGHTMAP_STYLES and not _styles_equal(a.styles, b.styles))


def _update_lm_scales(scales: np.ndarray, shader: local.ShaderInfo) -> None:
    """The lightmaps' scales into the program's uniform, when they changed."""
    changed = False
    for i in range(local.MAX_LIGHTMAPS_PER_SURFACE):
        if changed:
            shader.lm_scales[i] = scales[i]
        elif (shader.lm_scales[i][0] != scales[i][0] or shader.lm_scales[i][1] != scales[i][1]
              or shader.lm_scales[i][2] != scales[i][2]
              or shader.lm_scales[i][3] != scales[i][3]):
            shader.lm_scales[i] = scales[i]
            changed = True
    if changed:
        GL.glUniform4fv(shader.uni_lm_scales_or_time, local.MAX_LIGHTMAPS_PER_SURFACE,
                        shader.lm_scales)


class Batch:
    """Consecutive 3D draws (of BRUSH_VERTEX vertices), with their fans and
    strips as triangles, joined into as few draw calls as their state
    allows."""

    def __init__(self, r: "Gl3Renderer") -> None:
        self.r = r  # the renderer it draws for
        self.vertices: list[np.ndarray] = []
        self.vertex_count = 0
        self.indices: list[int] = []
        self.commands: list[DrawCommand] = []
        self.model_matrices: list[np.ndarray] = []

    def reset(self) -> None:
        """Empty; the first model matrix is the identity."""
        self.clear()
        self.model_matrices[:] = [local.IDENTITY]

    def clear(self) -> None:
        self.vertices.clear()
        self.vertex_count = 0
        self.indices.clear()
        self.commands.clear()
        self.model_matrices.clear()

    def set_model_matrix(self, command: DrawCommand, matrix: np.ndarray) -> None:
        command.model_matrix = len(self.model_matrices)
        self.model_matrices.append(matrix)

    def add(self, vertices: np.ndarray, count: int, mode: int, command: DrawCommand) -> None:
        """Adds a fan, strip or triangles of the vertices, drawn with a copy of
        the command's state."""
        if count > main.MAX_BATCH_VERTICES:
            printing.printf(f"WARNING: Discarding a draw command with {count} vertices "
                            f"(max {main.MAX_BATCH_VERTICES} allowed)!\n")
            return
        if self.vertex_count + count > main.MAX_BATCH_VERTICES:
            self.draw()
        command = command.copy()
        first = self.vertex_count
        indices = self.indices
        command.index_offset = len(indices)
        assert command.shader is not None
        if mode == GL.GL_TRIANGLE_FAN:
            for i in range(1, count - 1):
                indices.extend((first, first + i, first + i + 1))
        elif mode == GL.GL_TRIANGLE_STRIP:
            # two triangles at once, as odd and even ones turn differently
            i = 1
            while i < count - 2:
                indices.extend((first + i - 1, first + i, first + i + 1,
                                first + i, first + i + 2, first + i + 1))
                i += 2
            if i < count - 1:
                indices.extend((first + i - 1, first + i, first + i + 1))
        elif mode == GL.GL_TRIANGLES:
            indices.extend(range(first, first + count))
        else:
            printing.printf(
                f"GL3_BufferAndDraw3D(): WARNING: Unsupported drawmode 0x{mode:x}\n")
            return
        self.vertices.append(vertices[:count])
        self.vertex_count += count
        added = len(indices) - command.index_offset
        commands = self.commands
        if commands and _same_draw_state(commands[-1], command):
            commands[-1].element_count += added
        else:
            command.element_count = added
            commands.append(command)

    def draw(self) -> None:
        """Draws what is batched, setting only the state that changes between
        the commands, and empties the batch."""
        commands = self.commands
        if not commands:
            return
        self.r.state.bind_vao(self.r.state.vao_3d)
        self.r.state.bind_vbo(self.r.state.vbo_3d)
        self.r.state.bind_ebo(self.r.state.ebo_3d)

        # joined as bytes: joining the record arrays makes numpy merge their
        # field types for each one (slow)
        vertices = np.concatenate([v.view(np.uint8) for v in self.vertices])
        indices = np.array(self.indices, dtype=np.uint16)
        GL.glBufferData(GL.GL_ARRAY_BUFFER, vertices.nbytes, vertices, GL.GL_STREAM_DRAW)
        GL.glBufferData(GL.GL_ELEMENT_ARRAY_BUFFER, indices.nbytes, indices, GL.GL_STREAM_DRAW)
        self.r.draw_stats.num_buffer_vertex_data += 1

        uni_3d = self.r.state.uni_3d
        uni_common = self.r.state.uni_common
        lightstyles = self.r.view.refdef.lightstyles
        # the state as it is, as far as known; the flags and the matrix differ
        # from the first command's, so that they are set for it
        current = DrawCommand()
        current.texnum = self.r.state.current_texture
        current.lightmap = self.r.state.current_lightmap
        current.alpha = float(uni_3d[local.UNI_3D_ALPHA])
        current.scroll = float(uni_3d[local.UNI_3D_SCROLL])
        current.light_scale_for_turb = float(uni_3d[local.UNI_3D_LIGHT_SCALE_FOR_TURB])
        current.flags = ~commands[0].flags & 0xFF
        current.model_matrix = commands[0].model_matrix + 1
        shader = None

        for command in commands:
            flags = command.flags
            changed = flags ^ current.flags
            update_3d = False

            if command.shader is not current.shader:
                shader = command.shader
                self.r.state.use_program(shader.program)
            if command.texnum != self.r.state.current_texture:
                image.bind(self.r, command.texnum)
            if command.lightmap >= 0:
                image.bind_lightmap(self.r, command.lightmap)

            if changed & DrawFlag.DISABLE_DEPTH_MASK:
                GL.glDepthMask((flags & DrawFlag.DISABLE_DEPTH_MASK) == 0)
            if changed & DrawFlag.BLEND:
                if flags & DrawFlag.BLEND:
                    GL.glEnable(GL.GL_BLEND)
                else:
                    GL.glDisable(GL.GL_BLEND)
            if changed & DrawFlag.POLYGON_OFFSET_FILL:
                if flags & DrawFlag.POLYGON_OFFSET_FILL:
                    GL.glEnable(GL.GL_POLYGON_OFFSET_FILL)
                else:
                    GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)

            if flags & DrawFlag.USE_SCROLL and command.scroll != uni_3d[local.UNI_3D_SCROLL]:
                uni_3d[local.UNI_3D_SCROLL] = command.scroll
                update_3d = True
            if (flags & DrawFlag.USE_LIGHT_SCALE_FOR_TURB and command.light_scale_for_turb
                != uni_3d[local.UNI_3D_LIGHT_SCALE_FOR_TURB]):
                uni_3d[local.UNI_3D_LIGHT_SCALE_FOR_TURB] = command.light_scale_for_turb
                update_3d = True

            if (flags & DrawFlag.USE_LIGHTMAP_STYLES
                and not _styles_equal(command.styles, current.styles)):
                scales = np.zeros((local.MAX_LIGHTMAPS_PER_SURFACE, 4), dtype=np.float32)
                scales[0] = (1.0, 1.0, 1.0, 1.0)
                for i, style in enumerate(command.styles):
                    if style == 255:
                        break
                    rgb = lightstyles[style].rgb
                    scales[i] = (rgb[0], rgb[1], rgb[2], 1.0)
                _update_lm_scales(scales, shader)

            if flags & DrawFlag.USE_COLOR:
                if command.alpha != current.alpha or command.color != current.color:
                    color = command.color
                    start = local.UNI_COMMON_COLOR
                    uni_common[start] = color[0] * (1.0 / 255.0)
                    uni_common[start + 1] = color[1] * (1.0 / 255.0)
                    uni_common[start + 2] = color[2] * (1.0 / 255.0)
                    uni_common[start + 3] = command.alpha
                    shaders.update_ubo_common(self.r)
            elif flags & DrawFlag.BLEND and command.alpha != uni_3d[local.UNI_3D_ALPHA]:
                uni_3d[local.UNI_3D_ALPHA] = command.alpha
                update_3d = True

            if command.model_matrix != current.model_matrix:
                uni_3d[local.UNI_3D_MODEL:local.UNI_3D_MODEL + 16] = \
                    self.model_matrices[command.model_matrix].flatten()
                update_3d = True

            if update_3d:
                shaders.update_ubo_3d(self.r)

            GL.glDrawElements(GL.GL_TRIANGLES, command.element_count, GL.GL_UNSIGNED_SHORT,
                              ctypes.c_void_p(command.index_offset * 2))  # 16-bit indices
            current = command
            self.r.draw_stats.num_3d_draws += 1

        self.vertices.clear()
        self.vertex_count = 0
        self.indices.clear()
        self.commands.clear()
        del self.model_matrices[1:]  # the identity stays

        # back to the defaults for the other drawing (models, particles, 2D)
        if current.model_matrix != 0:
            uni_3d[local.UNI_3D_MODEL:local.UNI_3D_MODEL + 16] = local.IDENTITY.flatten()
            shaders.update_ubo_3d(self.r)
        if current.flags & DrawFlag.BLEND:
            GL.glDisable(GL.GL_BLEND)
        if current.flags & DrawFlag.DISABLE_DEPTH_MASK:
            GL.glDepthMask(GL.GL_TRUE)
        if current.flags & DrawFlag.POLYGON_OFFSET_FILL:
            GL.glDisable(GL.GL_POLYGON_OFFSET_FILL)


