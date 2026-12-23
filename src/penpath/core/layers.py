"""Region layers: which part of the photo each :class:`~penpath.core.models.StyleLayer` draws."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from penpath.core.image.cutout import load_mask

if TYPE_CHECKING:
    from collections.abc import Sequence

    from numpy.typing import NDArray

    from penpath.core.models import StyleLayer


def layer_areas(
    layers: Sequence[StyleLayer], size: tuple[int, int]
) -> tuple[list[NDArray[np.bool_]], NDArray[np.bool_]]:
    """Return the area each layer draws, and the area no layer covers.

    A layer's area is everything its masks cover together, less what the
    layers before it already took, so the areas never overlap.

    Parameters
    ----------
    layers : Sequence[StyleLayer]
        The layers, first one on top. ``people`` / ``any`` masks must already
        be resolved to files (``penpath convert`` does it).
    size : tuple[int, int]
        ``(width, height)`` of the working image; the masks are resized to it.

    Raises
    ------
    ValueError
        If a mask file cannot be read.
    """
    width, height = size
    rest = np.ones((height, width), dtype=bool)
    areas: list[NDArray[np.bool_]] = []
    for layer in layers:
        covered = np.zeros_like(rest)
        for mask in layer.masks:
            covered |= load_mask(mask, size) >= 0.5
        areas.append(covered & rest)
        rest &= ~covered
    return areas, rest


__all__ = ["layer_areas"]
