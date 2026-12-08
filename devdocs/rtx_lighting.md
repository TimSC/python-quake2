# Per-cluster light lists (RTX renderer)

The *per-cluster light lists* increment of `devdocs/rtx_plan.md`: done, CPU
side and renderer integration. This document records what was built and the
decisions taken; the progress entry and its verification live in
`devdocs/rtx_plan.md`.

Q2RTX does not sample one level-wide distribution of emissive polygons. It
collects every emissive world polygon as a *light polygon*, assigns each to the
visibility cluster containing its centre, builds a list per cluster of the
lights that cluster can see, and the shader samples the list of the cluster the
hit surface belongs to. The port follows that model.

## Q2RTX reference

- `Q2RTX/src/refresh/vkpt/bsp_mesh.c`: `get_triangle_off_center` (lookup point),
  `append_light_poly` / `collect_one_light_poly` / `collect_light_polys`,
  `light_affects_cluster`.
- `Q2RTX/src/common/bsp.c::BSP_PointLeaf` — the node-tree walk that places a
  point in a leaf (and thus a cluster).
- `Q2RTX/src/refresh/vkpt/shader/light_lists.h` — the shader-side sampling.
- `MAX_LIGHTS_PER_CLUSTER = 1024` (mirrored in the port).

A light joins a cluster when the light's own cluster sees that cluster in the
PVS *and* the light's plane does not lie wholly behind the cluster's bounding
box. The shader samples the list of the hit primitive's cluster.

## Done — CPU side (built and tested)

- `q2data/bsp.py`: `point_leaf(bsp, point, model=0)` and `point_cluster(bsp,
  point, model=0)` — the `BSP_PointLeaf` node walk (`nodes` with negative
  `children` = `-(leaf+1)`, `LEAF.cluster`). Both exported.
- `quake2/client/renderer/vulkan/light_lists.py` (new module):
  - `cluster_points(positions, indices, offset=1.0)` — `get_triangle_off_center`:
    the centroid pushed `offset` along the unit normal so the lookup point lands
    inside a leaf, not on a boundary plane. Degenerate triangles keep the centroid.
  - `assign_clusters(bsp, points)` — the cluster containing each point.
  - `cluster_bounds(positions, indices, clusters, num_clusters)` — per-cluster
    AABBs, the union of each cluster's triangle corners (`np.minimum.at` /
    `np.maximum.at`); clusters no triangle belongs to keep the empty `min > max`
    box that `light_affects_cluster` culls on.
  - `light_affects_cluster(vertices, mins, maxs)` — plane-vs-box cull: empty box
    culled, degenerate normal kept, culled only when all 8 box corners are behind
    the light's plane.
  - `collect_cluster_lights(bsp, light_clusters, light_vertices, mins, maxs)` —
    PVS-gated per-cluster light indices (`visibility.cluster_vis(c, PVS, n)`,
    falls back to all-visible when `num_clusters == 0`) → `(offsets, indices)`
    with `num_clusters + 1` offsets.
  - `_pack_distribution(vertices, areas, radiance, emitters)` — the `(n, 3, 4)`
    rows the shader binary-searches: cumsum probability in `[:, 0, 3]` (forced
    `1.0` on the last), `areas / probabilities` in `[:, 1, 3]`, emitter index in
    `[:, 2, 3]`. The layout the old single-distribution path used. *(Superseded
    by the restructure below.)*
  - `build_light_lists(bsp, positions, indices, radiance, surface_stride)` →
    `ClusterLightLists(polygons, offsets, surface_clusters, num_clusters)`.
    `radiance` is per-triangle emissive power (zero = not a light); `emitters`
    index the surface buffer as `triangle_index * surface_stride`.
- `tests/unit/test_vulkan_light_lists.py`: **14 tests, all passing** — node walk
  (interior leaf 6 / cluster 0, wall leaves cluster −1), `cluster_points`
  (push-off + degenerate), `cluster_bounds` (unite + empty),
  `light_affects_cluster`, `collect_cluster_lights` (PVS and non-PVS),
  `build_light_lists` (empty emissive, emissive collection, `surface_clusters`
  vs the leaf walk). Fixtures come from `tests/q2data/builders.py::box_room`.

## Done — renderer integration

### 1. `world.py`

- `_polygon_lights` is gone; `WorldTracer.__init__` calls
  `light_lists.build_light_lists(bsp, mesh.positions, mesh.indices,
  surfaces[: len(mesh.indices), 0, 3], self.surface_stride)`.
- Three uploads replace the single distribution upload: `light_polygons`
  (the packed runs, ending with the level-wide fallback run), `cluster_offsets`
  (`num_clusters + 2` `int32`) and `surface_clusters` (`num_triangles`
  `int32`). All three join the `storage` tuple, so the descriptor bindings
  after them shift by two and the history buffers move from 5/6 to 7/8 in
  `world.comp`, `exposure.comp`, `resolve.comp`, `upscale.comp`, `bloom.comp`
  and `tone_curve.comp` (the upscale output/display bindings shift with them).

### 2. `world.comp`

