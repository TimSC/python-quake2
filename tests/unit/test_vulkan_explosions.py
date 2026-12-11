"""The traced explosion fireballs: which models they are, the radiance they
emit, and that their fading alpha rebuilds their surface records."""

from contextlib import ExitStack
from types import SimpleNamespace

import numpy as np
import pytest

from q2data.md2 import write_md2
from quake2.client.renderer.files.models import load_md2
from quake2.client.renderer.shared import Model, ModelType
from quake2.client.renderer.vulkan.alias import (
    AliasGeometry,
    AliasTexture,
    alias_mesh,
    alias_shadow,
    alias_surfaces,
)
from quake2.client.renderer.vulkan.explosions import (
    EXPLOSION_MODELS,
    FLASH_MODELS,
    entity_alpha,
    explosion_radiance,
    is_explosion_model,
)
from quake2.client.renderer.vulkan.materials import Material
from quake2.client.renderer.vulkan.traced import TracedWorld
from quake2.client.scene import Entity, RefDef
from quake2.shared.effects import (
    RF_FULLBRIGHT,
    RF_NOSHADOW,
    RF_TRANSLUCENT,
    RF_VIEWERMODEL,
)
from tests.q2data.builders import cube_model

EXPLODE = "models/objects/explode/tris.md2"
FLASH = "models/objects/flash/tris.md2"


def _settings(brightness: float = 4.0) -> SimpleNamespace:
    return SimpleNamespace(
        alias_shadows=SimpleNamespace(value=1),
        cvars=SimpleNamespace(r_drawentities=SimpleNamespace(value=1)),
        explosion_brightness=SimpleNamespace(value=brightness),
        notexture=None,
    )


def test_explosion_models_are_the_ones_q2rtx_classes_by_name() -> None:
    assert is_explosion_model(EXPLODE) and is_explosion_model("models/objects/r_explode/tris.md2")
    assert is_explosion_model(FLASH)
    assert not is_explosion_model("models/objects/smoke/tris.md2")
    assert not is_explosion_model("models/players/keel/tris.md2")
    assert not is_explosion_model("")
    assert FLASH_MODELS.isdisjoint(EXPLOSION_MODELS)


def test_explosion_radiance_follows_q2rtx_brightness_and_alpha() -> None:
    # The explosion models emit at pt_explosion_brightness times the alpha,
    # the flash model at its alpha alone, and nothing else emits.
    assert explosion_radiance(EXPLODE, 0.5, 4.0) == 2.0
    assert explosion_radiance("models/objects/r_explode/tris.md2", 1.0, 4.0) == 4.0
    assert explosion_radiance(FLASH, 0.25, 4.0) == 0.25
    assert explosion_radiance("models/objects/smoke/tris.md2", 1.0, 4.0) == 0.0
    assert all(name in EXPLOSION_MODELS | FLASH_MODELS for name in (EXPLODE, FLASH))


def test_entity_alpha_is_the_entities_only_with_rf_translucent() -> None:
    assert entity_alpha(RF_TRANSLUCENT, 0.5) == 0.5
    assert entity_alpha(RF_FULLBRIGHT, 0.5) == 1.0
    assert entity_alpha(0, 0.0) == 1.0


def _explosion_refdef(name: str, flags: int, alpha: float = 1.0) -> RefDef:
    header = load_md2("*test", write_md2(cube_model()), [None], lambda *_: None)
    model = Model(
        name=name, type=ModelType.ALIAS, extra_data=header,
        skins=[SimpleNamespace(name="models/test/skin.pcx", has_alpha=False)],
    )
    return RefDef(entities=[Entity(model=model, flags=flags, alpha=alpha)], num_entities=1)


