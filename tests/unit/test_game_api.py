"""The tables between the server and the game: each side fills all of its own."""

import dataclasses

# imported the way the game imports the server (through the platform layer)
import backends.unix.system  # noqa: F401
from game import api, g_main
from server import sv_game


def test_the_server_fills_every_import():
    imports = sv_game._game_imports()
    assert [f.name for f in dataclasses.fields(imports) if getattr(imports, f.name) is None] == []


def test_the_game_fills_every_entry_point(monkeypatch):
    monkeypatch.setattr(g_main, "glob", api.GameExports())
    monkeypatch.setattr(g_main, "gi", g_main.gi)  # GetGameAPI replaces it
    exports = g_main.get_game_api(api.GameImports())
    assert exports.api_version == api.GAME_API_VERSION
    data = {"edicts", "edict_size", "num_edicts", "max_edicts", "api_version"}
    missing = [f.name for f in dataclasses.fields(exports)
               if f.name not in data and not callable(getattr(exports, f.name))]
    assert missing == []
