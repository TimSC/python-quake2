"""The menu framework: menus of items, and drawing them (Yamagi's qmenu.c).

A menu (``MenuFramework``) is a list of items: actions, sliders, list and
spin controls, text fields, separators and pictures. ``draw_menu`` draws
one, with the cursor and the status bar; the menus in ``menu.py`` build
them and handle their keys. The positions are in the 320x240 menu space,
scaled by ``cl_screen.menu_scale()``.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import IntEnum, IntFlag
from itertools import takewhile
from typing import TYPE_CHECKING, Any

from quake2.client import key_numbers as kb
from quake2.client.input import sdl2
from quake2.client.vid import vid
from quake2.engine import printing
from quake2.platform import system
from quake2.shared import vectors
from quake2.shared.text import delete, insert, is_digits

if TYPE_CHECKING:
    from quake2.client.main import Client
    from quake2.engine.cvars import CvarRegistry

RCOLUMN_OFFSET = 16
LCOLUMN_OFFSET = -16
MAX_ITEMS = 64
FIELD_SIZE = 80  # the C's field buffer
SLIDER_RANGE = 10  # the slider's width, in characters at scale 1
CLIPBOARD_SIZE = 256

MENU_IN_SOUND = "misc/menu1.wav"
MENU_MOVE_SOUND = "misc/menu2.wav"
MENU_OUT_SOUND = "misc/menu3.wav"


class ItemType(IntEnum):
    SLIDER = 0
    LIST = 1
    ACTION = 2
    SPINCONTROL = 3
    SEPARATOR = 4
    FIELD = 5
    BITMAP = 6


class ItemFlags(IntFlag):
    LEFT_JUSTIFY = 0x01
    GRAYED = 0x02
    NUMBERS_ONLY = 0x04
    HIGHLIGHT_IF_FOCUS = 0x08
    INACTIVE = 0x10  # the cursor skips it


class KeyFilter(IntEnum):
    """Which bindings a key menu shows."""

    ALL = 0
    KEYBOARD_MOUSE = 1
    CONTROLLER = 2
    CONTROLLER_ALT = 3


Hook = Callable[[Any], Any] | None
KeyHook = Callable[[Any, int], Any] | None  # handles a key; returns a sound


# eq=False: items and their menu point at each other, and are compared by
# identity
@dataclass(slots=True, eq=False)
class MenuFramework:
    x: int = 0
    y: int = 0
    cursor: int = 0
    items: list[Any] = field(default_factory=list)
    banner: str | None = None
    statusbar: str | None = None
    draw: Hook = None  # draws the menu (the menus' own function)
    key: KeyHook = None  # handles a key; returns a sound
    close: Hook = None
    cursordraw: Hook = None

    def clear(self) -> None:
        """Back to an empty menu."""
        self.__init__()  # type: ignore[misc]


@dataclass(slots=True, eq=False)
class MenuItem:
    """What every item has. ``x`` and ``y`` are from the menu's position."""

    type: int = 0
    name: str | None = None
    x: int = 0
    y: int = 0
    parent: MenuFramework | None = None
    cursor_offset: int = 0
    localdata: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    flags: int = 0
    statusbar: str | None = None
    callback: Hook = None  # when it's chosen or changed
    statusbarfunc: Hook = None  # draws the status bar instead of statusbar
    ownerdraw: Hook = None
    cursordraw: Hook = None

    def position(self) -> tuple[int, int]:
        """Where it is on the screen (in menu space)."""
        assert self.parent is not None
        return self.parent.x + self.x, self.parent.y + self.y


@dataclass(slots=True, eq=False)
class Bitmap(MenuItem):
    focuspic: str | None = None  # the picture while it has the cursor
    width: int = 0
    height: int = 0


@dataclass(slots=True, eq=False)
class Field(MenuItem):
    buffer: str = ""
    cursor: int = 0
    length: int = 0
    visible_length: int = 0


@dataclass(slots=True, eq=False)
class Slider(MenuItem):
    cvar: str | None = None
    minvalue: float = 0.0
    maxvalue: float = 0.0
    slidestep: float = 0.0
    printformat: str | None = None
    abs: bool = False  # slides the cvar's absolute value, keeping its sign


@dataclass(slots=True, eq=False)
class ListItem(MenuItem):
    """A list or spin control: one of ``itemnames`` (up to a None, if any)."""

    curvalue: int = 0
    itemnames: Sequence[str | None] | None = None


@dataclass(slots=True, eq=False)
class Action(MenuItem):
    pass


@dataclass(slots=True, eq=False)
class Separator(MenuItem):
    pass