def test_explosion_fireballs_are_traced_despite_their_flags() -> None:
    # Q2RTX traces the explosion models whatever their flags say, so the
    # tracer draws them and their radiance fades with their alpha.
    refdef = _explosion_refdef(EXPLODE, RF_TRANSLUCENT | RF_NOSHADOW | RF_FULLBRIGHT, 0.5)
    poses = TracedWorld._alias_shadows(_settings(), refdef, 2, all_primary=True)
    assert len(poses) == 1
    assert poses[0].mesh is alias_mesh(refdef.entities[0].model.extra_data)
    assert poses[0].primary
    assert poses[0].radiance == 2.0

    # The flash model is traced too, emitting only its own alpha.
    refdef = _explosion_refdef(FLASH, RF_TRANSLUCENT, 0.25)
    assert TracedWorld._alias_shadows(_settings(), refdef, 2, all_primary=True)[0].radiance == 0.25


def test_first_person_explosion_models_stay_on_gl3() -> None:
    # Q2RTX checks RF_VIEWERMODEL and RF_WEAPONMODEL before the explosion
    # class, so those are still the raster drawing's.
    refdef = _explosion_refdef(EXPLODE, RF_TRANSLUCENT | RF_VIEWERMODEL)
    assert not TracedWorld._alias_shadows(_settings(), refdef, 2, all_primary=True)
    # An ordinary translucent model is traced with its alpha (Q2RTX's
    # MATERIAL_KIND_TRANSP_MODEL); the preview leaves it to the raster.
    refdef = _explosion_refdef("models/objects/smoke/tris.md2", RF_TRANSLUCENT, 0.4)
    poses = TracedWorld._alias_shadows(_settings(), refdef, 2, all_primary=True)
    assert [(pose.alpha, pose.radiance) for pose in poses] == [(0.4, None)]
    assert not TracedWorld._alias_shadows(_settings(), refdef, 2)


def test_alias_surfaces_carry_the_pose_radiance() -> None:
    header = load_md2("*test", write_md2(cube_model()), [None], lambda *_: None)
    assert header is not None
    texture = AliasTexture((1, 2, 3), (0, 0, 0), (0, 0, 0), Material())
    for radiance in (0.0, 2.5):
        pose = alias_shadow(Entity(), header)
        pose.radiance = radiance
        records = np.frombuffer(alias_surfaces(pose, texture, 8), "<f4").reshape(-1, 8, 4)
        np.testing.assert_allclose(records[:, 0, 3], radiance)
        np.testing.assert_allclose(np.linalg.norm(records[:, 0, :3], axis=1), 1)


def test_a_models_surfaces_are_written_again_when_its_radiance_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from quake2.client.renderer.vulkan import world

    header = load_md2("*test", write_md2(cube_model()), [None], lambda *_: None)
    assert header is not None
    texture = AliasTexture((1, 2, 3), (0, 0, 0), (0, 0, 0), Material())
    monkeypatch.setattr(world, "load_alias_geometry", lambda _device, pose: SimpleNamespace(
        mesh=pose.mesh, build=object(), vertex_address=64,
        instance=lambda _device, _pose, _surface=0: bytes(4)))
    monkeypatch.setattr(world, "point_clusters", lambda _bsp, points: np.zeros(len(points)))
    tracer = world.WorldTracer.__new__(world.WorldTracer)
    tracer.primary_aliases = set()
    tracer.alias_geometry = {}
    tracer.retired_aliases = []
    tracer.alias_surface_layout = ()
    tracer.static_surface_count = 10
    tracer.surface_stride = 8
    tracer.effect_record_offset = 1 << 30
    tracer.bsp = None  # type: ignore[assignment]
    tracer.device = None  # type: ignore[assignment]
    monkeypatch.setattr(tracer, "_alias_texture", lambda _skin: texture)
    pose = alias_shadow(Entity(), header)
    pose.skin = "skin"

    def work() -> dict[str, object]:
        return tracer._alias_data([pose])[4][0]

    first = work()
    row = world.FRAME_BYTES // 16 + 10 * 8
    assert first["vertex_address"] == 64 and first["surface_row"] == row
    # The same pose and radiance leave the records where they are.
    assert work() == {}
    # An explosion's fading radiance writes them again, like a change of skin.
    pose.radiance = 3.0
    assert work() == {"surface_row": row, "texture": texture, "stride": 8}
