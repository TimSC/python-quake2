"""The packages' layers: what may import what.

- ``quake2.shared`` is what the game shares with the engine (Yamagi's
  src/common/shared/): it imports nothing else of the program when it is
  imported (``infostring`` prints through the engine, from inside a function).
- The game uses only itself, ``quake2.shared`` and its API (``gi``), as
  Yamagi's game library links only src/common/shared/.
- The server and the engine don't import the client (the engine reaches it
  through ``engine.client``), so a dedicated server doesn't need the window
  system.
"""

import ast
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "quake2"


def _module_level_imports(path: pathlib.Path) -> set[str]:
    """The quake2 modules a file imports when it is imported: not inside a
    function, nor under ``if TYPE_CHECKING``."""
    found: set[str] = set()

    def visit(nodes: list[ast.stmt]) -> None:
        for node in nodes:
            if isinstance(node, ast.ImportFrom) and node.module:
                found.update(f"{node.module}.{alias.name}" for alias in node.names)
            elif isinstance(node, ast.Import):
                found.update(alias.name for alias in node.names)
            elif isinstance(node, ast.If):
                if not (isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING"):
                    visit(node.body)
                visit(node.orelse)
            elif isinstance(node, (ast.ClassDef, ast.Try, ast.With)):
                visit(node.body)

    visit(ast.parse(path.read_text()).body)
    return {name for name in found if name.startswith("quake2.")}


def _modules(package: str) -> list[pathlib.Path]:
    return sorted((PACKAGE / package).rglob("*.py"))


def test_shared_imports_only_itself():
    for path in _modules("shared"):
        outside = {name for name in _module_level_imports(path)
                   if not name.startswith("quake2.shared.")}
        assert not outside, f"{path.name} imports {outside}"


def test_the_game_imports_only_itself_and_shared():
    for path in _modules("game"):
        tree = ast.parse(path.read_text())
        imported = {node.module for node in ast.walk(tree)
                    if isinstance(node, ast.ImportFrom) and node.module}
        imported |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import)
                     for alias in node.names}
        outside = {name for name in imported if name.startswith("quake2")
                   and not name.startswith(("quake2.game", "quake2.shared"))}
        assert not outside, f"game/{path.relative_to(PACKAGE / 'game')} imports {outside}"


def test_the_server_and_the_engine_do_not_import_the_client():
    for package in ("server", "engine"):
        for path in _modules(package):
            client = {name for name in _module_level_imports(path)
                      if name.startswith("quake2.client")}
            assert not client, f"{package}/{path.name} imports {client}"


def test_the_server_loads_without_the_window_system():
    # in a fresh interpreter, as the tests here have imported the client
    code = ("import sys\n"
            "import quake2.server.main, quake2.server.init, quake2.server.game_imports\n"
            "import quake2.engine.frame, quake2.platform.system\n"
            "loaded = [m for m in sys.modules if m.startswith(('quake2.client', 'pyglet'))]\n"
            "print(','.join(loaded))\n")
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                            text=True, check=True, env={**os.environ, "Q2PORT_NOMOUSE": "1"})
    assert result.stdout.strip() == ""