@dataclass(slots=True, eq=False)
class Popup:
    """A message box over a menu, for a while (endtime 0: until closed)."""

    string: str | None = None
    endtime: int = 0

    def clear(self) -> None:
        self.string = None
        self.endtime = 0


def clamp_cvar(low: float, high: float, value: float) -> float:
    return vectors.clamp(value, low, high)


def item_names(item: ListItem) -> list[str]:
    """A list item's names (the menus' lists end with a None, as the C's)."""
    return list(takewhile(lambda name: name is not None,
                          item.itemnames or ()))  # type: ignore[misc]


def _blink() -> int:
    """1 or 0, changing every 250 ms: the cursors' blink."""
    return int(system.milliseconds() / 250) & 1


# --- text and boxes


def text_size(text: str) -> tuple[int, int]:
    """The widest line and the number of lines (a last line without \\n counts)."""
    lines = text.split("\n")
    height = len(lines) - (1 if lines[-1] == "" else 0)
    return max(len(line) for line in lines), height


# --- the items


def init_field(item: Field, text: str | None, length: int, visible: int) -> None:
    """Sets up a text field of length characters, visible of them shown."""
    length = min(max(length, 1), FIELD_SIZE)
    visible = min(max(visible, 1), length)
    item.buffer = ""
    # text that doesn't fit, or isn't a number in a numbers field, is dropped
    if text is not None and len(text) < length and not (
            item.flags & ItemFlags.NUMBERS_ONLY and not is_digits(text)):
        item.buffer = text
    item.length = length
    item.visible_length = visible
    item.cursor = len(item.buffer)


def reset_field_cursor(menu: MenuFramework) -> None:
    """Puts the cursor of the field the menu's cursor is on at its end."""
    item = item_at_cursor(menu)
    if item and item.type == ItemType.FIELD:
        item.cursor = len(item.buffer)


def _insert(item: Field, text: str) -> None:
    item.buffer, added = insert(item.buffer, text, item.cursor, item.length)
    item.cursor += added


def slide_slider(item: Slider, direction: int, cvars: "CvarRegistry") -> bool:
    """Moves a slider a step; False at its end (or without a cvar)."""
    if not item.cvar:
        return False
    step = item.slidestep or 0.1
    value = cvars.value(item.cvar)
    sign = 1.0
    if item.abs and value < 0:
        value = -value
        sign = -1.0
    direction = -1 if direction <= 0 else 1
    if (value == item.minvalue and direction == -1) or (value == item.maxvalue and direction == 1):
        return False
    value += direction * step
    cvars.set_value(item.cvar, clamp_cvar(item.minvalue, item.maxvalue, value) * sign)
    if item.callback:
        item.callback(item)
    return True


def slide_list(item: ListItem, direction: int) -> bool:
    """Moves a spin control to the next or previous name; False at the end."""
    names = item_names(item)
    if not names:
        return False
    if not 0 <= item.curvalue < len(names):
        item.curvalue = 0
    else:
        direction = -1 if direction <= 0 else 1
        if (item.curvalue == 0 and direction == -1) or (
                item.curvalue == len(names) - 1 and direction == 1):
            return False
        item.curvalue += direction
    if item.callback:
        item.callback(item)
    return True


def selected_name(item: ListItem) -> str:
    names = item_names(item)
    if not names:
        return "(empty)"
    if not 0 <= item.curvalue < len(names):
        return "(invalid)"
    return names[item.curvalue]


# --- the menu


def add_item(menu: MenuFramework, item: MenuItem) -> None:
    if len(menu.items) < MAX_ITEMS:
        menu.items.append(item)
        item.parent = menu


def item_at_cursor(menu: MenuFramework | None) -> Any:
    if menu is None or not 0 <= menu.cursor < len(menu.items):
        return None
    return menu.items[menu.cursor]


def _selectable(item: MenuItem | None) -> bool:
    return item is not None and item.type != ItemType.SEPARATOR and not (
        item.flags & ItemFlags.INACTIVE)


def adjust_cursor(menu: MenuFramework, direction: int) -> None:
    """Moves the cursor in a direction until it's on an item it can be on."""
    if _selectable(item_at_cursor(menu)):
        return
    for _ in range(len(menu.items)):
        if _selectable(item_at_cursor(menu)):
            break
        menu.cursor += direction
        if menu.cursor >= len(menu.items):
            menu.cursor = 0
        if menu.cursor < 0:
            menu.cursor = len(menu.items) - 1


def set_status_bar(menu: MenuFramework, text: str | None) -> None:
    menu.statusbar = text


