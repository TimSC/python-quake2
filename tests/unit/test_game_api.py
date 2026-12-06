"""The tables between the server and the game: each side fills all of its own."""

import dataclasses

# imported the way the game imports the server (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.game import api, main
from quake2.server import main as server_main
from quake2.shared import rand
from tests.unit.shared_engine import engine


def test_the_server_fills_every_import():
    imports = engine.server.game_interface._game_imports()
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


def test_the_game_has_its_own_random_numbers(monkeypatch):
    # As Yamagi's game library: its own copy of rand.c, fresh each time the
    # library is loaded and seeded by GetGameAPI, so its numbers start the
    # same whatever the engine has drawn (the C's first seeded numbers, as
    # test_rand checks them)
    monkeypatch.setattr(main.game, "exports", api.GameExports())
    monkeypatch.setattr(main.game, "gi", main.game.gi)
    monkeypatch.setattr(main.game, "random", main.game.random)
    rand.randk()  # the engine draws first
    first_numbers = [1232907477, 60243072, 924983441]
    for _ in range(2):  # each load starts again
        main.get_game_api(api.GameImports())
        assert main.game.random is not rand.generator()
        assert [main.game.random.randk() for _ in range(3)] == first_numbers
