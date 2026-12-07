"""Quake III alias models (``.md3``, ``IDP3`` version 15), which Q2RTX loads
in place of a Quake II model's ``.md2`` when one is there.

A model is a list of meshes animated by the same frames; each mesh has its
own skins, vertices and texture coordinates. Positions are int16 in 1/64
units, normals two angles in a byte each.
"""

import struct
from dataclasses import dataclass, field

import numpy as np

from q2data._binary import decode_name, encode_name, read_records, strings_field
from q2data.errors import FormatError

__all__ = [
    "FRAME",
    "HEADER",
    "MAX_FRAMES",
    "MAX_MESHES",
    "MAX_SKINS",
    "MAX_TRIANGLES",
    "MAX_VERTS",
    "MD3_IDENT",
    "MD3_VERSION",
    "MESH_HEADER",
    "Md3",
    "Md3Frame",
    "Md3Mesh",
    "PATH_SIZE",
    "SKIN",
    "TAG",
    "VERTEX",
    "XYZ_SCALE",
    "decode_normals",
    "load_md3",
    "write_md3",
]

MD3_IDENT = b"IDP3"
MD3_VERSION = 15
PATH_SIZE = 64
XYZ_SCALE = 1.0 / 64.0

# Q2PRO's limits (format/md3.h), which Q2RTX loads with.
MAX_TRIANGLES = 8192  # per mesh
MAX_VERTS = 4096  # per mesh
MAX_SKINS = 256  # per mesh
MAX_FRAMES = 1024
MAX_MESHES = 32

# ident, version, name, flags, then the counts and offsets
HEADER = struct.Struct(f"<4si{PATH_SIZE}s9i")
# ident, name, flags, frames, skins, vertices, triangles, four offsets from
# the mesh's start, and the mesh's size
MESH_HEADER = struct.Struct(f"<4s{PATH_SIZE}s10i")

FRAME = np.dtype([
    ("mins", "<f4", 3), ("maxs", "<f4", 3), ("translate", "<f4", 3), ("radius", "<f4"),
    ("creator", "S16"),
])
TAG = np.dtype([("name", f"S{PATH_SIZE}"), ("origin", "<f4", 3), ("axis", "<f4", (3, 3))])
SKIN = np.dtype([("name", f"S{PATH_SIZE}"), ("shader", "<u4")])
# position: in 1/64 units; normal: its angle from +z, then around z (256 to a turn)
VERTEX = np.dtype([("position", "<i2", 3), ("normal", "u1", 2)])
_INDEX = np.dtype("<u4")
_TEXCOORD = np.dtype("<f4")


def decode_normals(normal: np.ndarray) -> np.ndarray:
    """Unit vectors, (..., 3) float32, from VERTEX's normal bytes (..., 2)."""
    latitude, longitude = (normal[..., i].astype(np.float32) * np.float32(np.pi / 128)
                           for i in range(2))
    return np.stack((np.sin(latitude) * np.cos(longitude),
                     np.sin(latitude) * np.sin(longitude),
                     np.cos(latitude)), axis=-1).astype(np.float32)


@dataclass(slots=True)
class Md3Frame:
    mins: np.ndarray  # (3,) float32
    maxs: np.ndarray  # (3,) float32
    translate: np.ndarray  # (3,) float32: added to the scaled positions
    radius: float
    name: str = ""


@dataclass(slots=True)
class Md3Mesh:
    name: str
    skins: list[str]
    triangles: np.ndarray  # (num_tris, 3) uint32 vertex indices, Quake III's winding
    texcoords: np.ndarray  # (num_verts, 2) float32 s, t in skin widths
    vertices: np.ndarray  # (num_frames, num_verts) VERTEX
    flags: int = 0

    def positions(self, frame: int) -> np.ndarray:
        """A frame's positions in model units, before its translate: (num_verts, 3) float32."""
        positions = self.vertices[frame]["position"].astype(np.float32)
        return np.asarray(positions * np.float32(XYZ_SCALE))

    def normals(self, frame: int) -> np.ndarray:
        """A frame's unit normals, (num_verts, 3) float32."""
        return decode_normals(self.vertices[frame]["normal"])


@dataclass(slots=True)
class Md3:
    frames: list[Md3Frame]
    meshes: list[Md3Mesh]
    # (num_frames, num_tags) TAG: attachment points (Quake III's, unused by Quake II)
    tags: np.ndarray = field(default_factory=lambda: np.zeros((0, 0), TAG))
    name: str = ""
    flags: int = 0


def _check(condition: bool, reason: str) -> None:
    if not condition:
        raise FormatError(reason)


