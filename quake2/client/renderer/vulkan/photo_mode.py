"""Q2RTX's photo mode (main.c's evaluate_reference_mode): while the game is
paused by the pause command, the path tracer stops denoising and averages
its frames instead, with more bounces and reflections, into a reference
image. pt_accumulation_rendering turns it on (1 shows the progress, 2 hides
it), and pt_accumulation_rendering_framenum sets how many frames it
averages."""

import math
from collections.abc import Hashable
from dataclasses import dataclass

# Q2RTX lets the view settle for a few frames before it averages them, and
# averages at least this many
WARMUP_FRAMES = 5
MIN_FRAMES = 128
# Q2RTX's progress line fades over this many frames once the image is done
FADE_FRAMES = 50
# Q2RTX's reference mode traces at least this many reflections and
# refractions (pt_reflect_refract), and never more than MAX_REFLECT_REFRACT
MIN_REFLECT_REFRACT = 4
MAX_REFLECT_REFRACT = 10


@dataclass(frozen=True, slots=True)
class ReferenceMode:
    """How Q2RTX traces a frame of its photo mode."""

    # temporal_blend_factor: the weight of this frame in the average
    blend: float
    reflect_refract: int
    # pt_texture_lod_bias: the textures sharpen by the frames averaged
    texture_lod_bias: float
    num_bounce_rays: float = 2.0
    # the stabilization Q2RTX turns off (pt_specular_anti_flicker,
    # pt_sun_bounce_range, pt_ndf_trim)
    specular_anti_flicker: float = 0.0
    sun_bounce_range: float = 10000.0
    ndf_trim: float = 1.0


def depth_of_field_enabled(dof: float, accumulating: bool, denoised: bool,
                           projection: float) -> bool:
    """Q2RTX's pt_dof: 0 never, 1 in the photo mode, 2 without the
    denoiser, otherwise always; never with another projection than the
    rectilinear (pt_projection), where it makes no physical sense."""
    if projection != 0:
        return False
    mode = int(dof)
    if mode == 0:
        return False
    if mode == 1:
        return accumulating
    if mode == 2:
        return not denoised
    return True


def frames_to_accumulate(framenum: float) -> int:
    """pt_accumulation_rendering_framenum, at least MIN_FRAMES."""
    return max(MIN_FRAMES, int(framenum))


class PhotoMode:
    """The frames averaged so far. A change in the view (its key) starts
    again, as Q2RTX's vkpt_reset_accumulation does when the swapchain, the
    sun or the depth of field changes."""

    def __init__(self) -> None:
        self.accumulated = 0
        self.key: Hashable = None

    def evaluate(self, active: bool, framenum: float, reflect_refract: float,
                 key: Hashable = None) -> ReferenceMode | None:
        """This frame's reference mode, or None outside the photo mode."""
        if not active:
            self.accumulated = 0
            return None
        if key != self.key:
            self.accumulated = 0
            self.key = key
        self.accumulated += 1
        frames = frames_to_accumulate(framenum)
        averaged = min(max(1, self.accumulated - WARMUP_FRAMES), frames)
        reflections = max(MIN_REFLECT_REFRACT, int(reflect_refract))
        return ReferenceMode(
            blend=1.0 / averaged,
            reflect_refract=min(MAX_REFLECT_REFRACT, reflections),
            texture_lod_bias=-math.log2(math.sqrt(frames)),
        )

    def progress(self, framenum: float) -> tuple[str, float]:
        """Q2RTX's progress line and its opacity: the square root of the
        share of the frames averaged, then a fade once they are."""
        frames = frames_to_accumulate(framenum)
        gathered = self.accumulated - WARMUP_FRAMES
        share = max(0.0, gathered / frames) ** 0.5
        text = f"Photo mode: accumulating samples... {int(min(1.0, share) * 100)}%"
        alpha = max(0.0, min(1.0, (FADE_FRAMES - (gathered - frames)) * 0.02))
        return text, alpha
