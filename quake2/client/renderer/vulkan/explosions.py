"""The explosion and flash models Q2RTX traces as light-emitting geometry.

Q2RTX classes a model by its name (``models.c``'s ``get_model_class``) and takes
the explosion and flash models out of the usual entity-flag filtering
(``refresh/vkpt/main.c``) into its effects TLAS: their ``RF_TRANSLUCENT`` and
``RF_NOSHADOW`` flags do not keep them out of the traced geometry, and its
any-hit shader (``path_tracer_explosion.rahit``) adds their colour to the
effects rays' payload, which passes through them. Here they are instances
under the effects rays' mask, and world.comp's ``explosion_color`` is that
any-hit: the skin mixed into ``get_explosion_color()``'s fire by the alpha
for the explosion models, the skin alone for the flash, faded by the alpha.
They cast no shadow and hide nothing.
"""

from quake2.shared.effects import RF_TRANSLUCENT

# Q2RTX's MCLASS_EXPLOSION models. Their instances get the explosion material
# kind and MATERIAL_FLAG_LIGHT, so they emit at pt_explosion_brightness.
EXPLOSION_MODELS = frozenset({
    "models/objects/explode/tris.md2",
    "models/objects/r_explode/tris.md2",
})

# Q2RTX's MCLASS_FLASH model: traced as explosion geometry, but with its own
# material, so it emits its skin's colour without the brightness factor.
FLASH_MODELS = frozenset({"models/objects/flash/tris.md2"})


def is_explosion_model(name: str) -> bool:
    """Whether Q2RTX traces this model as explosion geometry."""
    return name in EXPLOSION_MODELS or name in FLASH_MODELS


def entity_alpha(flags: int, alpha: float) -> float:
    """The alpha Q2RTX gives an instance (main.c): the entity's with
    RF_TRANSLUCENT, and 1 otherwise."""
    return alpha if flags & RF_TRANSLUCENT else 1.0


def explosion_radiance(name: str, alpha: float, brightness: float) -> float:
    """The radiance an explosion model's traced surface emits: its alpha times
    Q2RTX's brightness for the explosion models, and its alpha alone for the
    flash. Zero for a model that is neither."""
    if name in EXPLOSION_MODELS:
        return brightness * alpha
    if name in FLASH_MODELS:
        return alpha
    return 0.0
