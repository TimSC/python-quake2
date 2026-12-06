"""The client's download checks: refused names, player files and model skins."""

import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.client import download, main
from quake2.client import state as client_h
from quake2.engine import shared
from q2data import md2

from tests.q2data.builders import cube_model


@pytest.mark.parametrize("name", ["../x.pcx", "/etc/passwd", "c:x", ".hidden", "game.so",
                                  "x.dll", "lib.dylib"])
def test_refused_names(name):
    assert download.refused(name)


def test_allowed_name():
    assert download.refused("players/male/grunt.pcx") is None


@pytest.fixture
def requests(monkeypatch):
    """check_or_download recording each name; the ones in `missing` start a download."""
    asked = []
    state = {"missing": set()}

    def check(name):
        asked.append(name)
        return name not in state["missing"]
    monkeypatch.setattr(download.Precacher, "check_or_download", lambda self, name: check(name))
    monkeypatch.setattr(main.client, "precacher", download.Precacher(main.client))
    level = client_h.ClientState()
    monkeypatch.setattr(main.client, "level", level)
    return asked, state


def test_player_files_resume_after_a_download(requests):
    asked, state = requests
    main.client.level.configstrings[shared.CS_PLAYERSKINS + 1] = "bob\\female/athena"
    state["missing"] = {"players/female/weapon.pcx"}
    precacher = main.client.precacher
    precacher.check = shared.CS_PLAYERSKINS
    assert not main.client.precacher._check_player_files()
    assert asked == ["players/female/tris.md2", "players/female/weapon.md2",
                     "players/female/weapon.pcx"]
    # the download done, the checks go on from the next file
    state["missing"] = set()
    assert main.client.precacher._check_player_files()
    assert asked[3:] == ["players/female/athena.pcx", "players/female/athena_i.pcx"]
    assert precacher.check == download.ENV_CNT


def test_model_skins_are_checked(requests, monkeypatch):
    asked, _ = requests
    model = md2.write_md2(cube_model(skins=("models/a/one.pcx", "models/a/two.pcx")))
    monkeypatch.setattr(download.filesystem, "load_file",
                        lambda name: (len(model), model) if name == "models/a/tris.md2"
                        else (-1, None))
    monkeypatch.setattr(main.client.http_downloads, "pending", lambda: False)
    monkeypatch.setattr(download.server_main.server, "cvars",
                        type("Cvars", (), {"allow_download_models": type("C", (), {"value": 1})}))
    main.client.level.configstrings[shared.CS_MODELS + 2] = "models/a/tris.md2"
    main.client.level.configstrings[shared.CS_MODELS + 3] = "*1"
    main.client.level.configstrings[shared.CS_MODELS + 4] = "models/b/tris.md2"
    main.client.precacher.check = shared.CS_MODELS + 2
    assert main.client.precacher._check_models()
    assert asked == ["models/a/tris.md2", "models/a/one.pcx", "models/a/two.pcx",
                     "models/b/tris.md2"]
