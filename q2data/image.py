"""A decoded picture: palette indices with their palette, or RGBA."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

__all__ = ["Image"]


@dataclass(slots=True)
class Image:
    width: int
    height: int
    pixels: np.ndarray  # (h, w) indices or (h, w, 4) RGBA, uint8
    palette: np.ndarray | None = None  # (256, 3) uint8, for indexed pixels
    warnings: list[str] = field(default_factory=list)

    @property
    def indexed(self) -> bool:
        return self.pixels.ndim == 2

    def to_rgba(
        self, palette: np.ndarray | None = None, transparent_index: int | None = None
    ) -> np.ndarray:
        """True-colour pixels; indexed images go through ``palette``
        (or their own), with ``transparent_index`` made fully transparent."""
        if not self.indexed:
            return self.pixels
        pal = self.palette if palette is None else palette
        if pal is None:
            raise ValueError("indexed image without a palette")
        rgba = np.empty((256, 4), dtype=np.uint8)
        rgba[:, :3] = np.asarray(pal, np.uint8).reshape(256, 3)
        rgba[:, 3] = 255
        if transparent_index is not None:
            rgba[transparent_index, 3] = 0
        return np.asarray(rgba[self.pixels])
