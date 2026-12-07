"""The model loading both renderers share (Yamagi's files/models.c): MD2 and
SP2 models in the form the renderers draw (and MD3 models, which vkpt loads in
place of an MD2 as Q2RTX does), the BSP lumps that go into a brush
model the same way in each, and finding a point's leaf.

The files are parsed by q2data; this checks the engine's limits and builds the
renderers' structures. The skins are looked up with the renderer's
`FindImage` (name, image type).
"""

import types
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from q2data import FormatError
from q2data import bsp as q2bsp
from q2data import md2 as q2md2
from q2data import md3 as q2md3
from q2data import sp2 as q2sp2
from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.files import images
from quake2.engine import printing
from quake2.engine.protocol import ERR_DROP
from quake2.shared import vectors
from quake2.shared.collision import Plane

FindImage = Callable[[str, ref_shared.ImageType], Any]


@dataclass(slots=True)
class AliasFrame:
    """One frame of an MD2 model."""

    scale: np.ndarray  # the byte positions times this...
    translate: np.ndarray  # ... plus this
    name: str
    verts: np.ndarray  # (num_xyz, 4) bytes: the position, then the normal's index


@dataclass(slots=True)
class AliasModel:
    """An MD2 model as the renderers draw it.

    The GL commands are fans (a negative count) and strips (positive), each
    vertex an (s, t) and a position index. `glcmds` is the whole list, ending
    in 0; the glcmds_* arrays hold the same for drawing a model with numpy:
    the counts, and all the vertices' (s, t) and indices in order.
    `glcmds_tris` is the triangle list the renderer makes on the first draw.
    """

    skin_width: int
    skin_height: int
    num_skins: int
    num_xyz: int
    num_st: int  # more than num_xyz for the seams
    num_tris: int
    num_frames: int
    frames: list[AliasFrame]
    skin_names: list[str]
    glcmds: list[float]
    glcmds_counts: list[int]
    glcmds_st: np.ndarray
    glcmds_xyz: np.ndarray
    glcmds_tris: Any = None
    traced: Any = None  # the ray tracer's cache of the triangles


@dataclass(slots=True)
class MeshFrame:
    """One frame of an MD3 model. GL3's frame lerp (mesh.frame_lerp) takes
    its translate and scale as an MD2 frame's."""

    translate: np.ndarray
    scale: np.ndarray  # the int16 positions times this
    mins: np.ndarray
    maxs: np.ndarray


@dataclass(slots=True)
class MeshPart:
    """One mesh of an MD3 model, with its own skins.

    The triangles keep the file's order, which winds as an MD2's GL command
    triangles do. `traced` is the ray tracer's cache of the triangles.
    """

    name: str
    skin_names: list[str]
    skins: list[Any]  # the images, by skin number
    triangles: np.ndarray  # (num_tris, 3) vertex indices
    texcoords: np.ndarray  # (num_verts, 2) float32
    points: np.ndarray  # (num_frames, num_verts, 3) float32: the int16 positions
    normals: np.ndarray  # (num_frames, num_verts, 3) float32 unit vectors
    traced: Any = None

    @property
    def num_verts(self) -> int:
        return self.points.shape[1]


@dataclass(slots=True)
class MeshModel:
    """An MD3 model: meshes animated by the same frames."""

    num_frames: int
    frames: list[MeshFrame]
    parts: list[MeshPart]


@dataclass(slots=True)
class SpriteFrame:
    width: int
    height: int
    origin_x: int  # the origin's place in the picture
    origin_y: int
    name: str  # the picture


@dataclass(slots=True)
class Sprite:
    num_frames: int
    frames: list[SpriteFrame] = field(default_factory=list)


def _print_bad(reason: str, *args: Any) -> None:
    printing.printf("%s: " + reason + "\n", "Mod_LoadMD2", *args)


