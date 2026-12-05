"""Info strings (Yamagi's shared.c): the userinfo and serverinfo, keys and
values joined by backslashes, "\\name\\Player\\skin\\male/grunt". They go
over the network and into the save games, so the limits and the refusals
are the C's.

Copyright (C) 1997-2001 Id Software, Inc.; GPL version 2 or later.
"""

MAX_INFO_KEY = 64
MAX_INFO_VALUE = 64
MAX_INFO_KEYVAL = (MAX_INFO_KEY - 1) + (MAX_INFO_VALUE - 1) + 3  # two backslashes and the NUL
MAX_INFO_STRING = 512


def _printf(fmt: str, *args: object) -> None:
    # imported when called: the engine's printing imports most of the engine
    from common import clientserver
    clientserver.printf(fmt, *args)


def _next_backslash(s: str, at: int) -> int:
    """The index of the next backslash from at, or the end."""
    found = s.find("\\", at)
    return len(s) if found < 0 else found


def value_for_key(s: str, key: str) -> str:
    """The key's value, or "" (also for an empty value)."""
    at = 0
    while at < len(s):
        if s[at] == "\\":
            at += 1
        key_start = at
        at = _next_backslash(s, at)
        if at >= len(s):
            break
        value_start = at + 1
        at = _next_backslash(s, value_start)
        key_end = key_start + len(key)
        if s.startswith(key, key_start) and s[key_end:key_end + 1] == "\\":
            # the C's buffer holds MAX_INFO_VALUE - 1 characters
            return s[value_start:min(at, value_start + MAX_INFO_VALUE - 1)]
    return ""


def remove_key(s: str, key: str) -> str:
    """s without the key and its value."""
    if "\\" in key:
        return s
    at = 0
    while at < len(s):
        start = at
        if s[at] == "\\":
            at += 1
        key_start = at
        at = _next_backslash(s, at)
        if at < len(s):
            at = _next_backslash(s, at + 1)
        key_end = key_start + len(key)
        if s.startswith(key, key_start) and (s[key_end:key_end + 1] == "\\" or key_end == len(s)):
            return s[:start] + s[at:]
    return s


def is_valid(s: str) -> bool:
    """Whether s has none of the characters that break the server's parsing
    (quotes and semicolons)."""
    return '"' not in s and ";" not in s


def _first_of(s: str, characters: str) -> str | None:
    return next((c for c in s if c in characters), None)


def is_valid_pair(key: str, value: str | None) -> bool:
    """Whether the key and value may be set, printing why not."""
    bad = _first_of(key, '"\\;')
    if bad is not None:
        _printf("Can't use keys with a '%c'\n", bad)
        return False
    if value is not None:
        bad = _first_of(value, '"\\')
        if bad is not None:
            _printf("Can't use values with a '%c'\n", bad)
            return False
    if len(key) > MAX_INFO_KEY - 1 or (value is not None and len(value) > MAX_INFO_VALUE - 1):
        _printf("Keys and values must be < %i characters.\n", MAX_INFO_KEY)
        return False
    return True


def _printable_ascii(text: str, size: int) -> tuple[int, str]:
    """The C's Q_strlcpy_ascii: text's printable ASCII characters (each
    taken to 7 bits), as many as size - 1; and how many there were in all."""
    room = max(size - 1, 0)
    kept = []
    total = 0
    for c in text:
        code = ord(c) & 127
        if 32 <= code < 127:
            if total < room:
                kept.append(chr(code))
            total += 1
    return total, "".join(kept)


def set_value_for_key(s: str, key: str | None, value: str | None) -> str:
    """s with the key set to value, at the end; an empty value removes the
    key. Unchanged when the pair is refused; without the pair when the
    string would be too long."""
    if key is None or not is_valid_pair(key, value):
        return s
    s = remove_key(s, key)
    if not value:
        return s
    pair = f"\\{key}\\{value}"[:MAX_INFO_KEYVAL - 1]
    room = MAX_INFO_STRING - len(s)
    needed, pair = _printable_ascii(pair, room)
    if needed > room - 1:
        _printf("Info string length exceeded\n")
        return s
    return s + pair


def print_info(info: str) -> None:
    """An info string's keys and values, the keys padded to 20."""
    parts = info[1:].split("\\") if info.startswith("\\") else info.split("\\")
    if len(parts) % 2 and parts[-1] == "":
        parts.pop()  # nothing after the last value's separator
    for i in range(0, len(parts), 2):
        _printf("%s", parts[i].ljust(20))
        if i + 1 >= len(parts):
            _printf("MISSING VALUE\n")
            return
        _printf("%s\n", parts[i + 1])
