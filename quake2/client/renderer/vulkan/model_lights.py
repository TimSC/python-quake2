"""Model lights, ported from Q2RTX's ``models.c`` and ``main.c``.

A model whose skin material carries Q2RTX's ``is_light`` flag (``MATERIAL_FLAG_LIGHT``)
*and* an emissive image emits light from its triangles. Q2RTX does this in three
stages; this module ports the first two, which are the CPU side:

* ``extract_model_lights`` (``models.c``) runs once per model at load. It counts the
  model's light triangles and pulls them out as *light polygons* — the triangle's
  three vertices, an off-centre lookup point, the emissive colour and an emissive
  factor. It refuses (warning and skipping the whole model) on the limitations its
  extraction cannot handle: a light material on a mesh with more than one skin, a
  model with more than one vertex-animation frame, or skeletal animation.
* ``instance_model_lights`` (``main.c``) runs per visible entity per frame. It maps
  each light polygon into world space with the entity transform, gives it the
  visibility cluster that contains its off-centre point (``BSP_PointLeaf``), and
  drops the ones that land in no cluster (``cluster < 0``).

The third stage — ``inject_model_lights`` in ``vertex_buffer.c``, which merges the
instanced lights into the per-cluster light lists the shader samples — lives in
``light_lists.py`` next to the lists it merges into, and ``WorldTracer`` runs it
per frame. On the current data no model skin is flagged ``is_light``, so the
extraction finds nothing and the pipeline is a no-op.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from q2data import bsp as q2bsp
from q2data.bsp import Bsp

from .light_lists import cluster_points

# Q2RTX's main.c caps the per-frame model light count at this (MAX_MODEL_LIGHTS).
MAX_MODEL_LIGHTS = 16384


@dataclass(slots=True)
class LightPoly:
    """One light triangle (Q2RTX's ``light_poly_t``).

    ``positions`` are the triangle's three corners in model space until the light is
    instanced, then in world space. ``off_center`` is the centroid pushed along the
    normal, the point the cluster is looked up by. ``cluster`` is ``-1`` until
    ``instance_model_lights`` assigns it. ``emitter`` is the surface record a
    brush model's light came from (its first row in the surface buffer), whose
    light style it follows; ``-1`` for a model's.
    """

    positions: np.ndarray  # (3, 3) float32
    off_center: np.ndarray  # (3,) float32
    color: tuple[float, float, float]
    cluster: int = -1
    emissive_factor: float = 1.0
    emitter: int = -1
    # brought to last frame's adapted luminance by the shader (a beam's)
    adapted: bool = False


@dataclass(slots=True)
class ModelMesh:
    """One mesh of a model as ``extract_model_lights`` reads it.

    Q2RTX reads these from a ``maliasmesh_t`` and its per-skin ``pbr_material_t``;
    the caller maps a model's geometry and skin material onto it. ``light_color``,
    ``entire_texture_emissive`` and ``light_texcoord_area`` come from the emissive
    image (Q2RTX's ``image_emissive->light_color`` and its light texcoord bounds),
    which the caller resolves from the skin's ``_light`` map.
    """

    positions: np.ndarray  # (num_verts, 3) float32, model space
    indices: np.ndarray  # (num_tris, 3) <u4
    num_skins: int = 1
    is_light: bool = False
    has_emissive: bool = False
    light_color: tuple[float, float, float] = (0.0, 0.0, 0.0)
    entire_texture_emissive: bool = True
    light_texcoord_area: float = 1.0


def extract_model_lights(
    meshes: Sequence[ModelMesh],
    num_frames: int,
    has_skeleton: bool,
    name: str,
    warn: Callable[[str], None],
) -> list[LightPoly]:
    """The model's light triangles, or ``[]`` if it has none or is unsupported.

    Mirrors Q2RTX's ``extract_model_lights``: count the light triangles, refuse the
    model (warning through ``warn``) when its light materials cannot be extracted —
    more than one skin on a light mesh, more than one animation frame, or skeletal
    animation — and otherwise emit one ``LightPoly`` per light triangle with the
    off-centre lookup point and the emissive colour and factor.
    """
    num_lights = 0
    for mesh_idx, mesh in enumerate(meshes):
        if mesh.is_light and mesh.has_emissive:
            if mesh.num_skins != 1:
                warn(
                    f"Warning: model {name} mesh {mesh_idx} has LIGHT material(s) but "
                    f"more than 1 skin ({mesh.num_skins}), which is unsupported.\n"
                )
                return []
            num_lights += len(mesh.indices)
    if num_lights == 0:
        return []

    if num_frames > 1:
        warn(
            f"Warning: model {name} has LIGHT material(s) but more than 1 vertex "
            f"animation frame, which is unsupported.\n"
        )
        return []
    if has_skeleton:
        warn(
            f"Warning: model {name} has LIGHT material(s) and skeletal animations, "
            f"which is unsupported.\n"
        )
        return []

    lights: list[LightPoly] = []
    for mesh in meshes:
        if not (mesh.is_light and mesh.has_emissive):
            continue
        # A partially emissive texture is treated as uniformly emissive and dimmed
        # by the emissive region's area fraction, as Q2RTX does.
        factor = 1.0 if mesh.entire_texture_emissive else mesh.light_texcoord_area
        triangles = mesh.positions[mesh.indices]
        off_centers = cluster_points(mesh.positions, mesh.indices)
        for tri_idx in range(len(mesh.indices)):
            lights.append(
                LightPoly(
                    positions=np.ascontiguousarray(triangles[tri_idx], dtype="<f4"),
                    off_center=np.ascontiguousarray(off_centers[tri_idx], dtype="<f4"),
                    color=mesh.light_color,
                    emissive_factor=factor,
                )
            )
    return lights


def instance_model_lights(
    light_polys: Sequence[LightPoly],
    transform: np.ndarray,
    bsp: Bsp,
) -> list[LightPoly]:
    """The lights in world space with their clusters (Q2RTX's ``instance_model_lights``).

    Each light's vertices and off-centre point are mapped through ``transform`` (a
    row-major affine matrix, ``world = transform[:3, :3] @ p + transform[:3, 3]``),
    the off-centre point is looked up in the BSP's node tree for its visibility
    cluster, and lights that land in no cluster (``cluster < 0``) are dropped. The
    result is capped at ``MAX_MODEL_LIGHTS``, as Q2RTX breaks on overflow; the
    renderer enforces the frame-wide budget across entities.
    """
    matrix = np.asarray(transform, dtype="<f4")
    rotation = matrix[:3, :3]
    translation = matrix[:3, 3]
    instanced: list[LightPoly] = []
    for light in light_polys:
        if len(instanced) >= MAX_MODEL_LIGHTS:
            break
        positions = light.positions @ rotation.T + translation
        off_center = light.off_center @ rotation.T + translation
        cluster = q2bsp.point_cluster(bsp, off_center)
        if cluster < 0:
            continue
        instanced.append(
            LightPoly(
                positions=np.ascontiguousarray(positions, dtype="<f4"),
                off_center=np.ascontiguousarray(off_center, dtype="<f4"),
                color=light.color,
                cluster=cluster,
                emissive_factor=light.emissive_factor,
                emitter=light.emitter,
            )
        )
    return instanced