def load_md2(name: str, data: bytes, skins: list[Any], find_image: FindImage) -> AliasModel | None:
    """An MD2 model, its skins put in `skins`; None (with a message) if it
    breaks a limit or can't be read."""
    try:
        header = q2md2.read_header(data)
    except FormatError as err:
        reason = str(err)
        if reason.startswith("has wrong version"):
            _print_bad("%s %s", name, reason)
        else:
            _print_bad("model %s %s", name, reason)
        return None
    problems = [
        (header.skin_height > ref_shared.MAX_LBM_HEIGHT,
         f"has a skin taller than {ref_shared.MAX_LBM_HEIGHT}"),
        (header.num_xyz <= 0, "has no vertices"),
        (header.num_xyz > q2md2.MAX_VERTS, "has too many vertices"),
        (header.num_st <= 0, "has no st vertices"),
        (header.num_tris <= 0, "has no triangles"),
        (header.num_frames <= 0, "has no frames"),
    ]
    for broken, reason in problems:
        if broken:
            _print_bad("model %s %s", name, reason)
            return None
    try:
        md2 = q2md2.load_md2(data)
    except FormatError as err:
        _print_bad("model %s %s", name, str(err))
        return None

    num_skins = header.num_skins
    if num_skins > q2md2.MAX_SKINS:
        printing.printf("%s has too many skins (%i > %i), extra sprites will be ignored\n",
                            name, num_skins, q2md2.MAX_SKINS)
        num_skins = q2md2.MAX_SKINS

    frames = [AliasFrame(frame.scale, frame.translate, frame.name,
                         frame.vertices.view(np.uint8).reshape((header.num_xyz, 4)))
              for frame in md2.frames]
    glcmds, counts, st, xyz = _decode_glcmds(md2.glcmds)
    if glcmds and glcmds[-1] != 0:
        _print_bad("Entity %s has possible last element issues with %s verts.", name, glcmds[-1])

    skin_names = md2.skins[:num_skins]
    for i, skin in enumerate(skin_names):
        skins[i] = find_image(skin, ref_shared.ImageType.SKIN)

    return AliasModel(
        skin_width=header.skin_width, skin_height=header.skin_height, num_skins=num_skins,
        num_xyz=header.num_xyz, num_st=header.num_st, num_tris=header.num_tris,
        num_frames=header.num_frames, frames=frames, skin_names=skin_names, glcmds=glcmds,
        glcmds_counts=counts, glcmds_st=np.array(st, dtype=np.float32).reshape((-1, 2)),
        glcmds_xyz=np.array(xyz, dtype=np.intp))


def load_md3(name: str, data: bytes, find_image: FindImage) -> MeshModel | None:
    """An MD3 model with its meshes' skins; None (with a message) if it can't
    be read."""
    try:
        md3 = q2md3.load_md3(data)
    except FormatError as err:
        printing.printf("%s: model %s %s\n", "Mod_LoadMD3", name, str(err))
        return None
    scale = np.full(3, q2md3.XYZ_SCALE, dtype=np.float32)
    frames = [MeshFrame(frame.translate, scale, frame.mins, frame.maxs) for frame in md3.frames]
    parts = [MeshPart(
        mesh.name, mesh.skins,
        [find_image(skin, ref_shared.ImageType.SKIN) for skin in mesh.skins],
        mesh.triangles.astype(np.intp), mesh.texcoords,
        mesh.vertices["position"].astype(np.float32),
        q2md3.decode_normals(mesh.vertices["normal"]),
    ) for mesh in md3.meshes]
    return MeshModel(len(frames), frames, parts)


def _decode_glcmds(words: np.ndarray) -> tuple[list[float], list[int],
                                                list[tuple[float, float]], list[int]]:
    """The GL commands: ints, with the texture coordinates as floats punned
    into them. Returns the list (a count, then s, t, index per vertex, ending
    with 0), the counts, the (s, t)s and the indices."""
    floats = words.view(np.float32)
    glcmds: list[float] = []
    counts: list[int] = []
    st: list[tuple[float, float]] = []
    xyz: list[int] = []
    i = 0
    while i < len(words):
        count = int(words[i])
        i += 1
        glcmds.append(count)
        if not count:
            break
        if i + abs(count) * 3 > len(words):
            break  # the list ends in the middle of a fan or strip
        counts.append(count)
        for _ in range(abs(count)):
            s, t, index = float(floats[i]), float(floats[i + 1]), int(words[i + 2])
            i += 3
            glcmds.extend((s, t, index))
            st.append((s, t))
            xyz.append(index)
    return glcmds, counts, st, xyz


def load_sp2(name: str, data: bytes, skins: list[Any], find_image: FindImage) -> Sprite | None:
    """An SP2 sprite, its frames' pictures put in `skins`."""
    try:
        sp2 = q2sp2.load_sp2(data)
    except FormatError as err:
        printing.printf("%s %s\n", name, str(err))
        return None
    sprite = Sprite(len(sp2.frames), [SpriteFrame(f.width, f.height, f.origin_x, f.origin_y,
                                                  f.name) for f in sp2.frames])
    if sprite.num_frames > q2md2.MAX_SKINS:
        printing.printf("%s has too many frames (%i > %i), extra frames will be ignored\n",
                            name, sprite.num_frames, q2md2.MAX_SKINS)
        sprite.num_frames = q2md2.MAX_SKINS
    for i in range(sprite.num_frames):
        skins[i] = find_image(sprite.frames[i].name, ref_shared.ImageType.SPRITE)
    return sprite


