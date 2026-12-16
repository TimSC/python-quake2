"""The 2D screen: the view rectangle, the layout language, the center print and fields."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from tests.unit.shared_engine import engine
from quake2.client import console, main, screen
from quake2.client import state
from quake2.client.vid import vid
from quake2.shared.game_api import STAT_HEALTH
from quake2.shared.limits import CS_IMAGES


@pytest.mark.parametrize(("viewsize", "expected"), [
    (100, (0, 0, 1366, 768)),
    (90, (68, 38, 1229, 691)),  # whole pixels, as the C's ints
    (40.7, (410, 230, 546, 307)),  # 40: the C cuts the size to an int
])
def test_calc_vrect(viewsize, expected):
    assert screen.calc_vrect(1366, 768, viewsize) == expected


@pytest.fixture
def drawing(monkeypatch):
    """Records the 2D drawing, on a 640x480 screen at scale 1, in a level."""
    calls = []
    for name in ("draw_pic_scaled", "draw_char_scaled", "draw_fill"):
        monkeypatch.setattr(vid, name, lambda *args, name=name: calls.append((name,) + args))
    monkeypatch.setattr(vid, "pic_size", lambda name: (24, 24))
    monkeypatch.setattr(vid, "display", SimpleNamespace(width=640, height=480))
    monkeypatch.setattr(console, "draw_string",
                        lambda x, y, text, scale: calls.append(("string", x, y, text)))
    monkeypatch.setattr(console, "draw_alt_string",
                        lambda x, y, text, scale: calls.append(("alt", x, y, text)))
    monkeypatch.setattr(engine.client.persistent, "state", state.ConnectionState.ACTIVE)
    cl = state.ClientState()
    cl.refresh_prepped = True
    monkeypatch.setattr(engine.client, "level", cl)
    monkeypatch.setattr(engine.client, "screen",
                        screen.Screen(engine.client))  # not initialized: scale 1
    return calls


def pics(calls):
    return [(call[1], call[2], call[3]) for call in calls if call[0] == "draw_pic_scaled"]


def test_layout_positions_and_pictures(drawing):
    engine.client.level.configstrings[CS_IMAGES + 5] = "i_health"
    engine.client.level.frame.player_state.stats[1] = 5
    engine.client.screen.execute_layout("xl 10 yb -24 pic 1 xv 0 yv 0 picn p_quad xr -30 yt 4 picn a")
    assert pics(drawing) == [(10, 456, "i_health"), (160, 120, "p_quad"), (610, 4, "a")]


def test_layout_if_skips_to_endif(drawing):
    stats = engine.client.level.frame.player_state.stats
    stats[2], stats[3] = 0, 1
    engine.client.screen.execute_layout("if 2 picn hidden endif if 3 picn shown endif picn after")
    assert [name for _, _, name in pics(drawing)] == ["shown", "after"]


def test_layout_health_flashes_red_when_low(drawing):
    stats = engine.client.level.frame.player_state.stats
    stats[STAT_HEALTH] = 10
    engine.client.level.frame.server_frame = 4  # the red half of the flash
    engine.client.screen.execute_layout("hnum")
    assert [name for _, _, name in pics(drawing)] == ["anum_1", "anum_0"]


def test_layout_strings(drawing):
    engine.client.screen.execute_layout('xv 0 yv 0 string "hi there" string2 alt cstring centred')
    assert ("string", 160, 120, "hi there") in drawing
    assert ("alt", 160, 120, "alt") in drawing
    centred = [call for call in drawing if call[0] == "draw_char_scaled"]
    assert centred[0][1] == int(160 + (320 - 7 * 8) / 2)  # "centred" in 320


def test_layout_scoreboard_block(drawing):
    engine.client.level.client_info[2].name = "bob"
    engine.client.level.client_info[2].icon = object()
    engine.client.level.client_info[2].icon_name = "/players/male/grunt_i.pcx"
    engine.client.screen.execute_layout("client 0 0 2 15 120 3")
    assert ("alt", 192, 120, "bob") in drawing
    assert ("string", 192, 136, "Ping:  120") in drawing
    assert ("string", 192, 144, "Time:  3") in drawing


def test_field_right_aligns_and_cuts(drawing):
    engine.client.screen.draw_field(0, 0, 0, 3, -45, 1)
    assert [(x, name) for x, _, name in pics(drawing)] == [
        (2, "num_minus"), (18, "num_4"), (34, "num_5")]
    drawing.clear()
    engine.client.screen.draw_field(0, 0, 1, 2, 12345, 1)  # too wide: the first digits
    assert [name for _, _, name in pics(drawing)] == ["anum_1", "anum_2"]


def test_center_print_echoes_centred_lines(monkeypatch):
    printed = []
    monkeypatch.setattr(screen.printing, "printf",
                        lambda fmt, *args: printed.append(fmt % args if args else fmt))
    monkeypatch.setattr(engine.client, "console", console.Console(engine.client))
    monkeypatch.setattr(engine.client, "screen", screen.Screen(engine.client))
    engine.client.screen.cvars = SimpleNamespace(centertime=SimpleNamespace(value=2.5))
    engine.client.screen.center_print("Hello\nworld!")
    assert printed[1:3] == [" " * 17 + "Hello\n", " " * 17 + "world!\n"]
    assert engine.client.screen.center.lines == 2


def test_console_slides_at_its_speed(monkeypatch):
    monkeypatch.setattr(engine.client, "screen", screen.Screen(engine.client))
    engine.client.screen.cvars = SimpleNamespace(conspeed=SimpleNamespace(value=3))
    monkeypatch.setattr(engine.client.persistent, "key_dest", state.KeyDest.CONSOLE)
    monkeypatch.setattr(engine.client.persistent, "render_frame_time", 0.1)
    engine.client.screen.run_console()
    assert engine.client.screen.con_current == pytest.approx(0.3)
    engine.client.screen.run_console()
    assert engine.client.screen.con_current == 0.5  # stops half way down


def test_the_crosshair_starts_the_hud_at_the_renderers_opacity(drawing, monkeypatch):
    # Q2RTX's SCR_SetHudAlpha: the renderer sets it while it draws the view
    # (vkpt's photo mode), and the HUD from the crosshair on is drawn at it
    scales = []
    monkeypatch.setattr(vid, "set_alpha_scale", scales.append)
    hud = engine.client.screen
    hud.set_hud_alpha(0.25)
    monkeypatch.setattr(engine.client.view, "cvars",
                        SimpleNamespace(crosshair=SimpleNamespace(value=0.0)))
    hud.draw_crosshair()
    assert scales == [0.25]


@pytest.mark.parametrize(("path_traced", "viewsize", "vrect"), [
    (False, 60, (128, 96, 384, 288)),
    # Q2RTX's viewsize is vkpt's render scale: the view fills the screen
    (True, 60, (0, 0, 640, 480)),
    (True, 150, (0, 0, 640, 480)),
])
def test_viewsize_under_vkpt_is_the_render_scale(drawing, monkeypatch, path_traced, viewsize,
                                                 vrect):
    hud = engine.client.screen
    monkeypatch.setattr(vid, "path_traced", lambda: path_traced)
    monkeypatch.setattr(hud, "cvars", SimpleNamespace(viewsize=SimpleNamespace(value=viewsize)))
    hud._calc_vrect()
    assert (hud.vrect.x, hud.vrect.y, hud.vrect.width, hud.vrect.height) == vrect


@pytest.mark.parametrize(("path_traced", "viewsize", "step", "result"), [
    (False, 90, 10, 100), (False, 100, -10, 90),
    # Q2RTX's steps: 5 below 100 going up, to 100 going down, else 10
    (True, 90, 10, 95), (True, 100, 10, 110), (True, 100, -10, 95), (True, 110, -10, 100),
])
def test_sizeup_and_sizedown_steps(drawing, monkeypatch, path_traced, viewsize, step, result):
    hud = engine.client.screen
    settings = []
    monkeypatch.setattr(vid, "path_traced", lambda: path_traced)
    monkeypatch.setattr(hud, "cvars", SimpleNamespace(viewsize=SimpleNamespace(value=viewsize)))
    monkeypatch.setattr(engine.cvars, "set_value", lambda name, value: settings.append(value))
    hud._resize_view(step)
    assert settings == [result]
