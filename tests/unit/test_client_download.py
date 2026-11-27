"""The client's download checks: refused names, player files and model skins."""

import pytest

# imported the way the game imports the client (through the platform layer)
import backends.unix.system  # noqa: F401
from client import cl_download, cl_main
from client.header import client as client_h
from common.header import shared
from q2data import md2

from .builders import cube_model


@pytest.mark.parametrize("name", ["../x.pcx", "/etc/passwd", "c:x", ".hidden", "game.so",
                                  "x.dll", "lib.dylib"])
def test_refused_names(name):
    assert cl_download.refused(name)


def test_allowed_name():
    assert cl_download.refused("players/male/grunt.pcx") is None


@pytest.fixture
def requests(monkeypatch):
    """check_or_download recording each name; the ones in `missing` start a download."""
    asked = []
    state = {"missing": set()}

    def check(name):
        asked.append(name)
        return name not in state["missing"]
    monkeypatch.setattr(cl_download, "check_or_download", check)
    monkeypatch.setattr(cl_download, "precacher", cl_download.Precacher())
    monkeypatch.setattr(cl_main, "cl", client_h.client_state_t())
    return asked, state


def test_player_files_resume_after_a_download(requests):
    asked, state = requests
    cl_main.cl.configstrings[shared.CS_PLAYERSKINS + 1] = "bob\\female/athena"
    state["missing"] = {"players/female/weapon.pcx"}
    precacher = cl_download.precacher
    precacher.check = shared.CS_PLAYERSKINS
    assert not cl_download._check_player_files()
    assert asked == ["players/female/tris.md2", "players/female/weapon.md2",
                     "players/female/weapon.pcx"]
    # the download done, the checks go on from the next file
    state["missing"] = set()
    assert cl_download._check_player_files()
    assert asked[3:] == ["players/female/athena.pcx", "players/female/athena_i.pcx"]
    assert precacher.check == cl_download.ENV_CNT


def test_model_skins_are_checked(requests, monkeypatch):
    asked, _ = requests
    model = md2.write_md2(cube_model(skins=("models/a/one.pcx", "models/a/two.pcx")))
    monkeypatch.setattr(cl_download.filesystem, "FS_LoadFile",
                        lambda name: (len(model), model) if name == "models/a/tris.md2"
                        else (-1, None))
    monkeypatch.setattr(cl_download.download, "CL_PendingHTTPDownloads", lambda: False)
    monkeypatch.setattr(cl_download.context.server, "cvars",
                        type("Cvars", (), {"allow_download_models": type("C", (), {"value": 1})}))
    cl_main.cl.configstrings[shared.CS_MODELS + 2] = "models/a/tris.md2"
    cl_main.cl.configstrings[shared.CS_MODELS + 3] = "*1"
    cl_main.cl.configstrings[shared.CS_MODELS + 4] = "models/b/tris.md2"
    cl_download.precacher.check = shared.CS_MODELS + 2
    assert cl_download._check_models()
    assert asked == ["models/a/tris.md2", "models/a/one.pcx", "models/a/two.pcx",
                     "models/b/tris.md2"]
