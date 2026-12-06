"""Quake II archives: ``.pak`` files, and zip-based ``.pk3`` (``.pk2``, ``.pkz``, ``.zip``)."""

import io
import os
import struct
import zipfile
from dataclasses import dataclass
from types import TracebackType
from typing import Protocol, Self

import numpy as np

from q2data._binary import decode_name, encode_name, read_records
from q2data.errors import FormatError

__all__ = [
    "Archive",
    "MAX_FILES_IN_PACK",
    "PAK_ENTRY",
    "PAK_HEADER",
    "PAK_IDENT",
    "PAK_NAME_SIZE",
    "PakArchive",
    "PakEntry",
    "ZipArchive",
    "write_pak",
    "write_zip",
]

PAK_IDENT = b"PACK"
PAK_NAME_SIZE = 56
MAX_FILES_IN_PACK = 4096

PAK_HEADER = struct.Struct("<4sii")
PAK_ENTRY = np.dtype([("name", "S56"), ("offset", "<i4"), ("length", "<i4")])


class Archive(Protocol):
    """A collection of named files, looked up without regard to case."""

    path: str

    def names(self) -> list[str]: ...

    def __contains__(self, name: str) -> bool: ...

    def size(self, name: str) -> int: ...

    def read(self, name: str) -> bytes: ...

    def close(self) -> None: ...


class _Closing:
    """``with archive:`` closes it at the end."""

    def close(self) -> None:
        pass

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


@dataclass(slots=True, frozen=True)
class PakEntry:
    name: str
    offset: int
    length: int


class PakArchive(_Closing):
    """A ``.pak`` file: a header, the file contents, and a directory.

    Nothing is kept open: each ``read`` opens the file, so ``close`` has
    nothing to do (it is there so every archive can be closed alike).
    """

    def __init__(self, source: str | os.PathLike[str] | bytes) -> None:
        if isinstance(source, bytes):
            self.path = "<memory>"
            self._data: bytes | None = source
            dir_offset, dir_length = _check_pak_header(source[: PAK_HEADER.size], len(source))
            raw = source[dir_offset : dir_offset + dir_length]
        else:
            self.path = os.fspath(source)
            self._data = None
            with open(self.path, "rb") as f:
                size = os.fstat(f.fileno()).st_size
                dir_offset, dir_length = _check_pak_header(f.read(PAK_HEADER.size), size)
                f.seek(dir_offset)
                raw = f.read(dir_length)
        count = dir_length // PAK_ENTRY.itemsize
        directory = read_records(raw, 0, count, PAK_ENTRY, "pack directory")

        self.entries = [
            PakEntry(decode_name(bytes(e["name"])), int(e["offset"]), int(e["length"]))
            for e in directory
        ]
        # Quake II sorts a pack's names case-insensitively and binary-searches
        # them; with duplicate names it finds one of them. Keep the first.
        self._index: dict[str, PakEntry] = {}
        for entry in self.entries:
            self._index.setdefault(entry.name.lower(), entry)

    def __len__(self) -> int:
        return len(self.entries)

    def names(self) -> list[str]:
        return [entry.name for entry in self.entries]

    def __contains__(self, name: str) -> bool:
        return name.lower() in self._index

    def entry(self, name: str) -> PakEntry:
        try:
            return self._index[name.lower()]
        except KeyError:
            raise FileNotFoundError(f"{name} is not in {self.path}") from None

    def size(self, name: str) -> int:
        return self.entry(name).length

    def read(self, name: str) -> bytes:
        entry = self.entry(name)
        if self._data is not None:
            data = self._data[entry.offset : entry.offset + entry.length]
        else:
            with open(self.path, "rb") as f:
                f.seek(entry.offset)
                data = f.read(entry.length)
        if len(data) != entry.length:
            raise FormatError(f"{name} in {self.path} is truncated")
        return data


def _check_pak_header(header: bytes, size: int) -> tuple[int, int]:
    """The directory's offset and length, checked against the file's size."""
    if len(header) < PAK_HEADER.size:
        raise FormatError("too short to be a pack file")
    ident, dir_offset, dir_length = PAK_HEADER.unpack(header)
    if ident != PAK_IDENT:
        raise FormatError("not a pack file")
    if dir_length // PAK_ENTRY.itemsize == 0 or dir_length < 0 or dir_offset < 0:
        raise FormatError("pack file is too short")
    if dir_offset + dir_length > size:
        raise FormatError("pack directory lies outside the file")
    return dir_offset, dir_length


def write_pak(files: dict[str, bytes]) -> bytes:
    """Build a ``.pak`` file holding ``files`` (name -> contents), in order."""
    body = io.BytesIO()
    body.write(b"\0" * PAK_HEADER.size)
    directory = np.zeros(len(files), dtype=PAK_ENTRY)
    for i, (name, contents) in enumerate(files.items()):
        directory[i] = (encode_name(name, PAK_NAME_SIZE), body.tell(), len(contents))
        body.write(contents)
    dir_offset = body.tell()
    body.write(directory.tobytes())
    out = body.getbuffer()
    out[: PAK_HEADER.size] = PAK_HEADER.pack(PAK_IDENT, dir_offset, directory.nbytes)
    return bytes(out)


class ZipArchive(_Closing):
    """A zip-based pack (``.pk3`` and friends). It keeps the file open until
    ``close``."""

    def __init__(self, source: str | os.PathLike[str] | bytes) -> None:
        if isinstance(source, bytes):
            self.path = "<memory>"
            fileobj: io.BytesIO | str = io.BytesIO(source)
        else:
            self.path = os.fspath(source)
            fileobj = self.path
        try:
            self._zip = zipfile.ZipFile(fileobj)
        except zipfile.BadZipFile as err:
            raise FormatError(f"not a zip file: {err}") from None
        self._index: dict[str, zipfile.ZipInfo] = {}
        for info in self._zip.infolist():
            if not info.is_dir():
                self._index.setdefault(info.filename.lower(), info)

    def __len__(self) -> int:
        return len(self._index)

    def names(self) -> list[str]:
        return [info.filename for info in self._index.values()]

    def __contains__(self, name: str) -> bool:
        return name.lower() in self._index

    def info(self, name: str) -> zipfile.ZipInfo:
        try:
            return self._index[name.lower()]
        except KeyError:
            raise FileNotFoundError(f"{name} is not in {self.path}") from None

    def size(self, name: str) -> int:
        return self.info(name).file_size

    def read(self, name: str) -> bytes:
        info = self.info(name)
        try:
            return self._zip.read(info)
        except (zipfile.BadZipFile, OSError) as err:
            raise FormatError(f"{name} in {self.path}: {err}") from None

    def close(self) -> None:
        self._zip.close()


def write_zip(files: dict[str, bytes]) -> bytes:
    """Build a zip-based pack holding ``files``."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, contents in files.items():
            z.writestr(name, contents)
    return out.getvalue()
