"""gl3's 3D batches (no GL: only adding to a batch, which builds the indices
and joins the draw commands) and its entity matrices."""

import numpy as np
import OpenGL.GL as GL
import pytest

# imported the way the game imports them (see test_renderer)
import quake2.platform.system  # noqa: F401
from quake2.client.renderer.gl3 import main
from quake2.client.renderer.gl3 import batching
from quake2.client.renderer.gl3 import entities
from quake2.client.renderer.gl3 import state


@pytest.fixture
def batch() -> batching.Batch:
    batch = main.Gl3Renderer(None).batch
    batch.reset()
    return batch


def _command(**changes: object) -> state.DrawCommand:
    command = state.DrawCommand(shader=state.ShaderInfo())
    for name, value in changes.items():
        setattr(command, name, value)
    return command


def _vertices(count: int) -> np.ndarray:
    return np.zeros(count, dtype=batching.BRUSH_VERTEX)


def test_fans_strips_and_triangles_become_triangles(batch: batching.Batch) -> None:
    command = _command()
    batch.add(_vertices(5), 5, GL.GL_TRIANGLE_FAN, command)
    assert batch.indices == [0, 1, 2, 0, 2, 3, 0, 3, 4]
    batch.indices.clear()
    # odd triangles turn the other way; the vertices follow the fan's
    batch.add(_vertices(5), 5, GL.GL_TRIANGLE_STRIP, command)
    assert batch.indices == [5, 6, 7, 6, 8, 7, 7, 8, 9]
    batch.indices.clear()
    batch.add(_vertices(3), 3, GL.GL_TRIANGLES, command)
    assert batch.indices == [10, 11, 12]
    assert batch.vertex_count == 13


def test_draws_in_the_same_state_are_joined(batch: batching.Batch) -> None:
    shader = state.ShaderInfo()
    batch.add(_vertices(4), 4, GL.GL_TRIANGLE_FAN, _command(shader=shader, texnum=3))
    batch.add(_vertices(3), 3, GL.GL_TRIANGLE_FAN, _command(shader=shader, texnum=3))
    assert len(batch.commands) == 1
    assert batch.commands[0].element_count == 9
    # another texture, shader or colour (when the colour is used) is a new draw
    batch.add(_vertices(3), 3, GL.GL_TRIANGLE_FAN, _command(shader=shader, texnum=4))
    batch.add(_vertices(3), 3, GL.GL_TRIANGLE_FAN, _command(texnum=4))
    batch.add(_vertices(3), 3, GL.GL_TRIANGLE_FAN,
              _command(texnum=4, flags=state.DrawFlag.USE_COLOR, color=[1, 2, 3]))
    assert [c.element_count for c in batch.commands] == [9, 3, 3, 3]
    assert [c.index_offset for c in batch.commands] == [0, 9, 12, 15]


def test_unused_state_does_not_split_draws(batch: batching.Batch) -> None:
    shader = state.ShaderInfo()
    # the scroll and the colour count only with their flags; the light
    # styles only up to the first 255
    batch.add(_vertices(3), 3, GL.GL_TRIANGLES, _command(shader=shader, scroll=1.0,
                                                          color=[1, 1, 1]))
    batch.add(_vertices(3), 3, GL.GL_TRIANGLES, _command(shader=shader, scroll=2.0,
                                                          color=[2, 2, 2]))
    flags = state.DrawFlag.USE_LIGHTMAP_STYLES
    batch.add(_vertices(3), 3, GL.GL_TRIANGLES,
              _command(shader=shader, flags=flags, styles=[0, 255, 7, 7]))
    batch.add(_vertices(3), 3, GL.GL_TRIANGLES,
              _command(shader=shader, flags=flags, styles=[0, 255, 9, 9]))
    batch.add(_vertices(3), 3, GL.GL_TRIANGLES,
              _command(shader=shader, flags=flags, styles=[0, 1, 255, 0]))
    assert [c.element_count for c in batch.commands] == [6, 6, 3]


def test_a_batched_command_is_a_copy(batch: batching.Batch) -> None:
    command = _command(color=[1, 2, 3])
    batch.add(_vertices(3), 3, GL.GL_TRIANGLES, command)
    command.color[0] = 9
    command.texnum = 5
    assert batch.commands[0].color == [1, 2, 3]
    assert batch.commands[0].texnum == 0
    assert command.element_count == 0


def test_model_matrices_follow_the_identity(batch: batching.Batch) -> None:
    command = _command()
    matrix = np.eye(4, dtype=np.float32) * 2
    batch.set_model_matrix(command, matrix)
    assert command.model_matrix == 1
    assert batch.model_matrices[0] is state.IDENTITY
    assert batch.model_matrices[1] is matrix


class _Entity:
    def __init__(self, angles: tuple[float, float, float],
                 origin: tuple[float, float, float]) -> None:
        self.angles = angles
        self.origin = origin


def test_entity_matrix_turns_then_moves() -> None:
    # by columns: a point is the row vector times the matrix
    yawed = entities.entity_matrix(_Entity((0, 90, 0), (10, 20, 30)))
    point = np.array([1, 0, 0, 1], dtype=np.float32) @ yawed
    np.testing.assert_allclose(point, [10, 21, 30, 1], atol=1e-6)
    # models turn by minus their pitch, as the C's R_RotateForEntity: a
    # positive pitch points their front up
    pitched = entities.entity_matrix(_Entity((90, 0, 0), (0, 0, 0)))
    point = np.array([1, 0, 0, 1], dtype=np.float32) @ pitched
    np.testing.assert_allclose(point, [0, 0, 1, 1], atol=1e-6)
