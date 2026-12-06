"""The keys: names, bindings, the console's command line and history, and the chat line."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.client import key_numbers as kb
from quake2.client import keyboard as cl_keyboard
from quake2.client import main, state
from quake2.client.menu import main_menu
from quake2.engine.engine import engine

KEY_DEST = state.KeyDest
STATE = state.ConnectionState


@pytest.mark.parametrize(("key", "name"), [
    (ord("a"), "a"), (ord(";"), "SEMICOLON"), (ord('"'), "DOUBLEQUOTE"), (ord(" "), "SPACE"),
    (kb.K_ENTER, "ENTER"), (kb.K_KP_5, "KP_5"), (kb.K_MOUSE1, "MOUSE1"), (kb.K_SC_A, "SC_A"),
    (kb.K_BTN_SOUTH, "BTN_SOUTH"), (kb.K_JOY_FIRST_BTN_ALT, "BTN_SOUTH_ALT"),
])
def test_key_names_both_ways(key, name):
    assert cl_keyboard.key_name(key) == name
    assert cl_keyboard.key_number(name) == key
    assert cl_keyboard.key_number(name.lower()) == key  # any case


def test_unknown_keys():
    assert cl_keyboard.key_number("NOSUCHKEY") == -1
    assert cl_keyboard.key_number("") == -1
    assert cl_keyboard.key_name(-1) == "<KEY NOT FOUND>"
    assert cl_keyboard.key_name(1) == "<UNKNOWN KEYNUM>"


@pytest.mark.parametrize(("style", "key", "label"), [
    (0, kb.K_BTN_SOUTH, "BTN_SOUTH"),  # SDL's names
    (1, kb.K_BTN_SOUTH, "A"),
    (2, kb.K_BTN_SOUTH, "CROSS"),
    (3, kb.K_BTN_SOUTH, "B"),
    (2, kb.K_TRIG_RIGHT, "R2"),
    (1, kb.K_BTN_MISC1, "SHARE"),
    (2, kb.K_DPAD_UP, "DP_UP"),  # the pad's arrows have no labels
    (2, kb.K_JOY_FIRST_BTN_ALT, "CROSS"),  # an alt button shows as its button
    (2, ord("a"), "a"),
])
def test_gamepad_labels(monkeypatch, style, key, label):
    monkeypatch.setattr(cl_keyboard.sdl2.backend, "labels", SimpleNamespace(value=style))
    assert cl_keyboard.gamepad_key_name(key) == label


def test_command_line_editing():
    line = cl_keyboard.CommandLine(main.client)
    line.insert("map")
    line.left()
    line.insert("X")
    assert (line.text, line.cursor) == ("maXp", 3)
    line.backspace()
    line.delete()
    assert (line.text, line.cursor) == ("ma", 2)
    line.right()
    assert line.cursor == 2  # not past the end


def test_command_line_history():
    line = cl_keyboard.CommandLine(main.client)
    for text in ("one", "two"):
        line.insert(text)
        assert line.submit() == text
    line.previous()
    assert line.text == "two"
    line.previous()
    assert line.text == "one"
    line.previous()  # past the oldest: an empty line (as the C's ring)
    assert line.text == ""
    line.next()  # and on round the ring
    assert line.text == "one"
    line.next()
    assert line.text == "two"
    line.next()
    assert (line.text, line.cursor) == ("", 0)  # back to the new line


def test_history_saves_without_repeats_and_loads():
    line = cl_keyboard.CommandLine(main.client)
    for text in ("a", "a", "b"):
        line.insert(text)
        line.submit()
    assert line.saved_lines() == ["a", "b"]
    loaded = cl_keyboard.CommandLine(main.client)
    loaded.load(["]old", "new"])  # old history files kept the prompt
    assert loaded.lines[:2] == ["old", "new"]
    assert loaded.edit == loaded.history == 2


@pytest.fixture
def game(monkeypatch):
    """A game in progress: records the commands keys add."""
    added = []
    monkeypatch.setattr(engine.commands, "add_text", added.append)
    monkeypatch.setattr(cl_keyboard.system, "milliseconds", lambda: 1234)
    monkeypatch.setattr(main.client, "keys", cl_keyboard.Keys(main.client))
    monkeypatch.setattr(main.client, "command_line", cl_keyboard.CommandLine(main.client))
    monkeypatch.setattr(main.client, "chat", cl_keyboard.Chat(main.client))
    monkeypatch.setattr(main.client.persistent, "key_dest", KEY_DEST.GAME)
    monkeypatch.setattr(main.client.persistent, "state", STATE.ACTIVE)
    monkeypatch.setattr(main.client.persistent, "disable_screen", 0)
    level = state.ClientState()
    monkeypatch.setattr(main.client, "level", level)
    return added


def test_button_binding_presses_and_releases(game):
    keys = main.client.keys
    keys.bind(kb.K_MOUSE1, "+attack")
    main.client.keys.key_event(kb.K_MOUSE1, True, True)
    main.client.keys.key_event(kb.K_MOUSE1, True, True)  # autorepeat: once only
    assert keys.any_down == 1
    main.client.keys.key_event(kb.K_MOUSE1, False, True)
    assert game == [f"+attack {kb.K_MOUSE1} 1234\n", f"-attack {kb.K_MOUSE1} 1234\n"]
    assert keys.any_down == 0


def test_command_binding(game):
    main.client.keys.bind(ord("i"), "inven")
    main.client.keys.key_event(ord("i"), True, False)
    assert game == ["inven", "\n"]


def test_console_takes_its_keys(game, monkeypatch):
    monkeypatch.setattr(main.client.persistent, "key_dest", KEY_DEST.CONSOLE)
    main.client.keys.bind(ord("i"), "inven")
    main.client.keys.bind(kb.K_F1, "help")
    main.client.keys.key_event(ord("i"), True, False)  # typed in the console instead
    main.client.keys.key_event(kb.K_F1, True, True)
    assert game == ["help", "\n"]


def test_console_enter_runs_the_line(game, monkeypatch):
    printed = []
    monkeypatch.setattr(cl_keyboard.printing, "printf",
                        lambda fmt, *args: printed.append(fmt % args))
    monkeypatch.setattr(main.client.persistent, "key_dest", KEY_DEST.CONSOLE)
    for c in "/echo hi":
        main.client.keys.char_event(ord(c))
    main.client.keys.key_event(kb.K_ENTER, True, True)
    assert game == ["echo hi", "\n"]
    assert printed == ["]/echo hi\n"]
    assert main.client.command_line.text == ""


def test_ctrl_keys_in_the_console(game, monkeypatch):
    monkeypatch.setattr(main.client.persistent, "key_dest", KEY_DEST.CONSOLE)
    main.client.command_line.insert("abc")
    main.client.keys.down[kb.K_CTRL] = True
    main.client.keys.key_event(ord("h"), True, False)  # backspace
    main.client.keys.key_event(ord("l"), True, False)  # clear
    assert main.client.command_line.text == "ab"
    assert game == ["clear\n"]


def test_chat_line(game, monkeypatch):
    monkeypatch.setattr(main.client.persistent, "key_dest", KEY_DEST.MESSAGE)
    main.client.chat.team = True
    for c in "hix":
        main.client.keys.char_event(ord(c))
    main.client.keys.key_event(kb.K_BACKSPACE, True, True)
    main.client.keys.key_event(kb.K_HOME, True, True)
    main.client.keys.char_event(ord(">"))
    main.client.keys.key_event(kb.K_ENTER, True, True)
    assert game == ['say_team "', ">hi", '"\n']
    assert main.client.persistent.key_dest == KEY_DEST.GAME


def test_escape_opens_the_menu(game, monkeypatch):
    opened = []
    monkeypatch.setattr(main_menu.MainMenus, "open_main", lambda self: opened.append(True))
    main.client.keys.key_event(kb.K_ESCAPE, True, True)
    assert opened == [True]


def test_bind_command_and_config(game, monkeypatch):
    args = ["bind", "SEMICOLON", "say", "hi"]
    monkeypatch.setattr(engine.commands, "argc", lambda: len(args))
    monkeypatch.setattr(engine.commands, "arg", lambda i: args[i])
    main.client.keys._bind()
    args[:] = ["bind", "x", "+forward"]
    main.client.keys._bind()
    monkeypatch.setattr(main.client.keys, "unbindall", SimpleNamespace(value=1))
    written = []
    main.client.keys.write_bindings(SimpleNamespace(write=written.append))
    assert written == ["unbindall\n", 'bind SEMICOLON "say hi"\n', 'bind x "+forward"\n']