def _load_mesh(data: bytes, start: int, num_frames: int) -> tuple[Md3Mesh, int]:
    """The mesh at start, and its size."""
    _check(start + MESH_HEADER.size <= len(data), "mesh lies outside the file")
    (_ident, name, flags, _frames, num_skins, num_verts, num_tris, ofs_indexes, ofs_skins,
     ofs_tcs, ofs_verts, size) = MESH_HEADER.unpack_from(data, start)
    _check(MESH_HEADER.size <= size <= len(data) - start, "bad mesh size")
    _check(size % 4 == 0, "odd mesh size")
    _check(num_verts >= 3, "too few verts")
    _check(num_verts <= MAX_VERTS, "too many verts")
    _check(num_tris >= 1, "too few tris")
    _check(num_tris <= MAX_TRIANGLES, "too many tris")
    _check(0 <= num_skins <= MAX_SKINS, "too many skins")
    _check(all(offset % 4 == 0 for offset in (ofs_indexes, ofs_skins, ofs_tcs, ofs_verts)),
           "odd mesh offsets")
    mesh = data[start:start + size]
    skins = strings_field(read_records(mesh, ofs_skins, num_skins, SKIN, "skins"), "name")
    triangles = read_records(mesh, ofs_indexes, num_tris * 3, _INDEX, "triangles")
    _check(bool((triangles < num_verts).all()), "bad triangle index")
    texcoords = read_records(mesh, ofs_tcs, num_verts * 2, _TEXCOORD, "texture coordinates")
    vertices = read_records(mesh, ofs_verts, num_frames * num_verts, VERTEX, "vertices")
    return Md3Mesh(decode_name(name), skins, triangles.reshape(num_tris, 3),
                   texcoords.reshape(num_verts, 2), vertices.reshape(num_frames, num_verts),
                   flags), size


def load_md3(data: bytes) -> Md3:
    """Checked as Q2PRO checks it (MOD_ValidateMD3)."""
    _check(len(data) >= HEADER.size, "too short to be a model")
    (ident, version, name, flags, num_frames, num_tags, num_meshes, _num_skins, ofs_frames,
     ofs_tags, ofs_meshes, _ofs_end) = HEADER.unpack_from(data)
    _check(ident == MD3_IDENT, "not an MD3 model")
    _check(version == MD3_VERSION,
           f"has wrong version number ({version} should be {MD3_VERSION})")
    _check(num_frames >= 1, "too few frames")
    _check(num_frames <= MAX_FRAMES, "too many frames")
    _check(num_meshes >= 1, "too few meshes")
    _check(num_meshes <= MAX_MESHES, "too many meshes")
    _check(ofs_frames % 4 == 0 and ofs_meshes % 4 == 0, "odd offsets")

    records = read_records(data, ofs_frames, num_frames, FRAME, "frames")
    frames = [Md3Frame(row["mins"].copy(), row["maxs"].copy(), row["translate"].copy(),
                       float(row["radius"]), decode_name(bytes(row["creator"])))
              for row in records]
    tags = read_records(data, ofs_tags, num_frames * max(num_tags, 0), TAG, "tags")
    meshes = []
    start = ofs_meshes
    for _ in range(num_meshes):
        mesh, size = _load_mesh(data, start, num_frames)
        meshes.append(mesh)
        start += size
    return Md3(frames, meshes, tags.reshape(num_frames, max(num_tags, 0)),
               decode_name(name), flags)


def _write_mesh(mesh: Md3Mesh) -> bytes:
    skins = np.zeros(len(mesh.skins), SKIN)
    skins["name"] = [encode_name(skin, PATH_SIZE) for skin in mesh.skins]
    parts = [np.ascontiguousarray(mesh.triangles, _INDEX).tobytes(), skins.tobytes(),
             np.ascontiguousarray(mesh.texcoords, _TEXCOORD).tobytes(),
             np.ascontiguousarray(mesh.vertices, VERTEX).tobytes()]
    offsets = []
    offset = MESH_HEADER.size
    for part in parts:
        offsets.append(offset)
        offset += len(part)
    num_frames, num_verts = mesh.vertices.shape
    header = MESH_HEADER.pack(MD3_IDENT, encode_name(mesh.name, PATH_SIZE), mesh.flags,
                              num_frames, len(mesh.skins), num_verts, len(mesh.triangles),
                              *offsets, offset)
    return header + b"".join(parts)


def write_md3(model: Md3) -> bytes:
    frames = np.zeros(len(model.frames), FRAME)
    for row, frame in zip(frames, model.frames, strict=True):
        row["mins"], row["maxs"], row["translate"] = frame.mins, frame.maxs, frame.translate
        row["radius"], row["creator"] = frame.radius, encode_name(frame.name, 16)
    frame_bytes = frames.tobytes()
    tag_bytes = np.ascontiguousarray(model.tags, TAG).tobytes()
    meshes = b"".join(_write_mesh(mesh) for mesh in model.meshes)
    ofs_frames = HEADER.size
    ofs_tags = ofs_frames + len(frame_bytes)
    ofs_meshes = ofs_tags + len(tag_bytes)
    ofs_end = ofs_meshes + len(meshes)
    num_tags = model.tags.shape[1] if model.tags.ndim == 2 else 0
    header = HEADER.pack(MD3_IDENT, MD3_VERSION, encode_name(model.name, PATH_SIZE),
                         model.flags, len(model.frames), num_tags, len(model.meshes),
                         0, ofs_frames, ofs_tags, ofs_meshes, ofs_end)
    return header + frame_bytes + tag_bytes + meshes
