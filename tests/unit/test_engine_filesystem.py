"""The engine's file system on a temporary game directory: a pak and loose
files, the search order, names, listings, handles and the mods."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.engine import filesystem
from tests.unit.shared_engine import engine
from q2data import archives


def cvar(value=""):
    return SimpleNamespace(string=value, value=float(value) if value else 0.0)


@pytest.fixture
def fs(tmp_path, monkeypatch):
    printed = []
    monkeypatch.setattr(filesystem.printing, "printf",
                        lambda fmt, *a: printed.append(fmt % a if a else fmt))
    base = tmp_path / "baseq2"
    (base / "maps").mkdir(parents=True)
    (base / "pak0.pak").write_bytes(archives.write_pak({
        "maps/base1.bsp": b"from the pak",
        "pics/Colormap.pcx": b"palette",
    }))
    (base / "maps" / "base1.bsp").write_bytes(b"loose")
    (base / "maps" / "mine.bsp").write_bytes(b"my map")
    (base / "config.cfg").write_bytes(b"bind x y\n")
    model = filesystem.EngineFileSystem(engine)
    model.game = cvar()
    model.debug = cvar("0")
    model._add_dir_to_search_path(str(base), False)
    model.printed = printed
    model.base = base
    return model


def test_the_pak_comes_before_the_directory(fs):
    size, data = fs.load_file("maps/base1.bsp")
    assert (size, data) == (12, b"from the pak") and fs.file_from_protected_pak
    assert fs.load_file("maps/mine.bsp") == (6, b"my map") and not fs.file_from_protected_pak
    assert fs.load_file("maps/none.bsp") == (-1, None)
    assert fs.gamedir == str(fs.base)
    assert any("Added packfile" in line for line in fs.printed)


def test_add_pack_mounts_ahead_and_remove_pack_restores(fs, tmp_path):
    media = tmp_path / "q2rtx_media.pkz"
    media.write_bytes(archives.write_zip({
        "maps/base1.bsp": b"from the media pack",
        "env/inscatter_stroggos.dds": b"lut",
    }))
    search = fs.add_pack(str(media))
    assert search is not None
    # the media pack shadows pak0, and adds a file only it has
    assert fs.load_file("maps/base1.bsp")[1] == b"from the media pack"
    assert fs.load_file("env/inscatter_stroggos.dds")[1] == b"lut"
    fs.remove_pack(search)
    # unmounted: pak0 again, and the media pack's file is gone
    assert fs.load_file("maps/base1.bsp")[1] == b"from the pak"
    assert fs.load_file("env/inscatter_stroggos.dds") == (-1, None)


def test_add_pack_rejects_what_is_not_a_readable_archive(fs, tmp_path):
    assert fs.add_pack(str(tmp_path / "missing.pkz")) is None
    notes = tmp_path / "notes.txt"
    notes.write_bytes(b"hello")
    assert fs.add_pack(str(notes)) is None
    # an empty or broken pack is not fatal here, as it is in a game directory
    (tmp_path / "empty.pkz").write_bytes(b"")
    (tmp_path / "broken.pak").write_bytes(b"PACK")
    assert fs.add_pack(str(tmp_path / "empty.pkz")) is None
    assert fs.add_pack(str(tmp_path / "broken.pak")) is None


def test_names_are_cleaned_and_matched_without_case(fs):
    assert fs.load_file("./maps//mine.bsp")[1] == b"my map"
    assert fs.load_file("/config.cfg")[1] == b"bind x y\n"
    size, f = fs.open_file("PICS/COLORMAP.PCX")
    # the handle keeps the pack's own case (save games name the maps' files by it)
    assert size == 7 and fs.filename_for_handle(f) == "pics/Colormap.pcx"
    fs.close_file(f)
    assert all(handle.file is None for handle in fs.handles)


def test_reading_in_parts(fs):
    size, f = fs.open_file("config.cfg")
    assert fs.read(4, f) == b"bind" and fs.read_chunks(2, 2, f) == b" x y"
    # the end: what there is, no error
    assert fs.read_chunks(10, 3, f) == b"\n"
    fs.close_file(f)


def test_the_listing(fs):
    found = fs.list_files("maps/*.bsp", 0, 0)
    # once each, the pak's first
    assert found == ["maps/base1.bsp", "maps/mine.bsp"]


def test_the_mods(fs, tmp_path):
    for mod in ("zzz", "xatrix", "nopak"):
        (tmp_path / mod).mkdir()
    for mod in ("zzz", "xatrix"):
        (tmp_path / mod / "pak0.pak").write_bytes(archives.write_pak({"a": b"1"}))
    fs.raw_paths = [filesystem.RawPath(str(tmp_path))]
    assert fs.list_mods() == ["baseq2", "xatrix", "zzz"]


def test_links(fs, monkeypatch):
    args = ["link", "maps/", "other/"]
    monkeypatch.setattr(engine.commands, "argc", lambda: len(args))
    monkeypatch.setattr(engine.commands, "arg", lambda i: args[i])
    fs.link_command()
    assert [(link.from_, link.to) for link in fs.links] == [("maps/", "other/")]
    args[2] = ""
    fs.link_command()
    assert fs.links == []


def test_the_next_path(fs):
    paths = []
    path = None
    while (path := fs.next_path(path)) is not None:
        paths.append(path)
    assert paths == [str(fs.base), str(fs.base)]  # the game directory, then its search path