- New bindings: 5 `cluster_offsets[]`, 6 `surface_clusters[]`.
- `polygon_lighting` takes the hit surface: world triangles
  (`surface / SURFACE_VECTORS < surface_clusters.length()`) search their
  cluster's `[offsets[c], offsets[c + 1])` run; instances search the level-wide
  run bracketed by the last two offsets. The same generalized binary search
  covers both (each run's cumulative distribution restarts at one).

### 3. The alias cluster problem — the key decision

The ray query exposes only `instanceCustomIndex` (plus geometry/primitive
index), **not a per-instance id**. The port sets the custom index to the shared
surface-block offset — `world.py::_alias_data` builds
`surface_offsets[material_key]` keyed by `(mesh, posed vertices, skin)` and each
`TriangleInstance(address, offset, transform, mask)` reuses it — so instances of
the same mesh+pose+skin share a custom index even at different world origins.
Therefore `surface_clusters[custom_index + primitive_index]` cannot give a
per-instance cluster for aliases.

Options:

- **A. GPU `point_leaf`.** Upload the node tree + planes; the shader walks them
  from the world-space hit point. Uniform (world + alias + moving), correct, no
  per-instance data. Cost: a node walk per shaded point (~one occlusion test;
  cacheable per hit). Not Q2RTX's CPU approach, but the only shader-side way to
  get per-instance clusters under ray queries.
- **B. World-only per-cluster; aliases keep the global distribution.** Simplest,
  no regression (aliases sample all world lights as today, occlusion-tested).
  Lands the mechanism for world surfaces, which carry most lights. Aliases do not
  benefit yet.
- **C. Unique custom index per instance.** Breaks
  `surface = (custom_index + primitive_index) * stride` indexing and would need
  surface data duplicated per instance (memory regression). Not recommended.

**Decision taken: B.** World surfaces sample their cluster's run; instances
(aliases, moving brushes) sample the level-wide run that `build_light_lists`
appends after the per-cluster runs, so they keep exactly the distribution they
had before — no regression, and Q2RTX lights instances from model lights anyway
(a later increment). Option A (a GPU `point_leaf` walk from the world-space hit
point) stays the follow-up if per-instance clustering is ever wanted under ray
queries.

## Verification (landed)

- `venv/bin/python -m pytest tests/unit tests/q2data -q`: 1098 passed, among
  them the 16 light-list tests and the reworked
  `test_emissive_polygon_sampling_uses_area_and_emission` (now checks the
  fallback run); mypy strict over `q2data` and Ruff clean; the `q2data` wheel
  test passes.
- A/B renders on DataRTX against the stashed global-distribution build
  (same flags, same day): base1 mean absolute difference 0.43/255, max 10,
  five pixels above 8 of 307,200; q2dm1 mean 2.1, max 34, four pixels above
  32. base2 and q2rdm2-phx (PHS) render cleanly. The lists are near-complete
  for the clusters the views see; the residue is sampling noise.
- `build_light_lists` on base1: 0.712 s once per map load (1446 clusters),
  off the frame path. The demo timedemo was not rerun: no `.dm2` locally.

## Restructure — Q2RTX's indexed interaction buffer

The lists were later reworked to Q2RTX's layout and `inject_model_lights`
landed (the progress entry and its verification live in
`devdocs/rtx_plan.md`):

- Each light polygon is stored once (`polygons`: `(n, LIGHT_POLY_VEC4S, 4)` —
  the three corners in `[:, 0:3]`, the emitter surface in `[:, 3, 0]` and the
  radiance in `[:, 3, 1]`), not duplicated into every run that sees it.
  `_pack_distribution` and its CDF runs are gone; the per-cluster lists are
  index ranges instead: `offsets` (`num_clusters + 2` `int32`, CSR) and
  `lights` (the index list), with the level-wide run at the end bracketed by
  the last two offsets. `collect_cluster_lights` returns `(offsets, indices)`
  and `build_light_lists` concatenates the per-cluster runs with the
  level-wide `arange`.
- `inject_model_lights` (parity port of `vertex_buffer.c`) merges the
  per-frame instanced model lights into the lists: a PVS-gated reservation
  per cluster, the model polygon indices appended into it, Q2RTX's overflow
  warning with the static-list fallback (`copy_bsp_lights`), and out-of-range
  clusters joining no list. `world.py` runs it per frame, rebuilding the
  interaction buffer only when the instanced lights change.
- `world.comp` gains binding 7 `light_list[]`, so History and the buffers
  after it shift by one (history 8/9, previous history 9). `polygon_lighting`
  walks the cluster's list, samples proportional to each light's mass (the
  triangle area × the tail radiance), reads a world light's colour from its
  emitter surface and a model light's (`emitter = -1`) from its polygon tail.
- The rework is byte-identical to the CDF layout where they overlap: four
  q2dm1 viewpoints render the same pixels as before the restructure.

## Follow-ups

- Option A (GPU node walk) for per-instance clusters, if model lights ever
  need it.
- `cluster_points` uses one offset (`1.0`) for both the light polygons and
  the surface clusters, so the shader's lookup and the CPU's collection agree
  by construction; Q2RTX uses `0.01` for primitives, which would only matter
  if the two ever disagreed.
- The per-cluster collection loop (`collect_cluster_lights`) is plain Python;
  if big maps ever show it in map-load times, vectorise the plane-vs-box cull.