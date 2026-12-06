import pytest

from q2data import FormatError
from q2data.entities import (MAX_TOKEN_CHARS, Entity, format_entities, next_token,
                             parse_entities, tokens)


def test_tokens():
    text = '{ "key" "a value"  // comment "ignored"\n word{ "" }'
    assert list(tokens(text)) == ["{", "key", "a value", "word{", "", "}"]


def test_unterminated_quote_runs_to_end():
    assert list(tokens('"abc')) == ["abc"]


def test_a_nul_ends_the_text():
    assert list(tokens('a \0 b')) == ["a"]


def test_a_token_too_long_comes_back_empty():
    assert next_token("x" * MAX_TOKEN_CHARS + " y", 0) == ("", MAX_TOKEN_CHARS)
    assert next_token("x" * (MAX_TOKEN_CHARS - 1), 0)[0] == "x" * (MAX_TOKEN_CHARS - 1)
    assert next_token(None, 0) == ("", None)


def test_only_a_brace_s_first_character_counts():
    assert parse_entities('{x "a" "b" }') == [Entity([("a", "b")])]


def test_parse_entities():
    text = """
    {
    "classname" "worldspawn"
    "message" "The Outer Base"
    }
    {
    "classname" "light"
    "light" "200"
    "light" "300"
    }
    """
    worldspawn, light = parse_entities(text)
    assert worldspawn.classname == "worldspawn"
    assert worldspawn["message"] == "The Outer Base"
    assert light.get("light") == "300"  # the last of a repeated key wins
    assert light.pairs.count(("light", "200")) == 1
    assert "origin" not in light
    with pytest.raises(KeyError):
        light["origin"]


@pytest.mark.parametrize("text, message", [
    ('"classname" "x"', "expecting"),
    ('{ "classname" "x"', "EOF without closing brace"),
    ('{ "classname" }', "closing brace without data"),
    ('{ "classname"', "EOF without closing brace"),
])
def test_parse_errors(text, message):
    with pytest.raises(FormatError, match=message):
        parse_entities(text)


def test_format_round_trip():
    entities = [Entity([("classname", "worldspawn")]),
                Entity([("classname", "info_player_start"), ("origin", "0 0 24")])]
    assert parse_entities(format_entities(entities)) == entities


@pytest.mark.parametrize("pair", [
    ("message", 'say "hi"'),
    ('a"b', "1"),
    ("message", "a\0b"),
    ("message", "x" * MAX_TOKEN_CHARS),
])
def test_format_refuses_what_the_parser_cant_read_back(pair):
    with pytest.raises(FormatError, match="can't write"):
        format_entities([Entity([pair])])


def test_a_nul_ends_a_quoted_token():
    assert next_token('"ab\0cd" next', 0)[0] == "ab"
