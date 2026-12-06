"""The entity string of a map: ``{ "key" "value" ... }`` blocks."""

from collections.abc import Iterator
from dataclasses import dataclass, field

from q2data.errors import FormatError

__all__ = [
    "Entity",
    "MAX_TOKEN_CHARS",
    "format_entities",
    "iter_entities",
    "next_token",
    "parse_entities",
    "tokens",
]

MAX_TOKEN_CHARS = 1024  # Quake II's token buffer, with its terminator


def next_token(text: str | None, pos: int | None) -> tuple[str, int | None]:
    """The next token in ``text`` from ``pos``, and the position after it;
    ``("", None)`` at the end. Quake II's parser (COM_Parse), kept exactly, as
    the engine's scripts and commands use it too:

    - whitespace is any character up to and including space, and ``//``
      starts a comment to the end of the line;
    - a ``"`` starts a token that ends at the next ``"`` or the end (no
      escapes); anything else runs to the next whitespace;
    - a NUL ends the text, as it ends the C's string;
    - a token too long for the C's buffer comes back empty.
    """
    if text is None or pos is None:
        return "", None
    end = len(text)
    while True:
        while pos < end and text[pos] <= " ":
            if text[pos] == "\0":
                return "", None
            pos += 1
        if pos >= end:
            return "", None
        if text.startswith("//", pos):
            while pos < end and text[pos] != "\n":
                pos += 1
            continue
        break

    if text[pos] == '"':
        # to the closing quote or the end; the position goes past either
        start = pos + 1
        close = text.find('"', start)
        stop = end if close < 0 else close
        nul = text.find("\0", start, stop)
        if nul >= 0:
            stop = nul
        token = text[start:stop]
        pos = stop + 1
    else:
        start = pos
        while pos < end and text[pos] > " ":
            pos += 1
        token = text[start:pos]
    if len(token) >= MAX_TOKEN_CHARS:
        token = ""
    return token, pos


def tokens(text: str) -> Iterator[str]:
    """Every token in text, as ``next_token`` splits them."""
    token, pos = next_token(text, 0)
    while pos is not None:
        yield token
        token, pos = next_token(text, pos)


@dataclass(slots=True)
class Entity:
    """One entity: its key/value pairs in file order (keys may repeat)."""

    pairs: list[tuple[str, str]] = field(default_factory=list)

    def get(self, key: str, default: str | None = None) -> str | None:
        """The value of ``key``; the last one wins if it repeats."""
        for k, v in reversed(self.pairs):
            if k == key:
                return v
        return default

    def __getitem__(self, key: str) -> str:
        value = self.get(key)
        if value is None:
            raise KeyError(key)
        return value

    def __contains__(self, key: str) -> bool:
        return any(k == key for k, _ in self.pairs)

    @property
    def classname(self) -> str | None:
        return self.get("classname")


def iter_entities(text: str) -> Iterator[Entity]:
    """The entities of an entity string, one at a time, so a caller can act
    on each before a later one's error (as Quake II spawns them).

    As Quake II, only an opening brace's first character is checked.
    """
    stream = tokens(text)
    for token in stream:
        if not token.startswith("{"):
            raise FormatError(f"found {token} when expecting {{")
        entity = Entity()
        while True:
            key = next(stream, None)
            if key == "}":
                break
            if key is None:
                raise FormatError("EOF without closing brace")
            value = next(stream, None)
            if value is None:
                raise FormatError("EOF without closing brace")
            if value == "}":
                raise FormatError("closing brace without data")
            entity.pairs.append((key, value))
        yield entity


def parse_entities(text: str) -> list[Entity]:
    """Parse a whole entity string."""
    return list(iter_entities(text))


def format_entities(entities: list[Entity]) -> str:
    """Write entities back as an entity string.

    Raises ``FormatError`` for a key or value the parser could not read back:
    one holding a ``"`` or a NUL (Quake II's quoted tokens have no escapes),
    or one too long for its token buffer.
    """
    lines: list[str] = []
    for entity in entities:
        lines.append("{")
        for key, value in entity.pairs:
            for text in (key, value):
                if '"' in text or "\0" in text or len(text) >= MAX_TOKEN_CHARS:
                    raise FormatError(f"can't write {text!r} in an entity string")
            lines.append(f'"{key}" "{value}"')
        lines.append("}")
    return "\n".join(lines) + "\n"
