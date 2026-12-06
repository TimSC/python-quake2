"""The binding menus' key handling and the options menu's crosshair colours."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.client import main
from quake2.client import keyboard as cl_keyboard
from quake2.client import key_numbers as kb
from quake2.client.menu import controls, menu, qmenu
from tests.unit.shared_engine import engine

Filter = qmenu.KeyFilter


@pytest.fixture
def keys(monkeypatch):
    keys = cl_keyboard.Keys(engine.client)
    monkeypatch.setattr(engine.client, "keys", keys)
    return keys


def test_keys_for_command_looks_in_its_scope(keys):
    keys.bind(ord("a"), "+attack")
    keys.bind(kb.K_MOUSE1, "+attack")
    keys.bind(kb.K_BTN_SOUTH, "+attack")
    keys.bind(ord("z"), "+attack")
    # the first two, in key order
    assert engine.client.menus.controller_menus.keys_for_command("+attack",
                                                               Filter.KEYBOARD_MOUSE) == sorted(
        [ord("a"), ord("z"), kb.K_MOUSE1])[:2]
    assert engine.client.menus.controller_menus.keys_for_command("+attack",
                                                               Filter.CONTROLLER) == [kb.K_BTN_SOUTH]
    engine.client.menus.controller_menus.unbind_command("+attack", Filter.KEYBOARD_MOUSE)
    assert engine.client.menus.controller_menus.keys_for_command("+attack",
                                                               Filter.ALL) == [kb.K_BTN_SOUTH]


def test_which_keys_each_menu_binds(keys):
    keys.bind(kb.K_BTN_WEST, "+joyaltselector")
    assert engine.client.menus.keys_menu.accepts(ord("a"))
    assert not engine.client.menus.keys_menu.accepts(ord("`"))
    assert not engine.client.menus.keys_menu.accepts(kb.K_BTN_SOUTH)
    assert engine.client.menus.multiplayer_keys_menu.accepts(kb.K_BTN_SOUTH)
    assert not engine.client.menus.buttons_menu.accepts(ord("a"))
    assert engine.client.menus.alt_buttons_menu.accepts(kb.K_BTN_SOUTH)
    assert not engine.client.menus.alt_buttons_menu.accepts(kb.K_BTN_WEST)


@pytest.fixture
def opened(monkeypatch, keys):
    """The binding menus, opened without drawing."""
    monkeypatch.setattr(controls.vid, "display", SimpleNamespace(width=640, height=480))
    monkeypatch.setattr(engine.client.screen, "menu_scale", lambda: 1)
    monkeypatch.setattr(menu.MenuStack, "push_menu", lambda self, framework: None)
    inserted = []
    monkeypatch.setattr(engine.commands, "insert_text", inserted.append)
    monkeypatch.setattr(engine.client.menus, "capture", controls.KeyCapture())
    return inserted


def test_binding_a_key(opened):
    menu = engine.client.menus.keys_menu
    menu.open()
    assert menu.menu.statusbar == controls.KEYS_STATUS
    menu.menu.cursor = 1  # next weapon
    assert menu._key(menu.menu, kb.K_ENTER) == qmenu.MENU_IN_SOUND
    assert engine.client.menus.capture.waiting
    assert menu.menu.statusbar == "press a key or button for this action"
    assert menu._key(menu.menu, ord("q")) == qmenu.MENU_OUT_SOUND
    assert opened == ['bind "q" "weapnext"\n']
    assert not engine.client.menus.capture.waiting and menu.menu.statusbar == controls.KEYS_STATUS


def test_escape_cancels_a_binding(opened):
    menu = engine.client.menus.keys_menu
    menu.open()
    engine.client.menus.capture.waiting = True
    menu._key(menu.menu, kb.K_ESCAPE)
    assert opened == [] and not engine.client.menus.capture.waiting


def test_an_alt_button_binds_its_alt_key(opened):
    menu = engine.client.menus.alt_buttons_menu
    menu.open()
    assert menu.menu.statusbar.endswith("exits")
    engine.client.menus.capture.waiting = True
    menu._key(menu.menu, kb.K_BTN_SOUTH)
    alt = kb.K_BTN_SOUTH + kb.K_JOY_FIRST_BTN_ALT - kb.K_JOY_FIRST_BTN
    assert opened == [f'bind "{cl_keyboard.key_name(alt)}" "weapnext"\n']


def test_backspace_clears_the_bindings(opened, keys):
    keys.bind(ord("a"), "+attack")
    menu = engine.client.menus.keys_menu
    menu.open()
    menu.menu.cursor = 0
    menu._key(menu.menu, kb.K_BACKSPACE)
    assert keys.bindings[ord("a")] is None or keys.bindings[ord("a")] == ""


@pytest.mark.parametrize(("rgb", "index"), [
    ((1.0, 1.0, 1.0), 0), ((0.9, 0.1, 0.0), 1), ((1.0, 0.4, 0.0), 7), ((0.5, 0.5, 1.0),
                                                                       0),  # a tie: the first
    ((1000.0, 0.0, 0.0), 0)])
def test_nearest_crosshair_color(rgb, index):
    assert controls.nearest_crosshair_color(rgb) == index
