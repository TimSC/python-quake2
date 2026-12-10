import numpy as np
import pytest

from quake2.client.renderer.vulkan.fog import (
    FOG_VOLUME_ROWS,
    MAX_FOG_VOLUMES,
    FogVolume,
    FogVolumes,
)


def _command(fog: FogVolumes, line: str, here=(1.0, 2.0, 3.0)) -> None:
    fog.command(line.split()[1:], lambda: here)


def test_a_uniform_volume_is_its_box_colour_and_density():
    volume = FogVolume([10, -5, 0], [-10, 5, 8], [0.5, 0.25, 1.0], 100.0)
    rows = volume.rows()
    assert rows is not None
    np.testing.assert_allclose(rows[0], [-10, -5, 0, 1])
    np.testing.assert_allclose(rows[1, :3], [10, 5, 8])
    np.testing.assert_allclose(rows[2, :3], [0.5, 0.25, 1.0])
    # half of what is behind 100 units of fog shows through
    assert np.exp(-rows[3, 3] * 100.0) == pytest.approx(0.5, abs=1e-4)
    np.testing.assert_array_equal(rows[3, :3], 0)


@pytest.mark.parametrize("face, zero, full", [("za", 0.0, 8.0), ("zb", 8.0, 0.0)])
def test_a_soft_face_grades_the_density_to_zero_there(face, zero, full):
    fog = FogVolumes()
    _command(fog, f"fog -v 0 -a 0,0,0 -b 4,4,8 -d 50 -f {face}")
    rows = fog.volumes[0].rows()
    assert rows is not None
    density = rows[3]
    at = lambda z: density[2] * z + density[3]  # noqa: E731
    assert at(zero) == pytest.approx(0.0, abs=1e-6)
    assert at(full) == pytest.approx(0.69315 / 50)
    np.testing.assert_array_equal(density[:2], 0)


def test_flat_or_clear_volumes_are_left_out_and_the_rest_packed_first():
    fog = FogVolumes()
    _command(fog, "fog -v 3 -a 0,0,0 -b 1,1,1 -c 1,0,0 -d 10")
    _command(fog, "fog -v 5 -a 0,0,0 -b 1,1,0 -d 10")  # flat
    _command(fog, "fog -v 6 -a 0,0,0 -b 2,2,2 -c 0,1,0")  # no distance
    _command(fog, "fog -v 7 --volume=7 -a 0,0,0 -b 2,2,2 --color=0,0,1 --distance=20")
    rows = fog.rows()
    assert rows.shape == (MAX_FOG_VOLUMES * FOG_VOLUME_ROWS, 4)
    np.testing.assert_array_equal(rows[0::FOG_VOLUME_ROWS, 3], [1, 1, 0, 0, 0, 0, 0, 0])
    np.testing.assert_array_equal(rows[2, :3], [1, 0, 0])
    np.testing.assert_array_equal(rows[6, :3], [0, 0, 1])


def test_here_is_the_view_and_the_resets(capsys):
    fog = FogVolumes()
    _command(fog, "fog -v 1 -a here -b 5,6,7 -c 1,1,1 -d 64 -f yb -p", here=(1.5, 2.5, 3.5))
    assert fog.volumes[1].point_a == [1.5, 2.5, 3.5]
    assert "fog -v 1 -a 1.50,2.50,3.50 -b 5.00,6.00,7.00 -c 1.00,1.00,1.00 -d 64 -f yb" in (
        capsys.readouterr().out)
    _command(fog, "fog -v 1 -r")
    assert fog.volumes[1] == FogVolume()
    _command(fog, "fog -v 2 -d 5")
    _command(fog, "fog -R")
    assert all(volume == FogVolume() for volume in fog.volumes)


@pytest.mark.parametrize("line, message", [
    ("fog -d 5", "volume not specified"),
    ("fog -v 8", "invalid volume index '8'"),
    ("fog -v 0 -a 1,2", "invalid coordinates '1,2'"),
    ("fog -v 0 -c red", "invalid color 'red'"),
    ("fog -v 0 -f top", "invalid value for softface 'top'"),
    ("fog -v 0 -x", "Unknown option: -x."),
    ("fog -v", "Missing argument to -v."),
    ("fog --print=1", "--print does not take an argument."),
])
def test_bad_options_say_why(capsys, line, message):
    fog = FogVolumes()
    _command(fog, line)
    assert message in capsys.readouterr().out
    assert all(volume == FogVolume() for volume in fog.volumes)


def test_the_fog_rows_follow_the_effects_as_the_shader_declares():
    import re
    from pathlib import Path

    from quake2.client.renderer.vulkan import world

    shader = (Path(world.__file__).parent / "shaders/world.comp").read_text()
    assert f"vec4 fog_volumes[{MAX_FOG_VOLUMES * FOG_VOLUME_ROWS}];" in shader
    assert re.search(r"effect_settings\[2\];\s+(//[^\n]*\n\s*)*vec4 fog_volumes", shader)
    assert world.NOISE_ROW == world.FOG_ROW + MAX_FOG_VOLUMES * FOG_VOLUME_ROWS
