"""The renderers' model cache and brush model loading, shared by gl1 and gl3.

``ModelCache`` keeps the loaded models (slot 0 is always the world), loads
MD2, SP2 and BSP models (and MD3, for vkpt) into the renderer's model structures, and handles
registration (which models and images a level still uses). What differs
between the renderers (their model and surface classes, images, warp
surfaces and lightmaps) comes in through ``ModelHooks``.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np

from q2data import FormatError
from q2data import bsp as q2bsp
from q2data import md2 as q2md2
from q2data import md3 as q2md3
from q2data import sp2 as q2sp2
from quake2.client.renderer import shared as ref_shared
from quake2.client.renderer.files import models, pvs
from quake2.client.renderer.shared import Model, ModelType
from quake2.engine import printing
from quake2.engine.protocol import ERR_DROP
from quake2.shared.contents import SURF_SKY, SURF_TRANS33, SURF_TRANS66, SURF_WARP

MAX_MOD_KNOWN = 512


def _error(message: str) -> None:
    printing.error(ERR_DROP, message)


def _print(text: str) -> None:
    printing.printf("%s", text)


@dataclass(slots=True)
class ModelHooks:
    """The renderer-specific parts of model loading."""

    find_image: Callable[..., Any]
    notexture: Callable[[], Any]             # the image for missing textures
    subdivide_surface: Callable[[Any, Any], None]   # (model, surface): cut up warps
    fix_surface_sky: Callable[[], bool]      # r_fixsurfsky
    begin_lightmaps: Callable[[Any], None]
    create_surface_lightmap: Callable[[Any], None]
    build_polygon: Callable[[Any, Any], None]       # (model, surface)
    end_lightmaps: Callable[[], None]
    load_file: Callable[[str], tuple[int, Any]]
    free_file: Callable[[Any], None]
    cvar_get: Callable[[str, str, int], Any]
    # Q2RTX's vkpt: load an .md2's .md3, where there is one, in its place
    md3: bool = False


class ModelCache:
    """Loaded models, by slot (the C's mod_known)."""

    def __init__(self, hooks: ModelHooks) -> None:
        self.hooks = hooks
        self.known = [Model() for _ in range(MAX_MOD_KNOWN)]
        self.num_known = 0
        self.max_used = 0
        self.registration_sequence = 0
        self.novis = bytearray(q2bsp.MAX_MAP_LEAFS // 8)

    # ----------------------------------------------------------- bookkeeping

    def init(self) -> None:
        self.max_used = 0
        self.novis[:] = b"\xff" * len(self.novis)

    def has_free_space(self) -> bool:
        """Whether as many free slots remain as the level uses."""
        used = sum(1 for mod in self.known[:self.num_known]
                   if mod.name and mod.registration_sequence == self.registration_sequence)
        self.max_used = max(self.max_used, used)
        return self.num_known + self.max_used < MAX_MOD_KNOWN

    def cluster_pvs(self, cluster: int, model: Any) -> bytes | bytearray:
        """The decompressed PVS row of a cluster (all visible without vis)."""
        if cluster == -1 or model.vis is None:
            return self.novis
        vis = model.vis  # q2data.bsp.Visibility: data is the whole lump
        return pvs.decompress_vis(
            vis.data[int(vis.offsets[cluster, q2bsp.VisType.PVS]):], (vis.num_clusters + 7) >> 3)

    def list_command(self) -> None:
        """modellist: the loaded models and their sizes."""
        total = used = 0
        _print("Loaded models:\n")
        for mod in self.known[:self.num_known]:
            in_use = ""
            if mod.registration_sequence == self.registration_sequence:
                in_use = "*"
                used += 1
            if not mod.name:
                continue
            _print(f"{mod.extra_data_size:8} : {mod.name} {in_use}\n")
            total += mod.extra_data_size
        _print(f"Total resident: {total}\n")
        free = self.has_free_space()
        _print(f"Used {used} of {self.max_used} models"
               f"{', has free space' if free else ''}.\n")

    def free(self, mod: Any) -> None:
        mod.reset()

    def free_all(self) -> None:
        for mod in self.known[:self.num_known]:
            if mod.extra_data_size:
                self.free(mod)

    # ---------------------------------------------------------- registration

    def begin_registration(self, map_name: str) -> Any:
        """Start a level: load (or keep) its world model, returned."""
        self.registration_sequence += 1
        full_name = f"maps/{map_name}.bsp"
        # a different map is freed first, so slot 0 is always the world
        flushmap = self.hooks.cvar_get("flushmap", "0", 0)
        if self.known[0].name != full_name or flushmap.value:
            self.free(self.known[0])
        return self.for_name(full_name, None, True)

    def register(self, name: str, world: Any) -> Any | None:
        """A model the level uses (and its images)."""
        mod = self.for_name(name, world, False)
        if mod is None:
            return None
        mod.registration_sequence = self.registration_sequence
        if mod.type == ModelType.BRUSH:
            for texinfo in mod.texinfo[:mod.num_texinfo]:
                texinfo.image.registration_sequence = self.registration_sequence
        else:
            # numframes is unused for SP2 but set anyway
            mod.num_frames = models.reload_skins(
                mod.skins, self.hooks.find_image, mod.extra_data)
        return mod

    def end_registration(self, image_has_free_space: Callable[[], bool],
                         free_unused_images: Callable[[], None]) -> None:
        """Free the models (and images) the level doesn't use, if space is short."""
        if self.has_free_space() and image_has_free_space():
            return  # should be enough space to load the next maps
        for mod in self.known[:self.num_known]:
            if mod.name and mod.registration_sequence != self.registration_sequence:
                self.free(mod)
        free_unused_images()

    # -------------------------------------------------------------- loading

    def for_name(self, name: str, parent: Any | None, crash: bool) -> Any | None:
        """The model of a name, loading it if needed; "*n" is an inline model
        of parent (the world)."""
        if not name:
            _error("Mod_ForName: NULL name")
        if name[0] == "*" and parent is not None:
            try:
                i = int(name[1:])
            except ValueError:
                i = 0
            if i < 1 or i >= parent.num_submodels:
                _error("Mod_ForName: bad inline model number")
            return parent.submodels[i]

        for mod in self.known[:self.num_known]:
            if mod.name and mod.name == name:
                return mod

        slot = next((i for i in range(self.num_known) if not self.known[i].name),
                    self.num_known)
        if slot == self.num_known:
            if self.num_known == MAX_MOD_KNOWN:
                _error("Mod_ForName: mod_numknown == MAX_MOD_KNOWN")
            self.num_known += 1
        mod = self.known[slot]
        mod.name = name

        length, buf = self._load_model_file(name)
        if buf is None:
            if crash:
                _error(f"Mod_ForName: {name} not found")
            mod.name = None
            return None

        ident = bytes(buf[:4])
        if ident == q2md3.MD3_IDENT and self.hooks.md3:
            mod.extra_data = models.load_md3(name, bytes(buf[:length]), self.hooks.find_image)
            if mod.extra_data is None:
                _error(f"Mod_ForName: Failed to load {name}")
            mod.type = ModelType.ALIAS
            mod.mins[:] = -32
            mod.maxs[:] = 32
        elif ident in (q2md2.MD2_IDENT, q2sp2.SP2_IDENT):
            loaders = models
            data = bytes(buf[:length])
            if ident == q2md2.MD2_IDENT:
                mod.extra_data = loaders.load_md2(name, data, mod.skins, self.hooks.find_image)
                if mod.extra_data is not None:
                    mod.type = ModelType.ALIAS
                    mod.mins[:] = -32
                    mod.maxs[:] = 32
            else:
                mod.extra_data = loaders.load_sp2(name, data, mod.skins, self.hooks.find_image)
                if mod.extra_data is not None:
                    mod.type = ModelType.SPRITE
            if mod.extra_data is None:
                _error(f"Mod_ForName: Failed to load {name}")
        elif ident == q2bsp.BSP_IDENT:
            self._load_brush_model(mod, buf)
        else:
            _error(f"Mod_ForName: unknown fileid for {name}")

        mod.extra_data_size = length  # the file size stands in for the C's hunk size
        self.hooks.free_file(buf)
        return mod

    def _load_model_file(self, name: str) -> tuple[int, Any]:
        """The file of a model: with md3, an .md2's .md3 if there is one (as
        Q2RTX's MOD_ForName; it is loaded by its ident, as some of Q2RTX's
        .md3 files hold MD2s)."""
        stem, extension = name[:-4], name[-4:]
        if self.hooks.md3 and extension == ".md2":
            length, buf = self.hooks.load_file(stem + ".md3")
            if buf is not None:
                return length, buf
        return self.hooks.load_file(name)

    def _load_brush_model(self, mod: Any, buffer: Any) -> None:
        if mod is not self.known[0]:
            _error("Mod_LoadBrushModel: Loaded a brush model after the world")
        try:
            lumps = q2bsp.read_header(buffer)
        except FormatError as err:
            _error(f"Mod_LoadBrushModel: {mod.name} {err}")
        mod.type = ModelType.BRUSH
        name, base, lump = mod.name, buffer, q2bsp.Lump

        loaders = models
        mod.vertexes = loaders.load_vertexes(name, base, lumps[lump.VERTICES])
        mod.num_vertexes = len(mod.vertexes)
        # one more edge, as Yamagi's (for the software renderer's sky box)
        mod.edges = loaders.load_edges(name, base, lumps[lump.EDGES], 1)
        mod.num_edges = len(mod.edges) - 1
        mod.surfedges = loaders.load_surfedges(name, base, lumps[lump.SURF_EDGES])
        mod.num_surfedges = len(mod.surfedges)
        mod.light_data = loaders.load_lighting(base, lumps[lump.LIGHTING])
        mod.planes = loaders.load_planes(name, base, lumps[lump.PLANES])
        mod.num_planes = len(mod.planes)
        mod.texinfo = loaders.load_texinfo(name, base, lumps[lump.TEXINFO],
                                           self.hooks.find_image, self.hooks.notexture())
        mod.num_texinfo = len(mod.texinfo)
        self._load_faces(mod, base, lumps[lump.FACES])
        self._load_marksurfaces(mod, base, lumps[lump.LEAF_FACES])
        mod.vis = loaders.load_visibility(base, lumps[lump.VISIBILITY])
        self._load_leafs(mod, base, lumps[lump.LEAFS])
        mod.nodes = loaders.load_nodes(name, mod.planes, mod.leafs, mod.num_leafs, base,
                                       lumps[lump.NODES])
        mod.num_nodes = len(mod.nodes)
        self._load_submodels(mod, base, lumps[lump.MODELS])
        mod.num_frames = 2  # regular and alternate animation

    def _load_submodels(self, mod: Any, base: Any, lump: q2bsp.LumpInfo) -> None:
        rows = models.lump_rows(f"Mod_LoadSubmodels: funny lump size in {mod.name}",
                                      base, lump, q2bsp.Lump.MODELS)
        mod.submodels = []
        mod.num_submodels = len(rows)
        for i, row in enumerate(rows):
            # the first copies the world as its template, the others the first
            out = copy.copy(mod if i == 0 else mod.submodels[0])
            # the copy shares the parent's arrays, as the C's does; these need
            # their own storage
            out.mins = out.mins.copy()
            out.maxs = out.maxs.copy()
            out.origin = out.origin.copy()
            out.name = f"*{i}"
            for j in range(3):
                # spread the mins / maxs by a pixel
                out.mins[j] = row.mins[j] - 1
                out.maxs[j] = row.maxs[j] + 1
                out.origin[j] = row.origin[j]
            out.radius = pvs.radius_from_bounds(out.mins, out.maxs)
            out.first_node = row.headnode
            out.first_model_surface = row.firstface
            out.num_model_surfaces = row.numfaces
            out.num_leafs = 0  # visleafs
            if out.first_node >= mod.num_nodes:
                _error(f"Mod_LoadSubmodels: Inline model {i} has bad firstnode")
            mod.submodels.append(out)

    @staticmethod
    def _surface_extents(mod: Any, surface: Any) -> None:
        """Fill in surface.texture_mins and surface.extents."""
        mins = [999999.0, 999999.0]
        maxs = [-99999.0, -99999.0]
        vecs = surface.texinfo.vecs
        for i in range(surface.num_edges):
            e = mod.surfedges[surface.first_edge + i]
            v = mod.vertexes[mod.edges[e].v[0] if e >= 0 else mod.edges[-e].v[1]].position
            for j in range(2):
                value = v[0] * vecs[j][0] + v[1] * vecs[j][1] + v[2] * vecs[j][2] + vecs[j][3]
                mins[j] = min(mins[j], value)
                maxs[j] = max(maxs[j], value)
        for i in range(2):
            low, high = math.floor(mins[i] / 16), math.ceil(maxs[i] / 16)
            surface.texture_mins[i] = low * 16
            surface.extents[i] = (high - low) * 16

    def _load_faces(self, mod: Any, base: Any, lump: q2bsp.LumpInfo) -> None:
        hooks = self.hooks
        rows = models.lump_rows(f"Mod_LoadFaces: funny lump size in {mod.name}",
                                      base, lump, q2bsp.Lump.FACES)
        mod.surfaces = []
        mod.num_surfaces = len(rows)
        hooks.begin_lightmaps(mod)
        for row in rows:
            out = ref_shared.Surface()
            mod.surfaces.append(out)
            out.first_edge = row.firstedge
            out.num_edges = row.numedges
            out.flags = ref_shared.SURF_PLANEBACK if row.side else 0
            out.polys = []

            if row.planenum < 0 or row.planenum >= mod.num_planes:
                _error(f"Mod_LoadFaces: Incorrect {row.planenum} planenum.")
            out.plane = mod.planes[row.planenum]
            if row.texinfo < 0 or row.texinfo >= mod.num_texinfo:
                _error("Mod_LoadFaces: bad texinfo number")
            out.texinfo = mod.texinfo[row.texinfo]
            self._surface_extents(mod, out)

            # lighting info
            out.styles = list(row.styles)
            offset = row.lightofs
            out.samples = None if offset == -1 else memoryview(mod.light_data)[offset:]

            # drawing flags
            flags = out.texinfo.flags
            if flags & SURF_WARP:
                out.flags |= ref_shared.SURF_DRAWTURB
                for i in range(2):
                    out.extents[i] = 16384
                    out.texture_mins[i] = -8192
                hooks.subdivide_surface(mod, out)  # cut up the polygon for warps
            if hooks.fix_surface_sky() and flags & SURF_SKY:
                out.flags |= ref_shared.SURF_DRAWSKY

            # lightmaps and polygons
            if not flags & (SURF_SKY | SURF_TRANS33 | SURF_TRANS66
                            | SURF_WARP):
                hooks.create_surface_lightmap(out)
            if not flags & SURF_WARP:
                hooks.build_polygon(mod, out)
        hooks.end_lightmaps()

    @staticmethod
    def _load_leafs(mod: Any, base: Any, lump: q2bsp.LumpInfo) -> None:
        rows = models.lump_rows(f"Mod_LoadLeafs: funny lump size in {mod.name}",
                                      base, lump, q2bsp.Lump.LEAFS)
        mod.leafs = []
        mod.num_leafs = len(rows)
        for row in rows:
            out = ref_shared.Leaf()
            mod.leafs.append(out)
            for j in range(3):
                # floats, as the C's float minmaxs (much faster in R_CullBox
                # than numpy int16)
                out.minmaxs[j] = float(row.mins[j])
                out.minmaxs[3 + j] = float(row.maxs[j])
            out.contents = row.contents
            out.cluster = row.cluster
            out.area = row.area
            first = row.firstleafface & 0xFFFF
            out.num_mark_surfaces = row.numleaffaces & 0xFFFF
            # a slice of the model's marksurfaces, the C's pointer into them
            out.mark_surfaces = mod.mark_surfaces[first:first + out.num_mark_surfaces]
            if first + out.num_mark_surfaces > mod.num_mark_surfaces:
                _error(f"Mod_LoadLeafs: wrong marksurfaces position in {mod.name}")

    @staticmethod
    def _load_marksurfaces(mod: Any, base: Any, lump: q2bsp.LumpInfo) -> None:
        # the C reads them as (signed) shorts
        numbers = models.lump_records(
            f"Mod_LoadMarksurfaces: funny lump size in {mod.name}", base, lump,
            q2bsp.Lump.LEAF_FACES).astype(np.int16).tolist()
        mod.mark_surfaces = []
        mod.num_mark_surfaces = len(numbers)
        for j in numbers:
            if j < 0 or j >= mod.num_surfaces:
                _error("Mod_LoadMarksurfaces: bad surface number")
            mod.mark_surfaces.append(mod.surfaces[j])
