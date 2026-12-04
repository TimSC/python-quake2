"""The inventory screen: which items are listed, and how."""

from types import SimpleNamespace

# imported the way the game imports the client (through the platform layer)
import backends.unix.system  # noqa: F401
from client import cl_inventory, cl_keyboard, cl_main, cl_screen
from client.header import client as client_h
from client.vid import vid
from common.header import shared


def test_held_items_and_the_selected_ones_place():
    inventory = [0] * shared.MAX_ITEMS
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
    monkeypatch.setattr(cl_screen, "hud_scale", lambda: 1.0)
    monkeypatch.setattr(cl_screen, "dirty_screen", lambda: None)
    keys = cl_keyboard.Keys()
    keys.bindings[256] = "use Shells"
    monkeypatch.setattr(cl_keyboard, "keys", keys)
    monkeypatch.setattr(cl_keyboard, "key_name", lambda key: "K")
    monkeypatch.setattr(cl_main.cls, "realtime", 0)
    cl = client_h.ClientState()
    monkeypatch.setattr(cl_main, "cl", cl)
    cl.inventory[1], cl.inventory[2] = 50, 3
    cl.configstrings[shared.CS_ITEMS + 1] = "Shells"
    cl.configstrings[shared.CS_ITEMS + 2] = "Grenades"
    cl.frame.player_state.stats[shared.STAT_SELECTED_ITEM] = 1
    cl_inventory.draw_inventory()

    lines = {}
    for y, ch in chars:
        lines.setdefault(y, []).append(ch)
    rows = ["".join(chr(c & 127) for c in row) for _, row in sorted(lines.items())]
    assert rows[2:] == ["     K  50 Shells", "         3 Grenades"]
    selected, other = (row for _, row in sorted(lines.items())[2:])
    assert all(c < 128 for c in selected)  # the selected item in white
    assert all(c >= 128 for c in other)  # the others in the other color
