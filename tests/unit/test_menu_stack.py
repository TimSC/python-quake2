"""The menu stack (opening, toggling, dropping back) and the menus' keys."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.client import main
from quake2.client import key_numbers as kb
from quake2.client.menu import menu, qmenu
from quake2.engine.engine import engine


@pytest.fixture
def stack(monkeypatch):
    stack = menu.MenuStack(main.client)
    monkeypatch.setattr(main.client.menus, "stack", stack)
    monkeypatch.setattr(main.client.menus, "popup", qmenu.Popup())
    values = {"maxclients": 1.0}
    monkeypatch.setattr(engine.cvars, "value", lambda name: values.get(name, 0.0))
    monkeypatch.setattr(engine.cvars, "set", values.__setitem__)
    monkeypatch.setattr(menu.printing, "server_state", lambda: 0)
    persistent = SimpleNamespace(key_dest=None, realtime=0)
    monkeypatch.setattr(main.client, "persistent", persistent)
    monkeypatch.setattr(main.client, "keys", SimpleNamespace(mark_all_up=lambda: None))
    monkeypatch.setattr(main.client.sound, "start_local_sound", lambda sound: None)
    return stack


def frameworks(n):
    return [qmenu.MenuFramework() for _ in range(n)]


def test_push_and_pop(stack):
    a, b = frameworks(2)
    main.client.menus.stack.push_menu(a)
    main.client.menus.stack.push_menu(b)
    assert stack.layers == [a, b] and main.client.menus.stack.active_menu() is b
    assert main.client.persistent.key_dest == menu.state.KeyDest.MENU
    main.client.menus.stack.pop_menu()
    assert main.client.menus.stack.active_menu() is a
    main.client.menus.stack.pop_menu()
    assert stack.layers == [] and main.client.persistent.key_dest == menu.state.KeyDest.GAME


def test_opening_the_active_menu_closes_it(stack):
    a, = frameworks(1)
    main.client.menus.stack.push_menu(a)
    main.client.menus.stack.push_menu(a)
    assert stack.layers == []


def test_opening_a_menu_further_down_drops_back_one_below_it(stack):
    # as the C: the menu under the one found goes too
    a, b, c, d = frameworks(4)
    for framework in (a, b, c, d):
        main.client.menus.stack.push_menu(framework)
    main.client.menus.stack.push_menu(c)
    assert stack.layers == [a, c]


def test_opening_the_bottom_menu_again_does_not_hang(stack):
    a, b = frameworks(2)
    main.client.menus.stack.push_menu(a)
    main.client.menus.stack.push_menu(b)
    main.client.menus.stack.push_menu(a)  # the C loops for ever here
    assert stack.layers == [a]


def test_closing_calls_each_menus_close(stack):
    closed = []
    a, b = frameworks(2)
    a.close, b.close = closed.append, closed.append
    main.client.menus.stack.push_menu(a)
    main.client.menus.stack.push_menu(b)
    main.client.menus.stack.force_menu_off()
    assert closed == [b, a] and stack.layers == []


def test_eight_menus_at_most(stack, monkeypatch):
    printed = []
    monkeypatch.setattr(menu.printing, "printf", printed.append)
    for framework in frameworks(menu.MAX_MENU_DEPTH + 1):
        main.client.menus.stack.push_menu(framework)
    assert len(stack.layers) == menu.MAX_MENU_DEPTH
    assert printed == ["Too many open menus!\n"]
    assert main.client.menus.stack.active_menu() is None  # as the C's, at the full depth


@pytest.mark.parametrize(("key", "numpad", "japanese", "mapped"), [
    (kb.K_KP_UPARROW, False, False, kb.K_UPARROW),
    (kb.K_KP_UPARROW, True, False, kb.K_KP_UPARROW),
    (kb.K_TAB, False, False, kb.K_DOWNARROW),
    (kb.K_TAB, True, False, kb.K_TAB),
    (kb.K_MOUSE2, False, False, kb.K_ENTER),
    (kb.K_BTN_NORTH, False, False, kb.K_BACKSPACE),
    (kb.K_BTN_SOUTH, False, False, kb.K_ENTER),
    (kb.K_BTN_SOUTH, False, True, kb.K_ESCAPE),
    (kb.K_BTN_EAST, False, False, kb.K_ESCAPE),
    (kb.K_BTN_EAST, False, True, kb.K_ENTER),
    (ord("a"), False, False, ord("a")),
])
def test_menu_keys(monkeypatch, key, numpad, japanese, mapped):
    monkeypatch.setattr(menu.sdl2, "numpad_is_on", lambda: numpad)
    monkeypatch.setattr(menu.sdl2.backend, "japanese_confirm", japanese)
    assert menu.menu_key(key) == mapped


def test_default_keys_move_and_escape(stack, monkeypatch):
    monkeypatch.setattr(menu.sdl2, "numpad_is_on", lambda: False)
    framework = qmenu.MenuFramework()
    for _ in range(3):
        qmenu.add_item(framework, qmenu.Action(type=qmenu.ItemType.ACTION))
    main.client.menus.stack.push_menu(framework)
    assert main.client.menus.stack.default_key(framework, kb.K_DOWNARROW) == qmenu.MENU_MOVE_SOUND
    assert framework.cursor == 1
    main.client.menus.stack.default_key(framework, kb.K_UPARROW)
    main.client.menus.stack.default_key(framework, kb.K_UPARROW)  # round to the last
    assert framework.cursor == 2
    assert main.client.menus.stack.default_key(framework, kb.K_ESCAPE) is None
    assert stack.layers == []
