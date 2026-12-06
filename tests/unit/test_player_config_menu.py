"""The player setup menu: finding the models and skins, and the rate."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.client import main
from quake2.client.menu import player_config
from tests.unit.shared_engine import engine
from quake2.engine.cvars import CvarRegistry

FILES = {
    "players/*": ["players/cyborg/tris.md2", "players/female/a.pcx", "players/male/tris.md2",
                  "players/zed/x.pcx", "players/empty/readme.txt"],
    "players/male/*.pcx": ["players/male/grunt.pcx", "players/male/grunt_i.pcx",
                           "players/male/noicon.pcx", "players/male/Cipher.pcx",
                           "players/male/cipher_i.pcx", "players/male/sub/deep.pcx"],
    "players/male/*.png": ["players/male/viper.png", "players/male/viper_i.png"],
    "players/cyborg/*.pcx": ["players/cyborg/ps9000.pcx", "players/cyborg/ps9000_i.pcx"],
}


@pytest.fixture
def files(monkeypatch):
    def list_files(pattern, *_):
        found = FILES.get(pattern, [])
        return list(found)
    monkeypatch.setattr(engine.filesystem, "list_files", list_files)
    monkeypatch.setattr(engine.filesystem, "file_exists",
                        lambda path: path.endswith("tris.md2") and "female" not in path)


def test_directories_male_and_female_first_but_the_last(files):
    # the C sorts all but the last directory
    assert player_config.player_directories(engine.filesystem) == [
        "players/male", "players/female", "players/cyborg", "players/zed", "players/empty"]


def test_skins_need_an_icon(files):
    # Cipher's icon is cipher_i.pcx: the C's names are case sensitive
    assert player_config.model_skins(engine.filesystem, "players/male") == ["grunt", "viper"]
    assert player_config.model_skins(engine.filesystem, "players/female") == []  # no tris.md2


def test_scan_keeps_the_models_with_skins(files):
    menu = player_config.PlayerConfigMenu(engine.client)
    assert menu.scan()
    assert menu.models == ["male", "cyborg"]
    assert menu.skins == [["grunt", "viper"], ["ps9000"]]
    menu.model.curvalue, menu.skin.curvalue = 1, 0
    assert menu.selected() == ("cyborg", "ps9000")
    menu.skin.curvalue = 5
    assert menu.selected() == ("cyborg", None)


@pytest.mark.parametrize(("rate", "index"), [(2500, 0), (25000, 4), (8000, 5), (0, 5)])
def test_rate_index(monkeypatch, rate, index):
    registry = CvarRegistry()
    registry.get("rate", str(rate), 0)
    # any other rate is "User defined" (the port showed T1/LAN)
    assert player_config.current_rate_index(registry) == index
    assert player_config.RATE_NAMES[index]
