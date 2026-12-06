"""The console's scrollback: wrapping, colours, the notify lines, resizing and condump."""

from types import SimpleNamespace

import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from tests.unit.shared_engine import engine
from quake2.client import console as cl_console, keyboard, main
from quake2.client import state
from quake2.client.vid import vid


def make_console(width=10):
    console = cl_console.Console(engine.client)
    console.resize(width)
    console.initialized = True
    return console


def test_lines_and_word_wrap():
    console = make_console(10)
    console.write("hello world\nlong-unbroken-word\n", 1)
    shown = [console.line(n).rstrip() for n in range(console.current - 3, console.current + 1)]
    # "world" doesn't fit after "hello ": it starts the next line. The C
    # counts the rest of the word at each character, so a word longer than
    # a line breaks where its rest no longer fits, a character early.
    assert shown == ["hello", "world", "long-unbr", "oken-word"]


def test_colored_text_and_chat_mask():
    console = make_console()
    console.write("\x02hi\n", 1)
    assert console.line(console.current).rstrip() == "\xe8\xe9"
    console.ormask = cl_console.COLORED
    console.write("a\n", 1)
    assert console.line(console.current)[0] == "\xe1"


def test_carriage_return_overwrites_the_line():
    console = make_console()
    console.write("10%\r", 1)
    console.write("20%\r", 2)
    assert console.line(console.current).rstrip() == "20%"


def test_notify_lines_fade_after_their_time():
    console = make_console()
    console.write("old\n", 1000)
    console.write("new\n", 4000)
    assert [line.rstrip() for line in console.notify_lines(4500, 3)] == ["new"]
    assert [line.rstrip() for line in console.notify_lines(3900, 3)] == ["old", "new"]
    console.clear_notify()
    assert console.notify_lines(4500, 3) == []


def test_resize_keeps_the_last_lines_cut_to_the_width():
    console = make_console(10)
    console.write("abcdefgh\nxyz\n", 1)
    console.resize(4)
    assert console.totallines == cl_console.TEXT_SIZE // 4
    assert [console.line(n) for n in range(console.current - 2, console.current + 1)] == [
        "    ", "abcd", "xyz "]
    assert console.display == console.current


def test_dump_lines():
    console = make_console(10)
    console.write("\x02red\n", 1)
    console.write("plain  \n", 1)
    console.write("a\x80b\n", 1)  # a character that's 0 without its colour ends the line
    assert console.dump_lines() == ["red", "plain", "a"]


def test_download_bar():
    bar = cl_console.download_bar("maps/base1.bsp", 50, 38)
    # 38 - 38*7/40 = 32 wide, less the name and 8: a 15 dot bar, the dot half way
    assert bar == "base1.bsp: \x80" + "\x81" * 7 + "\x83" + "\x81" * 7 + "\x82 50%"
    long = cl_console.download_bar("x" * 20, 0, 38)
    assert long.startswith("x" * 12 + "...: \x80\x83")


@pytest.fixture
def drawing(monkeypatch):
    calls = []
    monkeypatch.setattr(vid, "draw_char_scaled",
                        lambda x, y, ch, scale: calls.append((x, y, ch)))
    monkeypatch.setattr(vid, "display", SimpleNamespace(width=320, height=240))
    monkeypatch.setattr(engine.client.screen, "console_scale", lambda: 1)
    monkeypatch.setattr(engine.client.screen, "add_dirty_point", lambda x, y: None)
    console = make_console(38)
    console.notifytime = SimpleNamespace(value=3)
    monkeypatch.setattr(engine.client, "console", console)
    return calls


def test_draw_notify_and_chat(drawing, monkeypatch):
    monkeypatch.setattr(engine.client.persistent, "realtime", 1000)
    monkeypatch.setattr(engine.client.persistent, "key_dest", state.KeyDest.MESSAGE)
    monkeypatch.setattr(engine.client, "chat", keyboard.Chat(engine.client, "yo"))
    engine.client.console.write("hi\n", 900)
    engine.client.console.draw_notify()
    assert drawing[:2] == [(8, 0, ord("h")), (16, 0, ord("i"))]
    chat = [(x, ch) for x, y, ch in drawing if y == 8]
    assert [chr(ch) for _, ch in chat[:4]] == list("say:")
    assert chat[-3:] == [(40, ord("y")), (48, ord("o")), (56, 11)]  # and the cursor, blinking
