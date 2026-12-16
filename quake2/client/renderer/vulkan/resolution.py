"""vkpt's render scale, as Q2RTX's: `viewsize` sets it, and its dynamic
resolution (`drs_*`) moves it to hold a frame rate (Q2RTX's main.c:
get_render_extent and drs_process)."""

from dataclasses import dataclass, field

# drs_process sorts this many frames' times and averages all but the
# fastest and the slowest
SCALING_FRAMES = 5
# a frame time outside (0, 1000] ms says nothing (a cinematic's, say)
MAX_FRAME_MS = 1000.0

# the cvars' ranges, as Q2RTX's change callbacks clamp them
VIEWSIZE_RANGE = (25, 200)
TARGET_RANGE = (30, 240)
MIN_SCALE_RANGE = (25, 100)
MAX_SCALE_RANGE = (50, 200)


@dataclass(frozen=True, slots=True)
class ResolutionSettings:
    """The cvars: viewsize (the fixed scale, in percent of the window),
    drs_enable, drs_target (frames per second), drs_minscale and
    drs_maxscale, drs_adjust_up and drs_adjust_down (the shares of the
    target's frame time below and above which the scale moves), drs_gain,
    and drs_last_scale (the last run's scale, to start near it)."""

    viewsize: int = 100
    enable: bool = False
    target: float = 60.0
    min_scale: int = 50
    max_scale: int = 100
    adjust_up: float = 0.92
    adjust_down: float = 0.98
    gain: float = 20.0
    last_scale: int = 0


@dataclass(slots=True)
class DynamicResolution:
    """drs_process's state: the scale it keeps (0 before it has one), the
    scale this frame renders at (0: viewsize's), whether the last frame
    drew the world (only those frames' times count) and the times
    gathered."""

    current: int = 0
    effective: int = 0
    last_frame_world: bool = False
    times: list[float] = field(default_factory=list)

    def process(self, settings: ResolutionSettings, accumulating: bool,
                frame_ms: float | None) -> None:
        """drs_process, at the start of a frame: frame_ms is the last
        frame's GPU time (None if it isn't known). The photo mode
        (accumulating) renders at no less than the window's size, or at
        DRS's largest scale."""
        if not settings.enable:
            self.times.clear()
            self.effective = max(100, settings.viewsize) if accumulating else 0
            return
        if accumulating:
            self.times.clear()
            self.effective = max(settings.min_scale, settings.max_scale)
            return
        last_scale = self.current or settings.last_scale or settings.viewsize
        if not self.last_frame_world:
            # the frame times don't show the world's cost: keep the scale
            self.effective = max(settings.min_scale, min(settings.max_scale, last_scale))
            return
        self.effective = last_scale
        if frame_ms is None or not 0.0 < frame_ms <= MAX_FRAME_MS:
            return
        self.times.append(frame_ms)
        if len(self.times) < SCALING_FRAMES:
            return
        times = sorted(self.times)
        self.times.clear()
        representative = sum(times[1:-1]) / (SCALING_FRAMES - 2)
        target = 1000.0 / settings.target
        step = settings.gain * (1.0 - representative / target) - 1.0
        scale = self.effective
        if representative < target * settings.adjust_up:
            scale += int(min(10.0, max(1.0, step + 0.5)))
        elif representative > target * settings.adjust_down:
            # Q2RTX's Q_clipf(f, -1, -10) has its bounds swapped; its SSE
            # build (shared.h: min(max(f, -1), -10)) always gives -10, so
            # the scale falls ten percent at a time
            scale -= 10
        self.current = max(settings.min_scale, min(settings.max_scale, scale))
        self.effective = self.current

    def scale(self, settings: ResolutionSettings) -> int:
        """get_render_extent's scale, in percent of the window."""
        if self.effective:
            return self.effective
        if settings.enable:
            # below the largest image DRS sizes for
            return min(settings.max_scale, settings.viewsize)
        return settings.viewsize


def render_size(width: int, height: int, scale: int) -> tuple[int, int]:
    """get_render_extent: the window's size at scale percent, truncated,
    its width rounded up to even (the checkerboard's two halves)."""
    render_width = int(width * (scale / 100.0))
    render_height = int(height * (scale / 100.0))
    return max(2, (render_width + 1) & ~1), max(1, render_height)
