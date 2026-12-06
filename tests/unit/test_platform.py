"""The platform layer's helpers: options, the clock, directories and files."""

import pytest

from tests.unit.shared_engine import engine
from quake2.platform import system


@pytest.fixture
def platform(monkeypatch):
    fresh = system.Platform()
    monkeypatch.setattr(system, "platform", fresh)
    return fresh


def test_the_clock_starts_above_zero(platform):
    assert system.microseconds() >= 1000
    assert system.milliseconds() >= 1


def test_find_files(tmp_path):
    for name in ("pak0.pak", "pak1.pak", "readme.txt"):
        (tmp_path / name).write_bytes(b"")
    assert sorted(system.find_files(f"{tmp_path}/*.pak")) == [f"{tmp_path}/pak0.pak",
                                                              f"{tmp_path}/pak1.pak"]
    assert len(system.find_files(f"{tmp_path}/*.*")) == 3
    assert system.find_files(f"{tmp_path}/missing/*") == []


def test_home_dir(tmp_path, monkeypatch, platform):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert system.home_dir() == f"{tmp_path}/.yq2py/" and (tmp_path / ".yq2py").is_dir()


def test_custom_cfgdir(tmp_path, monkeypatch, platform):
    monkeypatch.setenv("HOME", str(tmp_path))
    system.set_custom_cfgdir(".q2test")
    assert system.home_dir() == f"{tmp_path}/.q2test/"


def test_file_helpers(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_bytes(b"x")
    assert system.rename(str(a), str(b)) and b.exists()
    assert not system.rename(str(a), str(b))
    system.remove(str(b))
    system.remove(str(b))  # already gone: fine
    folder = tmp_path / "save"
    folder.mkdir()
    (folder / "game.ssv").write_bytes(b"")
    system.remove_dir(str(folder))
    assert not folder.exists()
    assert system.realpath(str(tmp_path)) == str(tmp_path.resolve())


@pytest.mark.parametrize("argv, message", [
    (["main.py", "-datadir"], "-datadir needs an argument"),
    (["main.py", "-datadir", "/no/such/dir"], "-datadir /no/such/dir could not be found"),
    (["main.py", "-cfgdir"], "-cfgdir needs an argument"),
])
def test_bad_options(argv, message, capsys, platform):
    assert not system._parse_options(engine, argv)
    assert capsys.readouterr().out.strip() == message


def test_options(tmp_path, platform, monkeypatch):
    monkeypatch.setattr(engine.filesystem, "datadir", "")
    assert system._parse_options(engine, ["main.py", "-datadir", str(tmp_path), "-cfgdir", "x"])
    assert engine.filesystem.datadir == str(tmp_path.resolve())
    assert platform.cfgdir == "x" and platform.custom_cfgdir
