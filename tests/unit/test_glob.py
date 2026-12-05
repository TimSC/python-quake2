"""The filesystem's glob patterns, as the C matches them."""

import pytest

from quake2.engine.glob import glob_match


@pytest.mark.parametrize("pattern, text, expected", [
    ("*.pak", "pak0.pak", True),
    ("*.pak", "pak0.pk3", False),
    ("pak?.pak", "pak1.pak", True),
    ("maps/*", "maps/base1.bsp", True),
    ("[a-c]x", "bx", True),
    ("[!a-c]x", "bx", False),
    ("[^a-c]x", "dx", True),
    ("\\*x", "*x", True),
    ("\\*x", "ax", False),
    ("a*b*c", "aXbYc", True),
    ("a*b*c", "aXbY", False),
    ("[ab", "a", False),  # unclosed: no match, as the C
    ("", "", True),
    ("?", "", False),
])
def test_patterns(pattern, text, expected):
    assert glob_match(pattern, text) is expected