def reload_skins(skins: list[Any], find_image: FindImage, model: Any) -> int:
    """Looks up a model's images again (marking them used by the level);
    returns its frame count, 0 for other models."""
    if isinstance(model, Sprite):
        for i in range(model.num_frames):
            skins[i] = find_image(model.frames[i].name, ref_shared.ImageType.SPRITE)
        return model.num_frames
    if isinstance(model, AliasModel):
        for i in range(model.num_skins):
            skins[i] = find_image(model.skin_names[i], ref_shared.ImageType.SKIN)
        return model.num_frames
    if isinstance(model, MeshModel):
        for part in model.parts:
            part.skins = [find_image(skin, ref_shared.ImageType.SKIN) for skin in part.skin_names]
        return model.num_frames
    return 0


# ------------------------------------------------------------- BSP lumps

# the lumps' fields as the loaders read them, by the C's names
C_FIELDS = {
    q2bsp.Lump.PLANES: ("normal", "dist", "type"),
    q2bsp.Lump.VERTICES: ("point",),
    q2bsp.Lump.NODES: ("planenum", "children", "mins", "maxs", "firstface", "numfaces"),
    q2bsp.Lump.TEXINFO: ("vecs", "flags", "value", "texture", "nexttexinfo"),
    q2bsp.Lump.FACES: ("planenum", "side", "firstedge", "numedges", "texinfo", "styles",
                       "lightofs"),
    q2bsp.Lump.LEAFS: ("contents", "cluster", "area", "mins", "maxs", "firstleafface",
                       "numleaffaces", "firstleafbrush", "numleafbrushes"),
    q2bsp.Lump.EDGES: ("v",),
    q2bsp.Lump.MODELS: ("mins", "maxs", "origin", "headnode", "firstface", "numfaces"),
}


def _funny_size(loader: str, name: str) -> str:
    return f"{loader}: funny lump size in {name}\n"


def lump_records(error: str, base: bytes, info: q2bsp.LumpInfo, lump: q2bsp.Lump) -> np.ndarray:
    """A lump's records; a wrong size drops to the console with `error`."""
    try:
        return q2bsp.lump_records(base, info, lump)
    except FormatError:
        printing.error(ERR_DROP, error)
        raise  # error doesn't return


def lump_rows(error: str, base: bytes, info: q2bsp.LumpInfo,
              lump: q2bsp.Lump) -> list[types.SimpleNamespace]:
    """A lump's records as objects with the C's field names."""
    fields = C_FIELDS[lump]
    rows = [types.SimpleNamespace(**dict(zip(fields, row, strict=True)))
            for row in lump_records(error, base, info, lump).tolist()]
    if lump == q2bsp.Lump.TEXINFO:
        for row in rows:
            row.texture = row.texture.split(b"\0", 1)[0].decode("latin-1")
    return rows


def load_vertexes(name: str, base: bytes, info: q2bsp.LumpInfo) -> list[ref_shared.Vertex]:
    out = []
    for row in lump_rows(_funny_size("Mod_LoadVertexes", name), base, info, q2bsp.Lump.VERTICES):
        vertex = ref_shared.Vertex()
        vertex.position[:] = row.point
        out.append(vertex)
    return out


def load_edges(name: str, base: bytes, info: q2bsp.LumpInfo,
               extra: int) -> list[ref_shared.Edge]:
    """The edges, and `extra` empty ones after them."""
    out = []
    for row in lump_rows(_funny_size("Mod_LoadEdges", name), base, info, q2bsp.Lump.EDGES):
        edge = ref_shared.Edge()
        edge.v[0], edge.v[1] = row.v[0], row.v[1]
        out.append(edge)
    out += [ref_shared.Edge() for _ in range(extra)]
    return out


def load_surfedges(name: str, base: bytes, info: q2bsp.LumpInfo) -> list[int]:
    return lump_records(_funny_size("Mod_LoadSurfedges", name), base, info,
                        q2bsp.Lump.SURF_EDGES).tolist()


def load_lighting(base: bytes, info: q2bsp.LumpInfo) -> bytes | None:
    return base[info.offset:info.offset + info.length] if info.length else None


