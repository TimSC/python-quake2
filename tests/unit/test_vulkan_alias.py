"""The RTX shadow pose uses the model's existing GL3 interpolation."""

import numpy as np
import pytest

from q2data.md2 import write_md2
from quake2.client.renderer.files.models import load_md2
from quake2.client.renderer.gl3.entities import entity_matrix
from quake2.client.renderer.mesh import frame_lerp, lerp_vertices
from quake2.client.renderer.vulkan.alias import alias_shadow, alias_surfaces, alias_triangles
from quake2.client.scene import Entity
from tests.q2data.builders import cube_model


def test_alias_shadow_matches_gl3_pose_and_rotation() -> None:
    model = load_md2("*test", write_md2(cube_model()), [None], lambda *_: None)
    assert model is not None
    entity = Entity(
        angles=np.array([20, 35, 10], dtype=np.float32),
        origin=np.array([40, 5, 2], dtype=np.float32),
        oldorigin=np.array([38, 0, 1], dtype=np.float32),
        frame=1,
        oldframe=0,
        backlerp=0.4,
    )
    expected = np.zeros((model.num_xyz, 4), dtype=np.float32)
    current, previous = model.frames[1], model.frames[0]
    lerp_vertices(
        False,
        model.num_xyz,
        current,
        previous,
        expected,
        *frame_lerp(entity, current, previous, entity.backlerp),
    )
    pose = alias_shadow(entity, model)
    np.testing.assert_array_equal(
        np.frombuffer(pose.vertices, "<f4").reshape(-1, 3), expected[:, :3]
    )
    raster = entity.copy()
    raster.angles[0] *= -1
    np.testing.assert_array_equal(pose.transform, entity_matrix(raster).T[:3])


def test_bad_frame_uses_gl3_fallback_without_mutating_entity() -> None:
    model = load_md2("*test", write_md2(cube_model()), [None], lambda *_: None)
    assert model is not None
    entity = Entity(frame=999, oldframe=1, backlerp=0.5)
    reference = Entity(frame=0, oldframe=0, backlerp=0.5)

    assert alias_shadow(entity, model).vertices == alias_shadow(reference, model).vertices
    assert (entity.frame, entity.oldframe) == (999, 1)


def test_traced_alias_surfaces_keep_command_uvs_and_texture_layout() -> None:
    model = load_md2("*test", write_md2(cube_model()), [None], lambda *_: None)
    assert model is not None
    pose = alias_shadow(Entity(), model)
    triangles = alias_triangles(model)
    positions = np.frombuffer(pose.vertices, "<f4").reshape(-1, 3)
    points = positions[model.glcmds_xyz[triangles]]
    for stride in (6, 7):
        records = np.frombuffer(alias_surfaces(pose, (87, 16, 32), stride), "<f4")
        records = records.reshape(-1, stride, 4)
        uv = np.einsum("ijk,ilk->ijl", points, records[:, 1:3, :3])
        uv += records[:, None, 1:3, 3]
        np.testing.assert_allclose(uv, model.glcmds_st[triangles], atol=1e-6)
        np.testing.assert_array_equal(
            records[:, 3, :3].view("<u4"), np.tile([87, 16, 32], (len(records), 1))
        )
        np.testing.assert_allclose(np.linalg.norm(records[:, 0, :3], axis=1), 1)


def test_alias_shadow_selection_keeps_first_person_and_special_draws_on_gl3() -> None:
    from types import SimpleNamespace

    from quake2.client.renderer.shared import Model, ModelType
    from quake2.client.renderer.vulkan.traced import TracedWorld
    from quake2.client.scene import RefDef
    from quake2.shared.effects import (
        RF_BEAM,
        RF_DEPTHHACK,
        RF_FULLBRIGHT,
        RF_NOSHADOW,
        RF_SHELL_RED,
        RF_TRANSLUCENT,
        RF_VIEWERMODEL,
        RF_WEAPONMODEL,
    )

    header = load_md2("*test", write_md2(cube_model()), [None], lambda *_: None)
    model = Model(type=ModelType.ALIAS, extra_data=header)
    flags = (
        0,
        RF_BEAM,
        RF_DEPTHHACK,
        RF_NOSHADOW,
        RF_TRANSLUCENT,
        RF_VIEWERMODEL,
        RF_WEAPONMODEL,
        RF_SHELL_RED,
    )
    refdef = RefDef(
        entities=[Entity(model=model, flags=value) for value in flags], num_entities=len(flags)
    )
    settings = SimpleNamespace(
        alias_shadows=SimpleNamespace(value=1),
        cvars=SimpleNamespace(r_drawentities=SimpleNamespace(value=1)),
        notexture=None,
    )

    poses = TracedWorld._alias_shadows(settings, refdef, 0)
    assert len(poses) == 1 and poses[0].model is header
    settings.alias_shadows.value = 0
    assert not TracedWorld._alias_shadows(settings, refdef, 0)
    model.skins[0] = SimpleNamespace(name="models/test/skin.pcx", has_alpha=True)
    poses = TracedWorld._alias_shadows(settings, refdef, 1)
    assert len(poses) == 1 and poses[0].skin == "models/test/skin.pcx" and not poses[0].primary
    poses = TracedWorld._alias_shadows(settings, refdef, 2)
    assert len(poses) == 1 and poses[0].primary and poses[0].entity_id == id(refdef.entities[0])
    assert not TracedWorld._alias_shadows(settings, RefDef(), 2)

    # the bright models: GL3 draws them over the preview; vkpt traces them all
    refdef.entities[0].flags = RF_FULLBRIGHT
    assert not TracedWorld._alias_shadows(settings, refdef, 2)[0].primary
    assert TracedWorld._alias_shadows(settings, refdef, 2, all_primary=True)[0].primary


def test_traced_alias_depth_precedes_rasterized_opaque_entities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from quake2.client.renderer.vulkan import main

    raster, traced = Entity(), Entity()
    renderer = object.__new__(main.PreviewRenderer)
    renderer.traced_frame = True
    renderer.tracer = SimpleNamespace(primary_aliases={id(traced)})
    events = []
    monkeypatch.setattr(main.GL, "glColorMask", lambda *mask: events.append(mask))
    monkeypatch.setattr(renderer, "draw_alias_model", lambda entity: events.append(id(entity)))
    monkeypatch.setattr(renderer, "_draw_entity", lambda entity: events.append(id(entity)))

    renderer.draw_opaque_entities([raster, traced])

    assert events == [(False,) * 4, id(traced), (True,) * 4, id(raster)]
