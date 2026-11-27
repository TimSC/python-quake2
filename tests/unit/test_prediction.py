"""The client's movement prediction: the packed entity boxes, errors and stair steps."""

import numpy as np

# imported the way the game imports the client (through the platform layer)
import backends.unix.system  # noqa: F401
from client import cl_prediction


def pack_solid(half_width: int, below: int, above: int) -> int:
    """Packs a box as the server's SV_LinkEdict does (units of 8)."""
    return (half_width // 8) | ((below // 8) << 5) | (((above + 32) // 8) << 10)


def test_entity_bbox_unpacks_the_servers_box():
    mins, maxs = cl_prediction.entity_bbox(pack_solid(16, 24, 32))
    assert mins.tolist() == [-16, -16, -24]
    assert maxs.tolist() == [16, 16, 32]
    assert mins.dtype == np.float32


def test_entity_bbox_top_can_be_below_the_origin():
    mins, maxs = cl_prediction.entity_bbox(pack_solid(8, 0, -32))
    assert maxs.tolist() == [8, 8, -32]


def test_prediction_error_does_not_wrap_shorts():
    server = np.array([32000, -32000, 5], dtype=np.int16)
    predicted = np.array([-32000, 32000, 5], dtype=np.int16)
    assert cl_prediction.prediction_error(server, predicted).tolist() == [64000, -64000, 0]


def test_stair_steps_are_only_the_step_heights():
    steps = [step for step in range(200) if cl_prediction.is_stair_step(step)]
    assert steps == [63, 64, 65, 95, 96, 97, 127, 128, 129]
