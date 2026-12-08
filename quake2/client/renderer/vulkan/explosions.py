"""The explosion and flash models Q2RTX traces as light-emitting geometry.

Q2RTX classes a model by its name (``models.c``'s ``get_model_class``) and takes
the explosion and flash models out of the usual entity-flag filtering
(``refresh/vkpt/main.c``): their ``RF_TRANSLUCENT`` and ``RF_NOSHADOW`` flags do
not keep them out of the traced geometry, and the any-hit shader emits their
colour instead of shading them. This port has no any-hit shaders, so it emits
from the same surfaces through the surface table's radiance, which is what the
world's light surfaces already use.

The difference to note: Q2RTX's explosion any-hit shader lets the ray pass
through the fireball and mixes ``get_explosion_color()`` into the emission by
the instance's alpha, so the fireball never occludes and always reads as fire.
Here the traced fireball is ordinary geometry: it occludes, and it emits the
colour of its own skin (the same fire palette) scaled by its alpha.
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
