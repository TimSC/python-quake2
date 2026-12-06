"""The menu framework: the cursor, sliders, spin controls, text fields and drawing."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.client import main
from quake2.client import key_numbers as kb
from quake2.client.menu import qmenu
from tests.unit.shared_engine import engine

T = qmenu.ItemType


def make_menu(*items):
    menu = qmenu.MenuFramework()
    for item in items:
        qmenu.add_item(menu, item)
    return menu


def test_items_belong_to_their_menu_up_to_the_limit():
    menu = make_menu(*(qmenu.Action(type=T.ACTION) for _ in range(qmenu.MAX_ITEMS + 3)))
    assert len(menu.items) == qmenu.MAX_ITEMS
    assert all(item.parent is menu for item in menu.items)


def test_cursor_skips_separators_and_inactive_items():
    menu = make_menu(qmenu.Action(type=T.ACTION), qmenu.Separator(type=T.SEPARATOR),
                     qmenu.Action(type=T.ACTION, flags=qmenu.ItemFlags.INACTIVE),
                     qmenu.Action(type=T.ACTION))
    menu.cursor = 1
    qmenu.adjust_cursor(menu, 1)
    assert menu.cursor == 3
    menu.cursor = 2
    qmenu.adjust_cursor(menu, -1)
    assert menu.cursor == 0
    menu.cursor = 9  # off the end: wraps round
    qmenu.adjust_cursor(menu, 1)
    assert menu.cursor == 0


def test_spin_control_slides_between_its_names():
    changed = []
    item = qmenu.ListItem(type=T.SPINCONTROL, itemnames=["a", "b", None],
                          callback=changed.append)
    assert not qmenu.slide_list(item, -1)  # at the start
    assert qmenu.slide_list(item, 1)
    assert (item.curvalue, qmenu.selected_name(item)) == (1, "b")
    assert not qmenu.slide_list(item, 1)  # at the end
    assert changed == [item]
    item.curvalue = 7
    assert qmenu.selected_name(item) == "(invalid)"
    assert qmenu.slide_list(item, 1) and item.curvalue == 0  # back in range


def test_an_empty_name_is_a_name():
    # the joystick menu's custom preset: the C's list ends at NULL, not at ""
    item = qmenu.ListItem(type=T.SPINCONTROL, itemnames=["", "custom", "", None], curvalue=1)
    assert qmenu.selected_name(item) == "custom"
    assert qmenu.selected_name(qmenu.ListItem(itemnames=[None])) == "(empty)"


@pytest.fixture
def cvars(monkeypatch):
    values = {}
    monkeypatch.setattr(engine.cvars, "value", lambda name: values.get(name, 0.0))
    monkeypatch.setattr(engine.cvars, "set_value", values.__setitem__)
    return values


def test_slider_steps_and_stops_at_its_ends(cvars):
    slider = qmenu.Slider(type=T.SLIDER, cvar="sensitivity", minvalue=0, maxvalue=1,
                          slidestep=0.25)
    cvars["sensitivity"] = 0.9
    assert qmenu.slide_slider(slider, 1, engine.cvars)
    assert cvars["sensitivity"] == 1  # clamped
    assert not qmenu.slide_slider(slider, 1, engine.cvars)


def test_slider_on_an_absolute_value_keeps_its_sign(cvars):
    slider = qmenu.Slider(type=T.SLIDER, cvar="m_pitch", minvalue=0, maxvalue=1,
                          slidestep=0.5, abs=True)
    cvars["m_pitch"] = -0.5
    qmenu.slide_slider(slider, 1, engine.cvars)
    assert cvars["m_pitch"] == -1.0


@pytest.fixture
def keys(monkeypatch):
    down = [False] * kb.K_LAST
    monkeypatch.setattr(engine.client, "keys", SimpleNamespace(down=down))
    return down


def test_field_editing(keys):
    field = qmenu.Field(type=T.FIELD)
    qmenu.init_field(field, "abc", 5, 3)
    assert (field.buffer, field.cursor, field.visible_length) == ("abc", 3, 3)
    assert engine.client.menus.widgets.field_key(field, ord("d"))
    engine.client.menus.widgets.field_key(field, ord("e"))  # full: 4 characters and the C's \0
    assert field.buffer == "abcd"
    engine.client.menus.widgets.field_key(field, kb.K_HOME)  # not a field key: types nothing
    engine.client.menus.widgets.field_key(field, kb.K_BACKSPACE)
    assert field.buffer == "abc"
    engine.client.menus.widgets.field_key(field, kb.K_END)  # at the end: to the start
    assert field.cursor == 0
    assert not engine.client.menus.widgets.field_key(field, kb.K_ENTER)  # the menu's
    keys[kb.K_CTRL] = True
    engine.client.menus.widgets.field_key(field, ord("l"))
    assert (field.buffer, field.cursor) == ("", 0)


def test_numbers_only_field(keys):
    field = qmenu.Field(type=T.FIELD, flags=qmenu.ItemFlags.NUMBERS_ONLY)
    qmenu.init_field(field, "12x", 10, 10)
    assert field.buffer == ""  # not a number: dropped
    assert not engine.client.menus.widgets.field_key(field, ord("a"))
    assert engine.client.menus.widgets.field_key(field, ord("7")) and field.buffer == "7"


@pytest.mark.parametrize(("text", "size"), [("", (0, 0)), ("ab\ncde", (3, 2)),
                                            ("ab\n", (2, 1)), ("a\n\nb", (1, 3))])
def test_text_size(text, size):
    assert qmenu.text_size(text) == size


def test_draw_menu_draws_items_cursor_and_status_bar(monkeypatch):
    calls = []
    monkeypatch.setattr(qmenu.vid, "draw_char_scaled",
                        lambda x, y, ch, scale: calls.append(("char", x, y, ch)))
    monkeypatch.setattr(qmenu.vid, "draw_fill", lambda *args: calls.append(("fill",) + args))
    monkeypatch.setattr(qmenu.vid, "display", SimpleNamespace(width=320, height=240))
    monkeypatch.setattr(engine.client.screen, "menu_scale", lambda: 1)
    monkeypatch.setattr(qmenu.system, "milliseconds", lambda: 0)
    menu = make_menu(qmenu.Action(type=T.ACTION, name="go", x=0, y=10,
                                  flags=qmenu.ItemFlags.LEFT_JUSTIFY, statusbar="hi"))
    menu.x, menu.y = 100, 20
    engine.client.menus.widgets.draw_menu(menu)
    chars = [(x, y, chr(ch)) for kind, x, y, ch in (c for c in calls if c[0] == "char")]
    assert chars[:2] == [(84, 30, "g"), (92, 30, "o")]
    assert chars[2] == (76, 30, "\x0c")  # the cursor, left of a left-justified item
    assert ("fill", 0, 232, 320, 8, 4) in calls  # the status bar
