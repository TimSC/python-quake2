"""The 2D screen: the view rectangle, the layout language, the center print and fields."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the client (through the platform layer)
import backends.unix.system  # noqa: F401
from client import cl_console, cl_main, cl_screen
from client.header import client as client_h
from client.vid import vid
from common.header import shared


@pytest.mark.parametrize(("viewsize", "expected"), [
    (100, (0, 0, 1366, 768)),
    (90, (68, 38, 1229, 691)),  # whole pixels, as the C's ints
    (40.7, (410, 230, 546, 307)),  # 40: the C cuts the size to an int
])
def test_calc_vrect(viewsize, expected):
    assert cl_screen.calc_vrect(1366, 768, viewsize) == expected


@pytest.fixture
def drawing(monkeypatch):
    """Records the 2D drawing, on a 640x480 screen at scale 1, in a level."""
    calls = []
    for name in ("Draw_PicScaled", "Draw_CharScaled", "Draw_Fill"):
        monkeypatch.setattr(vid, name, lambda *args, name=name: calls.append((name,) + args))
    monkeypatch.setattr(vid, "Draw_GetPicSize", lambda name: (24, 24))
    monkeypatch.setattr(vid, "viddef", SimpleNamespace(width=640, height=480))
    monkeypatch.setattr(cl_console, "draw_string",
                        lambda x, y, text, scale: calls.append(("string", x, y, text)))
    monkeypatch.setattr(cl_console, "draw_alt_string",
                        lambda x, y, text, scale: calls.append(("alt", x, y, text)))
    monkeypatch.setattr(cl_main.cls, "state", client_h.ConnectionState.ACTIVE)
    cl = client_h.ClientState()
    cl.refresh_prepped = True
    monkeypatch.setattr(cl_main, "cl", cl)
    monkeypatch.setattr(cl_screen, "screen", cl_screen.Screen())  # not initialized: scale 1
    return calls


def pics(calls):
    return [(call[1], call[2], call[3]) for call in calls if call[0] == "Draw_PicScaled"]


def test_layout_positions_and_pictures(drawing):
    cl_main.cl.configstrings[shared.CS_IMAGES + 5] = "i_health"
    cl_main.cl.frame.player_state.stats[1] = 5
    cl_screen.execute_layout("xl 10 yb -24 pic 1 xv 0 yv 0 picn p_quad xr -30 yt 4 picn a")
    assert pics(drawing) == [(10, 456, "i_health"), (160, 120, "p_quad"), (610, 4, "a")]


def test_layout_if_skips_to_endif(drawing):
    stats = cl_main.cl.frame.player_state.stats
    stats[2], stats[3] = 0, 1
    cl_screen.execute_layout("if 2 picn hidden endif if 3 picn shown endif picn after")
    assert [name for _, _, name in pics(drawing)] == ["shown", "after"]


def test_layout_health_flashes_red_when_low(drawing):
    stats = cl_main.cl.frame.player_state.stats
    stats[shared.STAT_HEALTH] = 10
    cl_main.cl.frame.server_frame = 4  # the red half of the flash
    cl_screen.execute_layout("hnum")
    assert [name for _, _, name in pics(drawing)] == ["anum_1", "anum_0"]


def test_layout_strings(drawing):
    cl_screen.execute_layout('xv 0 yv 0 string "hi there" string2 alt cstring centred')
    assert ("string", 160, 120, "hi there") in drawing
    assert ("alt", 160, 120, "alt") in drawing
    centred = [call for call in drawing if call[0] == "Draw_CharScaled"]
    assert centred[0][1] == int(160 + (320 - 7 * 8) / 2)  # "centred" in 320


def test_layout_scoreboard_block(drawing):
    cl_main.cl.client_info[2].name = "bob"
    cl_main.cl.client_info[2].icon = object()
    cl_main.cl.client_info[2].icon_name = "/players/male/grunt_i.pcx"
    cl_screen.execute_layout("client 0 0 2 15 120 3")
    assert ("alt", 192, 120, "bob") in drawing
    assert ("string", 192, 136, "Ping:  120") in drawing
    assert ("string", 192, 144, "Time:  3") in drawing


def test_field_right_aligns_and_cuts(drawing):
    cl_screen.draw_field(0, 0, 0, 3, -45, 1)
    assert [(x, name) for x, _, name in pics(drawing)] == [
        (2, "num_minus"), (18, "num_4"), (34, "num_5")]
    drawing.clear()
    cl_screen.draw_field(0, 0, 1, 2, 12345, 1)  # too wide: the first digits
    assert [name for _, _, name in pics(drawing)] == ["anum_1", "anum_2"]


def test_center_print_echoes_centred_lines(monkeypatch):
    printed = []
    monkeypatch.setattr(cl_screen.clientserver, "Com_Printf",
                        lambda fmt, *args: printed.append(fmt % args if args else fmt))
    monkeypatch.setattr(cl_console, "console", cl_console.Console())
    monkeypatch.setattr(cl_screen, "screen", cl_screen.Screen())
    cl_screen.screen.cvars = SimpleNamespace(centertime=SimpleNamespace(value=2.5))
    cl_screen.center_print("Hello\nworld!")
    assert printed[1:3] == [" " * 17 + "Hello\n", " " * 17 + "world!\n"]
    assert cl_screen.screen.center.lines == 2


def test_console_slides_at_its_speed(monkeypatch):
    monkeypatch.setattr(cl_screen, "screen", cl_screen.Screen())
    cl_screen.screen.cvars = SimpleNamespace(conspeed=SimpleNamespace(value=3))
    monkeypatch.setattr(cl_main.cls, "key_dest", client_h.KeyDest.CONSOLE)
    monkeypatch.setattr(cl_main.cls, "render_frame_time", 0.1)
    cl_screen.run_console()
    assert cl_screen.screen.con_current == pytest.approx(0.3)
    cl_screen.run_console()
    assert cl_screen.screen.con_current == 0.5  # stops half way down
