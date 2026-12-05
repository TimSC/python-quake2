"""String helpers shared by the engine and the game (Yamagi's shared.c): the
token parser the scripts and entity strings use, the C library's number
parsing, case-insensitive compares and the path helpers. Each keeps the C's
behaviour where it differs from Python's own (atoi stops at the first
non-digit, an extension is cut at the first dot, ...).

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

import re

MAX_TOKEN_CHARS = 1024  # a token's buffer, with its terminator

_INT_PREFIX = re.compile(r"\s*([+-]?\d+)")
_FLOAT_PREFIX = re.compile(r"\s*([+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?)")


def parse_token(data: str | None, cursor: int | None) -> tuple[str, int | None]:
    """The next token in data from cursor, and the cursor after it (None at
    the end, with an empty token). Tokens are words or quoted strings;
    whitespace (anything up to a space) and // comments are skipped. A
    token the C's buffer can't hold is returned empty."""
    if data is None or cursor is None:
        return "", None
    # the C's text ends at its terminator, or at a NUL in it
    end = len(data)
    while True:
        while cursor < end and data[cursor] <= " ":
            if data[cursor] == "\0":
                return "", None
            cursor += 1
        if cursor >= end:
            return "", None
        if data[cursor] == "/" and data[cursor + 1:cursor + 2] == "/":
            while cursor < end and data[cursor] != "\n":
                cursor += 1
            continue
        break

    if data[cursor] == '"':
        # to the closing quote or the end; the cursor goes past either
        start = cursor + 1
        close = data.find('"', start)
        stop = end if close < 0 else close
        nul = data.find("\0", start, stop)
        if nul >= 0:
            stop = nul
        token = data[start:stop]
        cursor = stop + 1
    else:
        start = cursor
        while cursor < end and data[cursor] > " ":
            cursor += 1
        token = data[start:cursor]
    token = token[:MAX_TOKEN_CHARS]
    if len(token) == MAX_TOKEN_CHARS:
        token = ""
    return token, cursor


def caseless_equal(a: str | None, b: str | None) -> bool:
    """Whether the strings are equal but for case (the C's Q_stricmp() == 0);
    a missing string equals nothing."""
    return a is not None and b is not None and a.lower() == b.lower()


def find_caseless(haystack: str, needle: str) -> str | None:
    """The rest of haystack from needle's first match, ignoring case, or None
    (the C's Q_strcasestr)."""
    at = haystack.lower().find(needle.lower())
    return haystack[at:] if at >= 0 and haystack else None


def parse_int(text: str) -> int:
    """As the C library's atoi: the number at the start (after whitespace),
    or 0."""
    match = _INT_PREFIX.match(text)
    return int(match.group(1)) if match else 0


def parse_float(text: str) -> float:
    """As the C library's atof: the longest number at the start (after
    whitespace), or 0."""
    match = _FLOAT_PREFIX.match(text)
    return float(match.group(1)) if match else 0.0


def delete(text: str, at: int, count: int) -> str:
    """text without count characters from at; unchanged if they aren't all
    there (the C's Q_strdel)."""
    if not count or at >= len(text) or count > len(text) - at:
        return text
    return text[:at] + text[at + count:]


def insert(text: str, insertion: str, at: int, size: int) -> tuple[str, int]:
    """text with insertion at at, and the characters inserted: none if at is
    past the end or the result and its terminator don't fit size (the C's
    Q_strins)."""
    if not insertion or at > len(text) or len(text) + len(insertion) + 1 > size:
        return text, 0
    return text[:at] + insertion + text[at:], len(insertion)


def is_digits(text: str) -> bool:
    """Whether every character is a decimal digit (true when empty)."""
    return all("0" <= c <= "9" for c in text)


def find_first_of(text: str, characters: str) -> int | None:
    """The index of the first of the characters in text, or None."""
    return next((i for i, c in enumerate(text) if c in characters), None)


def find_last_of(text: str, characters: str) -> int | None:
    """The index of the last of the characters in text, or None."""
    return next((i for i in range(len(text) - 1, -1, -1) if text[i] in characters), None)


def word_count(text: str) -> int:
    """The whitespace-separated words in text."""
    return len(text.split()) if text else 0


def strip_extension(path: str) -> str:
    """path up to its first dot (the C's COM_StripExtension: a dot in a
    directory's name cuts there too)."""
    dot = path.find(".")
    return path if dot < 0 else path[:dot]


def split_extension(path: str) -> tuple[str, str | None]:
    """path without its file's extension, and the extension (None when the
    file has none): the C's COM_StripExtension2, which cut the path in place
    and returned the extension."""
    for i in range(len(path) - 1, 0, -1):
        c = path[i]
        if c in "/\\":
            break
        if c == ".":
            # a path ending in a dot keeps it, as the C's
            return (path, None) if i == len(path) - 1 else (path[:i], path[i + 1:])
    return path, None


def file_extension(path: str) -> str:
    """The text after the last dot, or "" (also for a name starting with its
    only dot)."""
    dot = path.rfind(".")
    return "" if dot <= 0 else path[dot + 1:]