def load_visibility(base: bytes, info: q2bsp.LumpInfo) -> q2bsp.Visibility | None:
    if not info.length:
        return None
    return q2bsp.Visibility.from_bytes(bytes(base[info.offset:info.offset + info.length]))


def load_planes(name: str, base: bytes, info: q2bsp.LumpInfo) -> list[Plane]:
    out = []
    for row in lump_rows(_funny_size("Mod_LoadPlanes", name), base, info, q2bsp.Lump.PLANES):
        plane = Plane()
        plane.normal[:] = row.normal
        plane.dist = row.dist
        plane.type = row.type
        plane.signbits = sum(1 << j for j in range(3) if plane.normal[j] < 0.0)
        out.append(plane)
    return out


def load_texinfo(name: str, base: bytes, info: q2bsp.LumpInfo, find_image: FindImage,
                 notexture: Any) -> list[ref_shared.TexInfo]:
    """The texture infos, each with its image and its animation chain."""
    rows = lump_rows(_funny_size("Mod_LoadTexinfo", name), base, info, q2bsp.Lump.TEXINFO)
    out = []
    for row in rows:
        texinfo = ref_shared.TexInfo()
        texinfo.vecs[:, :] = row.vecs
        texinfo.flags = row.flags
        image = images.wall_texture(row.texture, find_image)
        if image is None:
            printing.printf("%s: Couldn't load %s\n", "Mod_LoadTexinfo", row.texture)
            image = notexture
        texinfo.image = image
        out.append(texinfo)
    for texinfo, row in zip(out, rows, strict=True):
        texinfo.next = out[row.nexttexinfo] if row.nexttexinfo > 0 else None
    # the animation's frames: around the chain back to the start
    for texinfo in out:
        texinfo.num_frames = 1
        step = texinfo.next
        while step is not None and step is not texinfo:
            texinfo.num_frames += 1
            step = step.next
    return out


def load_nodes(name: str, planes: list[Plane], leafs: list[ref_shared.Leaf],
               num_leafs: int, base: bytes, info: q2bsp.LumpInfo) -> list[ref_shared.Node]:
    """The nodes, linked to their children (nodes and leafs) and their parents."""
    rows = lump_rows(_funny_size("Mod_LoadNodes", name), base, info, q2bsp.Lump.NODES)
    num_nodes = len(rows)
    nodes = []
    for row in rows:
        node = ref_shared.Node()
        # floats, as the C's float minmaxs: numpy shorts made culling slower
        node.minmaxs[0:3] = [float(v) for v in row.mins]
        node.minmaxs[3:6] = [float(v) for v in row.maxs]
        if row.planenum < 0 or row.planenum >= len(planes):
            printing.error(ERR_DROP, "%s: Incorrect %i < %i planenum.\n",
                               "Mod_LoadNodes", row.planenum, len(planes))
        node.plane = planes[row.planenum]
        node.first_surface = row.firstface
        node.num_surfaces = row.numfaces
        node.contents = ref_shared.CONTENTS_NODE
        for child in row.children:
            if child >= 0:
                if child >= num_nodes:
                    printing.error(ERR_DROP, "%s: Incorrect %i nodenum as leaf.\n",
                                       "Mod_LoadNodes", child)
            elif -1 - child >= num_leafs:
                printing.error(ERR_DROP, "%s: Incorrect %i leafnum.\n",
                                   "Mod_LoadNodes", -1 - child)
        nodes.append(node)
    for node, row in zip(nodes, rows, strict=True):
        node.children = [nodes[child] if child >= 0 else leafs[-1 - child]
                         for child in row.children]
    _set_parents(nodes[0])
    # Yamagi numbers the leafs here for the software renderer; GL doesn't use it
    return nodes


def _set_parents(root: ref_shared.Node) -> None:
    root.parent = None
    stack = [root]
    while stack:
        node = stack.pop()
        if node.contents != ref_shared.CONTENTS_NODE:
            continue
        for child in node.children:
            child.parent = node
            stack.append(child)


def point_in_leaf(point: Any, node: Any) -> Any:
    """The leaf the point is in, from the node down."""
    if node is None:
        printing.error(ERR_DROP, "%s: bad node.\n", "Mod_PointInLeaf")
    while node.contents == ref_shared.CONTENTS_NODE:
        plane = node.plane
        if vectors.dot_product(point, plane.normal) - plane.dist > 0:
            node = node.children[0]
        else:
            node = node.children[1]
    return node
