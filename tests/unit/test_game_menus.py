"""The single player menus' text: credits files, save comments, mod names, pages."""

import pytest

# imported the way the game imports the client (through the platform layer)
import quake2.platform.system  # noqa: F401
from quake2.client.menu import game_menu


@pytest.mark.parametrize(("text", "lines"), [
    ("a\nb\n", ["a", "b"]),
    ("a\r\nb\r\n", ["a", "b"]),
    ("+TITLE\n\nname\n", ["+TITLE", "", "name"]),
    ("a\nb\r", ["a"]),  # the C drops a last line ended by a lone carriage return
])
def test_credit_lines(text, lines):
    assert game_menu.credit_lines(text) == lines


def test_credit_lines_without_a_final_newline_fill_up_with_empty_lines():
    lines = game_menu.credit_lines("a\nb")
    assert lines[:2] == ["a", "b"] and len(lines) == game_menu.CREDITS_SIZE - 1
    assert set(lines[2:]) == {""}


def test_credit_lines_stop_at_the_limit():
    assert len(game_menu.credit_lines("x\n" * 400)) == game_menu.CREDITS_SIZE - 1


@pytest.mark.parametrize(("comment", "name"), [
    ("12:34 01:02  The Outer Base", "QUICKSAVE The Outer Base"),
    ("short", "short"),
    ("12:34 01:02  " + "x" * 40, "QUICKSAVE " + "x" * 18),  # the comment is 31 long
])
def test_quicksave_name(comment, name):
    assert game_menu.quicksave_name(comment) == name


def test_mod_display_names_have_one_width():
    assert game_menu.mod_display_name("ctf") == "[ctf            ]"
    assert game_menu.mod_display_name("averylongmodname") == "[averylongmod...]"
    assert len({len(game_menu.mod_display_name(m)) for m in ("a", "ctf", "x" * 30)}) == 1


def test_pages_turn_round():
    slots = game_menu.SaveSlots()
    slots.turn_page(0)
    assert slots.statusbar == "pages: [1] 2  3  4 "
    slots.turn_page(-1)
    assert slots.page == game_menu.MAX_SAVEPAGES - 1
    assert slots.statusbar.endswith("[4]")
    slots.turn_page(1)
    assert slots.page == 0


def test_a_slot_is_valid_on_its_page():
    slots = game_menu.SaveSlots(page=2, quicksave_valid=True)
    slots.valid[3] = True
    assert slots.slot_valid(game_menu.QUICKSAVE)
    assert slots.slot_valid(2 * game_menu.MAX_SAVESLOTS + 3)
    assert not slots.slot_valid(2 * game_menu.MAX_SAVESLOTS + 4)
