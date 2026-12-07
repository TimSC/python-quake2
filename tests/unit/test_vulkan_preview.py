"""The preview's default camera uses the game's single-player spawn selection."""

import pytest

from q2data.errors import FormatError
from quake2.client.renderer.vulkan.preview import spawn_camera
from tests.q2data.builders import box_room


def _bsp_with_starts(*entities: str):
    return box_room(entities="".join(entities))


def _start(origin: str, angle: str, targetname: str | None = None) -> str:
    name_line = f'"targetname" "{targetname}"\n' if targetname is not None else ""
    return (
        '{\n"classname" "info_player_start"\n'
        f'"angle" "{angle}"\n'
        f'"origin" "{origin}"\n'
        f"{name_line}"
        "}\n"
    )


def test_default_prefers_the_unnamed_start():
    # base1's layout: the first start is named for a level transition, so the
    # game spawns at the unnamed second one, not the first in entity order.
    bsp = _bsp_with_starts(
        _start("-1768 1536 128", "0", targetname="base2"),
        _start("128 -320 32", "135"),
    )
    camera = spawn_camera(bsp)
    assert camera.origin == (128.0, -320.0, 32.0 + 22.0)
    assert camera.angles == (0.0, 135.0, 0.0)


def test_spawnpoint_selects_the_named_start():
    bsp = _bsp_with_starts(
        _start("-1768 1536 128", "0", targetname="base2"),
        _start("128 -320 32", "135"),
    )
    camera = spawn_camera(bsp, "base2")
    assert camera.origin == (-1768.0, 1536.0, 128.0 + 22.0)
    assert camera.angles == (0.0, 0.0, 0.0)


def test_spawnpoint_match_is_case_insensitive():
    bsp = _bsp_with_starts(_start("0 0 0", "0", targetname="Base2"))
    assert spawn_camera(bsp, "BASE2").origin == (0.0, 0.0, 22.0)


def test_all_named_falls_back_to_the_first():
    bsp = _bsp_with_starts(
        _start("10 20 30", "45", targetname="one"),
        _start("40 50 60", "90", targetname="two"),
    )
    camera = spawn_camera(bsp)
    assert camera.origin == (10.0, 20.0, 30.0 + 22.0)
    assert camera.angles == (0.0, 45.0, 0.0)


def test_unknown_spawnpoint_raises():
    bsp = _bsp_with_starts(_start("0 0 0", "0", targetname="base2"))
    with pytest.raises(FormatError):
        spawn_camera(bsp, "nowhere")


def test_no_start_raises():
    bsp = box_room(entities='{\n"classname" "worldspawn"\n"message" "no spawns"\n}\n')
    with pytest.raises(FormatError):
        spawn_camera(bsp)
