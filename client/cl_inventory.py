"""The inventory screen (Yamagi's cl_inventory.c).

The server sends the player's item counts (``svc_inventory``); the screen
lists the items held, with the key bound to ``use <item>`` and the
selected item marked by a blinking cursor.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from client import cl_keyboard, cl_main, cl_screen
from client.header import keyboard as keyboard_h
from client.vid import vid
from common import movemsg, netchan
from common.header import shared
from common.shared import shared as shared_c

DISPLAY_ITEMS = 17


def parse_inventory() -> None:
    """Reads svc_inventory: how many of each item the player has."""
    for i in range(shared.MAX_ITEMS):
        cl_main.cl.inventory[i] = movemsg.MSG_ReadShort(netchan.net_message)


def high_bit(text: str) -> str:
    """The text in the console font's other color (each character with bit 7 set)."""
    return "".join(chr(ord(ch) | 128) for ch in text)


def _draw_string(x: int, y: int, text: str, scale: float) -> None:
    for ch in text:
        vid.Draw_CharScaled(x, y, ord(ch), scale)
        x = int(x + scale * 8)  # the C's int x


def held_items(inventory: list[int], selected: int) -> tuple[list[int], int]:
    """The items held, in order, and where the selected one is among them."""
    held = [item for item in range(shared.MAX_ITEMS) if inventory[item]]
    if not 0 <= selected < shared.MAX_ITEMS:
        return held, 0
    return held, sum(1 for item in held if item < selected)


def first_shown(count: int, selected_index: int) -> int:
    """The first of ``count`` held items to show, so the selected one is in view."""
    top = int(selected_index - DISPLAY_ITEMS / 2)
    if count - top < DISPLAY_ITEMS:
        top = count - DISPLAY_ITEMS
    return max(top, 0)


def _binding(command: str) -> str:
    """The name of the first key bound to ``command``, or ""."""
    for key in range(keyboard_h.K_LAST):
        bound = cl_keyboard.keys.bindings[key]
        if bound and not shared_c.Q_stricmp(bound, command):
            return cl_keyboard.key_name(key)
    return ""


def draw_inventory() -> None:
    cl = cl_main.cl
    scale = cl_screen.hud_scale()
    selected = cl.frame.player_state.stats[shared.STAT_SELECTED_ITEM]
    held, selected_index = held_items(cl.inventory, selected)
    top = first_shown(len(held), selected_index)

    x = int((vid.viddef.width - scale * 256) / 2)
    y = int((vid.viddef.height - scale * 240) / 2)
    # repaint everything next frame
    cl_screen.dirty_screen()
    vid.Draw_PicScaled(x, int(y + scale * 8), "inventory", scale)
    y = int(y + scale * 24)
    x = int(x + scale * 24)
    _draw_string(x, y, "hotkey ### item", scale)
    _draw_string(x, int(y + scale * 8), "------ --- ----", scale)
    y = int(y + scale * 16)
    for item in held[top:top + DISPLAY_ITEMS]:
        name = cl.configstrings[shared.CS_ITEMS + item]
        line = f"{_binding(f'use {name}')[:6]:>6} {cl.inventory[item]:3d} {name}"
        if item != selected:
            line = high_bit(line)
        elif (cl_main.cls.realtime * 10) & 1:
            # a blinking cursor by the selected item
            vid.Draw_CharScaled(int(x - scale * 8), y, 15, scale)
        _draw_string(x, y, line, scale)
        y = int(y + scale * 8)
