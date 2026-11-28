"""The client's state: wiping it for a new map and clearing frames."""

import copy

import pytest

# imported the way the game imports the client (through the platform layer)
import backends.unix.system  # noqa: F401
from client.header import client as client_h


def test_reset_wipes_all_but_the_view_angles_array():
    cl = client_h.ClientState()
    angles = cl.viewangles
    angles[:] = (10, 20, 30)
    cl.configstrings[5] = "maps/base1.bsp"
    cl.player_number = 3
    cl.frame.server_frame = 99
    frame = cl.frame
    cl.reset()
    assert cl.viewangles is angles and not angles.any()
    assert cl.configstrings[5] == "" and cl.player_number == 0
    assert cl.frame is not frame and cl.frame.server_frame == 0


def test_clearing_a_frame_leaves_its_copies_alone():
    frame = client_h.Frame(valid=True, server_frame=7)
    frame.player_state.fov = 90
    kept = copy.copy(frame)
    frame.clear()
    assert (frame.valid, frame.server_frame, frame.area_bits) == (False, 0, [])
    assert frame.player_state is not kept.player_state and kept.player_state.fov == 90


def test_lists_are_not_shared():
    a, b = client_h.ClientState(), client_h.ClientState()
    a.inventory[0] = 5
    a.client_info[0].weapon_models[0] = "model"
    assert b.inventory[0] == 0 and b.client_info[0].weapon_models[0] is None
    assert len(a.cmds) == client_h.CMD_BACKUP


def test_fields_are_fixed():
    # slots: a misspelt field is an error, not a new attribute
    with pytest.raises(AttributeError):
        client_h.ClientStatic().servername = "x"
