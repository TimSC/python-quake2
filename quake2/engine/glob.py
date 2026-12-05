"""Glob matching (Yamagi's common/glob.c), for the filesystem's searches: `*`
any run of characters, `?` any one, `[SET]` and `[!SET]` (or `[^SET]`) one
in or out of a set of characters and ranges (`0-9`), `\\` makes the next
character plain. The whole text must match.

This keeps the C's own algorithm rather than fnmatch's: it differs on the
corner cases (an unclosed `[`, a `\\` in a set), and the searches are the
C's.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

END = "\0"  # the C strings' terminator, read past the end


def _at(s: str, i: int) -> str:
    return s[i] if i < len(s) else END


def _match_after_star(pattern: str, text: str, p: int, t: int) -> bool:
    """The pattern from p against any final part of the text from t."""
    c = _at(pattern, p)
    p += 1
    while c in "?*":
        if c == "?":
            if _at(text, t) == END:
                return False
            t += 1
        c = _at(pattern, p)
        p += 1
    if c == END:
        return True
    first = _at(pattern, p) if c == "\\" else c
    while True:
        if (c == "[" or _at(text, t) == first) and glob_match(pattern, text, p - 1, t):
            return True
        if _at(text, t) == END:
            return False
        t += 1


def _match_set(pattern: str, p: int, ch: str) -> tuple[bool, int] | None:
    """A [...] set from p (after the "[") against ch: whether it matched, and
    where the pattern goes on; None where the pattern ends inside it."""
    invert = _at(pattern, p) in "!^"
    if invert:
        p += 1
    c = _at(pattern, p)
    p += 1
    matched = False
    while True:
        start = end = c
        if c == "\\":
            start = end = _at(pattern, p)
            p += 1
        if c == END:
            return None
        c = _at(pattern, p)
        p += 1
        if c == "-" and _at(pattern, p) != "]":
            end = _at(pattern, p)
            p += 1
            if end == "\\":
                end = _at(pattern, p)
                p += 1
            if end == END:
                return None
            c = _at(pattern, p)
            p += 1
        if start <= ch <= end:
            matched = True
            break
        if c == "]":
            break
    if matched:
        # the rest of the set
        while c != "]":
            if c == END:
                return None
            c = _at(pattern, p)
            p += 1
            if c == END:
                return None
            if c == "\\":
                p += 1
    return matched != invert, p


def glob_match(pattern: str, text: str, p: int = 0, t: int = 0) -> bool:
    c = _at(pattern, p)
    p += 1
    while c != END:
        if c == "?":
            if _at(text, t) == END:
                return False
            t += 1
        elif c == "\\":
            if _at(pattern, p) != _at(text, t):
                return False
            p += 1
            t += 1
        elif c == "*":
            return _match_after_star(pattern, text, p, t)
        elif c == "[":
            ch = _at(text, t)
            t += 1
            if ch == END:
                return False
            result = _match_set(pattern, p, ch)
            if result is None or not result[0]:
                return False
            p = result[1]
        else:
            if c != _at(text, t):
                return False
            t += 1
        c = _at(pattern, p)
        p += 1
    return _at(text, t) == END
