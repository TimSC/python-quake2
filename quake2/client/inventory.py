"""The inventory screen (Yamagi's cl_inventory.c).

The server sends the player's item counts (``svc_inventory``); the screen
lists the items held, with the key bound to ``use <item>`` and the
selected item marked by a blinking cursor.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from typing import TYPE_CHECKING

from quake2.client import key_numbers
from quake2.client import keyboard as cl_keyboard
from quake2.client.vid import vid
from quake2.engine.engine import engine
from quake2.shared import text as stringlib
from quake2.shared.game_api import STAT_SELECTED_ITEM
from quake2.shared.limits import CS_ITEMS, MAX_ITEMS

if TYPE_CHECKING:
    from quake2.client.main import Client

DISPLAY_ITEMS = 17


def high_bit(text: str) -> str:
    """The text in the console font's other color (each character with bit 7 set)."""
    return "".join(chr(ord(ch) | 128) for ch in text)


def _draw_string(x: int, y: int, text: str, scale: float) -> None:
    for ch in text:
        vid.draw_char_scaled(x, y, ord(ch), scale)
        x = int(x + scale * 8)  # the C's int x


def held_items(inventory: list[int], selected: int) -> tuple[list[int], int]:
    """The items held, in order, and where the selected one is among them."""
    held = [item for item in range(MAX_ITEMS) if inventory[item]]
    if not 0 <= selected < MAX_ITEMS:
        return held, 0
    return held, sum(1 for item in held if item < selected)


def first_shown(count: int, selected_index: int) -> int:
    """The first of ``count`` held items to show, so the selected one is in view."""
    top = int(selected_index - DISPLAY_ITEMS / 2)
    if count - top < DISPLAY_ITEMS:
        top = count - DISPLAY_ITEMS
    return max(top, 0)


class Inventory:
    """The inventory screen: the item counts the server sent, drawn."""

    def __init__(self, client: "Client") -> None:
        self.client = client

    def parse_inventory(self) -> None:
        """Reads svc_inventory: how many of each item the player has."""
        for i in range(MAX_ITEMS):
            self.client.level.inventory[i] = engine.net_message.read_short()

    def _binding(self, command: str) -> str:
        """The name of the first key bound to ``command``, or ""."""
        for key in range(key_numbers.K_LAST):
            bound = self.client.keys.bindings[key]
            if bound and stringlib.caseless_equal(bound, command):
                return cl_keyboard.key_name(key)
        return ""

    def draw_inventory(self) -> None:
        cl = self.client.level
        scale = self.client.screen.hud_scale()
        selected = cl.frame.player_state.stats[STAT_SELECTED_ITEM]
        held, selected_index = held_items(cl.inventory, selected)
        top = first_shown(len(held), selected_index)

        x = int((vid.display.width - scale * 256) / 2)
        y = int((vid.display.height - scale * 240) / 2)
        # repaint everything next frame
        self.client.screen.dirty_screen()
        vid.draw_pic_scaled(x, int(y + scale * 8), "inventory", scale)
        y = int(y + scale * 24)
        x = int(x + scale * 24)
        _draw_string(x, y, "hotkey ### item", scale)
        _draw_string(x, int(y + scale * 8), "------ --- ----", scale)
        y = int(y + scale * 16)
        for item in held[top:top + DISPLAY_ITEMS]:
            name = cl.configstrings[CS_ITEMS + item]
            line = f"{self._binding(f'use {name}')[:6]:>6} {cl.inventory[item]:3d} {name}"
            if item != selected:
                line = high_bit(line)
            elif (self.client.persistent.realtime * 10) & 1:
                # a blinking cursor by the selected item
                vid.draw_char_scaled(int(x - scale * 8), y, 15, scale)
            _draw_string(x, y, line, scale)
            y = int(y + scale * 8)