def select_item(menu: MenuFramework) -> bool:
    """Runs the cursor's item's callback; False if it has none."""
    item = item_at_cursor(menu)
    if item.callback:
        item.callback(item)
        return True
    return False


def slide_item(menu: MenuFramework, direction: int, cvars: "CvarRegistry") -> bool:
    """Slides the cursor's slider or spin control."""
    item = item_at_cursor(menu)
    if not item:
        return False
    if item.type == ItemType.SLIDER:
        return slide_slider(item, direction, cvars)
    if item.type == ItemType.SPINCONTROL:
        return slide_list(item, direction)
    return False


class MenuWidgets:
    """The menus' drawing, at the menu scale, and the widgets' keys and
    popups, at the client's time."""

    def __init__(self, client: "Client") -> None:
        self.engine = client.engine
        self.client = client
        # each item type's drawing
        self.draw_item: dict[int, Callable[[Any], None]] = {
            ItemType.FIELD: self._draw_field,
            ItemType.SLIDER: self._draw_slider,
            ItemType.LIST: self._draw_list,
            ItemType.SPINCONTROL: self._draw_spin_control,
            ItemType.BITMAP: self._draw_bitmap,
            ItemType.ACTION: self._draw_action,
            ItemType.SEPARATOR: self._draw_separator,
        }

    def popup_active(self, popup: Popup) -> bool:
        now = self.client.persistent.realtime
        return bool(popup.string) and (popup.endtime <= 0 or popup.endtime >= now)

    def close_popup(self, popup: Popup) -> None:
        popup.endtime = self.client.persistent.realtime - 1

    def start_popup(self, popup: Popup, string: str, lifetime: int) -> None:
        """Shows a popup, for lifetime milliseconds (0 or less: until closed)."""
        popup.string = string
        popup.endtime = 0 if lifetime <= 0 else self.client.persistent.realtime + lifetime

    def draw_character(self, cx: float, cy: float, num: int) -> None:
        """A character at a position in 320x240, centred on a larger screen."""
        scale = self.client.screen.menu_scale()
        vid.draw_char_scaled(cx + (int(vid.display.width - 320 * scale) >> 1),
                            cy + (int(vid.display.height - 240 * scale) >> 1), num, scale)

    def draw_string(self, x: float, y: float, string: str) -> None:
        scale = self.client.screen.menu_scale()
        for i, c in enumerate(string):
            vid.draw_char_scaled(x + i * 8 * scale, y * scale, ord(c), scale)

    def draw_string_dark(self, x: float, y: float, string: str) -> None:
        """A string in the font's other colour."""
        scale = self.client.screen.menu_scale()
        for i, c in enumerate(string):
            vid.draw_char_scaled(x + i * 8 * scale, y * scale, ord(c) + 128, scale)

    def draw_string_r2l(self, x: float, y: float, string: str) -> None:
        """A string ending at x."""
        scale = self.client.screen.menu_scale()
        for i, c in enumerate(reversed(string)):
            vid.draw_char_scaled(x - i * 8 * scale, y * scale, ord(c), scale)

    def draw_string_r2l_dark(self, x: float, y: float, string: str) -> None:
        scale = self.client.screen.menu_scale()
        for i, c in enumerate(reversed(string)):
            vid.draw_char_scaled(x - i * 8 * scale, y * scale, ord(c) + 128, scale)

    def draw_text_box(self, x: int, y: int, width: int, lines: int) -> None:
        """The font's box around width characters by lines (corners 1-9 as a keypad)."""
        scale = self.client.screen.menu_scale()

        def column(cx: int, top: int, side: int, bottom: int) -> None:
            cy = y
            self.draw_character(cx * scale, cy * scale, top)
            for _ in range(lines):
                cy += 8
                self.draw_character(cx * scale, cy * scale, side)
            self.draw_character(cx * scale, cy * scale + 8 * scale, bottom)

        column(x, 1, 4, 7)
        cx = x + 8
        for _ in range(width):
            column(cx, 2, 5, 8)
            cx += 8
        column(cx, 3, 6, 9)

    def draw_text(self, x: int, y: int, text: str) -> None:
        """Lines of text in the other colour, in 320x240."""
        scale = self.client.screen.menu_scale()
        cx, cy = x, y
        for c in text:
            if c == "\n":
                cx = x
                cy += 8
            else:
                self.draw_character(cx * scale, cy * scale, ord(c) + 128)
                cx += 8

    def draw_popup(self, x: int, y: int, popup: Popup) -> None:
        if not popup.string:
            return
        if 0 < popup.endtime < self.client.persistent.realtime:
            return
        if not vid.end_world_renderpass():
            return
        width, height = text_size(popup.string)
        if width:
            width += 2
            cx = int((x - (width + 2) * 8) / 2)
            cy = int((y - (height + 2) * 8) / 3)
            self.draw_text_box(cx, cy, width, height)
            self.draw_text(cx + 16, cy + 8, popup.string)

    def _draw_bitmap(self, item: Bitmap) -> None:
        if item.flags & ItemFlags.HIGHLIGHT_IF_FOCUS and item_at_cursor(item.parent) is item:
            picture = item.focuspic
        else:
            picture = item.name
        if picture:
            scale = self.client.screen.menu_scale()
            vid.draw_pic_scaled(item.x * scale, item.y * scale, picture, scale)

    def _draw_action(self, item: Action) -> None:
        scale = self.client.screen.menu_scale()
        x, y = item.position()
        x += LCOLUMN_OFFSET * scale
        grayed = item.flags & ItemFlags.GRAYED
        if item.flags & ItemFlags.LEFT_JUSTIFY:
            (self.draw_string_dark if grayed else self.draw_string)(x, y, item.name)
        else:
            (self.draw_string_r2l_dark if grayed else self.draw_string_r2l)(x, y, item.name)
        if item.ownerdraw:
            item.ownerdraw(item)

    def _draw_field(self, item: Field) -> None:
        scale = self.client.screen.menu_scale()
        x, y = item.position()
        if item.name:
            self.draw_string_r2l_dark(x + LCOLUMN_OFFSET * scale, y, item.name)

        # the end of the text, as much as shows, with the cursor in it
        start = item.cursor - item.visible_length if item.cursor > item.visible_length else 0
        shown = item.buffer[start:][:min(item.visible_length + 1, 128) - 1]

        # the box: its ends, then its middle
        right = x + 24 * scale + item.visible_length * (8 * scale)
        vid.draw_char_scaled(x + 16 * scale, (y - 4) * scale, 18, scale)
        vid.draw_char_scaled(x + 16 * scale, (y + 4) * scale, 24, scale)
        vid.draw_char_scaled(right, (y - 4) * scale, 20, scale)
        vid.draw_char_scaled(right, (y + 4) * scale, 26, scale)
        for i in range(item.visible_length):
            vid.draw_char_scaled(x + 24 * scale + i * 8 * scale, (y - 4) * scale, 19, scale)
            vid.draw_char_scaled(x + 24 * scale + i * 8 * scale, (y + 4) * scale, 25, scale)

        self.draw_string(x + 24 * scale, y, shown)
        if item_at_cursor(item.parent) is item and _blink():
            offset = min(item.cursor, item.visible_length)
            vid.draw_char_scaled(x + 24 * scale + offset * (8 * scale), y * scale, 11, scale)

    def field_key(self, item: Field, key: int) -> bool:
        """Edits a text field; False for a key it doesn't take (the menu's then)."""
        if self.client.keys.down[kb.K_CTRL]:
            if key == ord("l"):
                item.buffer = ""
                item.cursor = 0
            elif key in (ord("c"), ord("x")):
                if item.buffer:
                    if not sdl2.set_clipboard_text(item.buffer):
                        printing.printf("Copying menu field to clipboard failed.\n")
                    elif key == ord("x"):
                        item.buffer = ""
                        item.cursor = 0
            elif key == ord("v"):
                pasted = sdl2.get_clipboard_text(CLIPBOARD_SIZE)
                if pasted:
                    if item.flags & ItemFlags.NUMBERS_ONLY and not is_digits(pasted):
                        return False
                    _insert(item, pasted)
            return True

        if key in (kb.K_KP_LEFTARROW, kb.K_LEFTARROW):
            item.cursor = max(item.cursor - 1, 0)
        elif key in (kb.K_KP_RIGHTARROW, kb.K_RIGHTARROW):
            item.cursor = min(item.cursor + 1, len(item.buffer))
        elif key == kb.K_BACKSPACE:
            if item.cursor > 0:
                item.buffer = delete(item.buffer, item.cursor - 1, 1)
                item.cursor -= 1
        elif key == kb.K_END:
            # to the end, or from the end to the start
            item.cursor = 0 if item.cursor >= len(item.buffer) else len(item.buffer)
        elif key in (kb.K_KP_DEL, kb.K_DEL):
            item.buffer = delete(item.buffer, item.cursor, 1)
        elif key in (kb.K_KP_ENTER, kb.K_ENTER, kb.K_ESCAPE, kb.K_TAB):
            return False
        else:
            if key > 127:
                return False
            if item.flags & ItemFlags.NUMBERS_ONLY and not ord("0") <= key <= ord("9"):
                return False
            _insert(item, chr(key))
        return True

    def _draw_list(self, item: ListItem) -> None:
        scale = self.client.screen.menu_scale()
        x, y = item.position()
        self.draw_string_r2l_dark(x + LCOLUMN_OFFSET * scale, y, item.name)
        vid.draw_fill(x - 112, y + item.curvalue * 10 * scale + 10 * scale, 128, 10, 16)
        for name in item_names(item):
            self.draw_string_r2l_dark(x + LCOLUMN_OFFSET * scale, y, name)
            y += 10 * scale

    def _draw_separator(self, item: Separator) -> None:
        if item.name:
            self.draw_string_r2l_dark(*item.position(), item.name)

    def _draw_slider(self, item: Slider) -> None:
        scale = self.client.screen.menu_scale()
        x, y = item.position()
        right = int(x + RCOLUMN_OFFSET * scale)
        if item.name:
            self.draw_string_r2l_dark(x + LCOLUMN_OFFSET * scale, y, item.name)

        # the bar's ends and middle (as many as the C's float count runs)
        vid.draw_char_scaled(right, y * scale, 128, scale)
        i = 0
        while i < SLIDER_RANGE * scale:
            vid.draw_char_scaled(right + i * 8 + 8, y * scale, 129, scale)
            i += 1
        vid.draw_char_scaled(right + i * 8 + 8, y * scale, 130, scale)

        if item.cvar:
            value = self.engine.cvars.value(item.cvar)
            if item.abs and value < 0:
                value = -value
            fraction = ((clamp_cvar(item.minvalue, item.maxvalue, value) - item.minvalue)
                        / (item.maxvalue - item.minvalue))
            vid.draw_char_scaled(right + int((SLIDER_RANGE * scale - 1) * 8 * fraction) + 8,
                                y * scale, 131, scale)
            text = ((item.printformat or "%.1f") % (value,))[:4]  # the C's 5 byte buffer
            self.draw_string(right + (SLIDER_RANGE + 2) * scale * 8, y, text)

    def _draw_spin_control(self, item: ListItem) -> None:
        scale = self.client.screen.menu_scale()
        x, y = item.position()
        if item.name:
            self.draw_string_r2l_dark(x + LCOLUMN_OFFSET * scale, y, item.name)
        text = selected_name(item)
        newline = text.find("\n")
        if newline < 0:
            self.draw_string(x + RCOLUMN_OFFSET * scale, y, text)
            return
        # two lines (if it fits the C's 100 byte buffer)
        if len(text) < 100:
            self.draw_string(x + RCOLUMN_OFFSET * scale, y + 10, text[newline + 1:])
            text = text[:newline]
        self.draw_string(x + RCOLUMN_OFFSET * scale, y, text[:99])

    def center_menu(self, menu: MenuFramework) -> None:
        """Centres the menu down the screen, by its last item."""
        scale = self.client.screen.menu_scale()
        height = menu.items[-1].y + 10
        menu.y = int((vid.display.height / scale - height) / 2)

    def _draw_status_bar(self, text: str | None) -> None:
        scale = self.client.screen.menu_scale()
        width, height = vid.display.width, vid.display.height
        if text:
            column = int(width / 2 - int(len(text) * 8 / 2) * scale)
            vid.draw_fill(0, height - 8 * scale, width, 8 * scale, 4)
            self.draw_string(column, height / scale - 8, text)
        else:
            vid.draw_fill(0, height - 8 * scale, width, 8 * scale, 0)

    def draw_menu(self, menu: MenuFramework) -> None:
        """The items, the cursor (its own, the menu's, or the blinking
        arrow) and the status bar."""
        scale = self.client.screen.menu_scale()
        for item in menu.items:
            draw = self.draw_item.get(item.type)
            if draw:
                draw(item)

        item = item_at_cursor(menu)
        if item and item.cursordraw:
            item.cursordraw(item)
        elif menu.cursordraw:
            menu.cursordraw(menu)
        elif item and item.type not in (ItemType.FIELD, ItemType.BITMAP):
            if item.flags & ItemFlags.LEFT_JUSTIFY:
                x = menu.x + (item.x / scale - 24 + item.cursor_offset) * scale
            else:
                x = menu.x + item.cursor_offset * scale  # (the C's, though it looks off)
            vid.draw_char_scaled(x, (menu.y + item.y) * scale, 12 + _blink(), scale)

        if item and item.statusbarfunc:
            item.statusbarfunc(item)
        elif item and item.statusbar:
            self._draw_status_bar(item.statusbar)
        else:
            self._draw_status_bar(menu.statusbar)
