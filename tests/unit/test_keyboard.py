"""The keys: names, bindings, the console's command line and history, and the chat line."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the client (through the platform layer)
import backends.unix.system  # noqa: F401
from client import cl_keyboard, cl_main
from client.header import client as client_h
from client.header import keyboard as kb

KEY_DEST = client_h.keydest_t
STATE = client_h.connstate_t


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
    monkeypatch.setattr(cl_keyboard.sdl2, "joy_current_lbls", SimpleNamespace(value=style))
    assert cl_keyboard.gamepad_key_name(key) == label


def test_command_line_editing():
    line = cl_keyboard.CommandLine()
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
    line = cl_keyboard.CommandLine()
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
    line = cl_keyboard.CommandLine()
    for text in ("a", "a", "b"):
        line.insert(text)
        line.submit()
    assert line.saved_lines() == ["a", "b"]
    loaded = cl_keyboard.CommandLine()
    loaded.load(["]old", "new"])  # old history files kept the prompt
    assert loaded.lines[:2] == ["old", "new"]
    assert loaded.edit == loaded.history == 2


@pytest.fixture
def game(monkeypatch):
    """A game in progress: records the commands keys add."""
    added = []
    monkeypatch.setattr(cl_keyboard.cmdparser, "Cbuf_AddText", added.append)
    monkeypatch.setattr(cl_keyboard.system, "Sys_Milliseconds", lambda: 1234)
    monkeypatch.setattr(cl_keyboard, "keys", cl_keyboard.Keys())
    monkeypatch.setattr(cl_keyboard, "command_line", cl_keyboard.CommandLine())
    monkeypatch.setattr(cl_keyboard, "chat", cl_keyboard.Chat())
    monkeypatch.setattr(cl_main.cls, "key_dest", KEY_DEST.key_game)
    monkeypatch.setattr(cl_main.cls, "state", STATE.ca_active)
    monkeypatch.setattr(cl_main.cls, "disable_screen", 0)
    monkeypatch.setattr(cl_main, "cl", client_h.client_state_t())
    return added


def test_button_binding_presses_and_releases(game):
    keys = cl_keyboard.keys
    keys.bind(kb.K_MOUSE1, "+attack")
    cl_keyboard.key_event(kb.K_MOUSE1, True, True)
    cl_keyboard.key_event(kb.K_MOUSE1, True, True)  # autorepeat: once only
    assert keys.any_down == 1
    cl_keyboard.key_event(kb.K_MOUSE1, False, True)
    assert game == [f"+attack {kb.K_MOUSE1} 1234\n", f"-attack {kb.K_MOUSE1} 1234\n"]
    assert keys.any_down == 0


def test_command_binding(game):
    cl_keyboard.keys.bind(ord("i"), "inven")
    cl_keyboard.key_event(ord("i"), True, False)
    assert game == ["inven", "\n"]


def test_console_takes_its_keys(game, monkeypatch):
    monkeypatch.setattr(cl_main.cls, "key_dest", KEY_DEST.key_console)
    cl_keyboard.keys.bind(ord("i"), "inven")
    cl_keyboard.keys.bind(kb.K_F1, "help")
    cl_keyboard.key_event(ord("i"), True, False)  # typed in the console instead
    cl_keyboard.key_event(kb.K_F1, True, True)
    assert game == ["help", "\n"]


def test_console_enter_runs_the_line(game, monkeypatch):
    printed = []
    monkeypatch.setattr(cl_keyboard.clientserver, "Com_Printf",
                        lambda fmt, *args: printed.append(fmt % args))
    monkeypatch.setattr(cl_main.cls, "key_dest", KEY_DEST.key_console)
    for c in "/echo hi":
        cl_keyboard.char_event(ord(c))
    cl_keyboard.key_event(kb.K_ENTER, True, True)
    assert game == ["echo hi", "\n"]
    assert printed == ["]/echo hi\n"]
    assert cl_keyboard.command_line.text == ""


def test_ctrl_keys_in_the_console(game, monkeypatch):
    monkeypatch.setattr(cl_main.cls, "key_dest", KEY_DEST.key_console)
    cl_keyboard.command_line.insert("abc")
    cl_keyboard.keys.down[kb.K_CTRL] = True
    cl_keyboard.key_event(ord("h"), True, False)  # backspace
    cl_keyboard.key_event(ord("l"), True, False)  # clear
    assert cl_keyboard.command_line.text == "ab"
    assert game == ["clear\n"]


def test_chat_line(game, monkeypatch):
    monkeypatch.setattr(cl_main.cls, "key_dest", KEY_DEST.key_message)
    cl_keyboard.chat.team = True
    for c in "hix":
        cl_keyboard.char_event(ord(c))
    cl_keyboard.key_event(kb.K_BACKSPACE, True, True)
    cl_keyboard.key_event(kb.K_HOME, True, True)
    cl_keyboard.char_event(ord(">"))
    cl_keyboard.key_event(kb.K_ENTER, True, True)
    assert game == ['say_team "', ">hi", '"\n']
    assert cl_main.cls.key_dest == KEY_DEST.key_game


def test_escape_opens_the_menu(game, monkeypatch):
    opened = []
    monkeypatch.setattr(cl_keyboard.menu, "M_Menu_Main_f", lambda: opened.append(True))
    cl_keyboard.key_event(kb.K_ESCAPE, True, True)
    assert opened == [True]


def test_bind_command_and_config(game, monkeypatch):
    args = ["bind", "SEMICOLON", "say", "hi"]
    monkeypatch.setattr(cl_keyboard.cmdparser, "Cmd_Argc", lambda: len(args))
    monkeypatch.setattr(cl_keyboard.cmdparser, "Cmd_Argv", lambda i: args[i])
    cl_keyboard._bind()
    args[:] = ["bind", "x", "+forward"]
    cl_keyboard._bind()
    monkeypatch.setattr(cl_keyboard, "cfg_unbindall", SimpleNamespace(value=1))
    written = []
    cl_keyboard.write_bindings(SimpleNamespace(write=written.append))
    assert written == ["unbindall\n", 'bind SEMICOLON "say hi"\n', 'bind x "+forward"\n']
