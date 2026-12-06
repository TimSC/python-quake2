"""The tables between the server and the game: each side fills all of its own."""

import dataclasses

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.game import api, main
from quake2.server import game_imports


def test_the_server_fills_every_import():
    imports = game_imports._game_imports()
    assert [f.name for f in dataclasses.fields(imports) if getattr(imports, f.name) is None] == []


def test_the_game_fills_every_entry_point(monkeypatch):
    monkeypatch.setattr(main.game, "exports", api.GameExports())
    monkeypatch.setattr(main.game, "gi", main.game.gi)  # GetGameAPI replaces it
    exports = main.get_game_api(api.GameImports())
    assert exports.api_version == api.GAME_API_VERSION
    data = {"edicts", "edict_size", "num_edicts", "max_edicts", "api_version"}
    missing = [f.name for f in dataclasses.fields(exports)
               if f.name not in data and not callable(getattr(exports, f.name))]
    assert missing == []
