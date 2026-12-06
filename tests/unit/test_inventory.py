"""The inventory screen: which items are listed, and how."""

from types import SimpleNamespace

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from tests.unit.shared_engine import engine
from quake2.client import inventory as cl_inventory, keyboard, main, screen
from quake2.client import state
from quake2.client.vid import vid
from quake2.shared.game_api import STAT_SELECTED_ITEM
from quake2.shared.limits import CS_ITEMS, MAX_ITEMS


def test_held_items_and_the_selected_ones_place():
    inventory = [0] * MAX_ITEMS
    for item in (3, 7, 9):
        inventory[item] = 1
    assert cl_inventory.held_items(inventory, 9) == ([3, 7, 9], 2)
    assert cl_inventory.held_items(inventory, 5) == ([3, 7, 9], 1)
    assert cl_inventory.held_items(inventory, -1) == ([3, 7, 9], 0)


def test_first_shown_keeps_the_selection_in_view():
    assert cl_inventory.first_shown(5, 4) == 0
    assert cl_inventory.first_shown(40, 20) == 11
    assert cl_inventory.first_shown(40, 39) == 23  # the last page
    assert cl_inventory.first_shown(40, 3) == 0


def test_draw_inventory_lists_the_items(monkeypatch):
    chars = []
    monkeypatch.setattr(vid, "draw_char_scaled", lambda x, y, ch, scale: chars.append((y, ch)))
    monkeypatch.setattr(vid, "draw_pic_scaled", lambda *args: None)
    monkeypatch.setattr(vid, "display", SimpleNamespace(width=640, height=480))
    monkeypatch.setattr(engine.client.screen, "hud_scale", lambda: 1.0)
    monkeypatch.setattr(engine.client.screen, "dirty_screen", lambda: None)
    keys = keyboard.Keys(engine.client)
    keys.bindings[256] = "use Shells"
    monkeypatch.setattr(engine.client, "keys", keys)
    monkeypatch.setattr(keyboard, "key_name", lambda key: "K")
    monkeypatch.setattr(engine.client.persistent, "realtime", 0)
    cl = state.ClientState()
    monkeypatch.setattr(engine.client, "level", cl)
    cl.inventory[1], cl.inventory[2] = 50, 3
    cl.configstrings[CS_ITEMS + 1] = "Shells"
    cl.configstrings[CS_ITEMS + 2] = "Grenades"
    cl.frame.player_state.stats[STAT_SELECTED_ITEM] = 1
    engine.client.inventory.draw_inventory()

    lines = {}
    for y, ch in chars:
        lines.setdefault(y, []).append(ch)
    rows = ["".join(chr(c & 127) for c in row) for _, row in sorted(lines.items())]
    assert rows[2:] == ["     K  50 Shells", "         3 Grenades"]
    selected, other = (row for _, row in sorted(lines.items())[2:])
    assert all(c < 128 for c in selected)  # the selected item in white
    assert all(c >= 128 for c in other)  # the others in the other color
