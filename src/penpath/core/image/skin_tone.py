"""Keep skin light and readable in every tone style (beyond ``pen_and_ink``).

The generic treatment ranks the darkness inside each connected skin patch
against itself and leaves only the patch's darkest ``skin_share`` visible to
the drawing style; the rest is lifted close to paper. Patches smaller than
``skin_island`` are left alone, and a picture without skin is byte-identical.
Optionally, fine feature lines (eyes, mouth, folds) are drawn on top.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from scipy import ndimage  # type: ignore[import-untyped]
from shapely import LineString

from penpath.core.drawing.feature_lines import (
    drop_busy,
    join_lines,
    path_length,
    skeleton_paths,
    smooth_path,
    xdog_mask,
)

_LIGHT_DARKNESS = 0.015
"""Darkness skin pixels outside the shadow share are lifted to."""
_SHADOW_START = 0.2
_SHADOW_SPAN = 0.38
"""Darkness range used inside the darkest ``skin_share`` of each patch."""


def lift_skin_darkness(
    darkness: NDArray[np.float64],
    skin: NDArray[np.bool_],
    skin_share: float = 0.15,
    skin_island_px: float = 0.0,
) -> NDArray[np.float64]:
    """Lift skin outside each patch's darkest ``skin_share`` close to paper.

    Parameters
    ----------
    darkness : numpy.ndarray
        Darkness map ``1 - L/255``, 0 paper - 1 black.
    skin : numpy.ndarray
        Boolean skin mask of the same shape.
    skin_share : float
        Share of each patch's darkest pixels that keeps visible ink, 0 - 1.
    skin_island_px : float
        Patches smaller than this many pixels are left unchanged.

    Returns
    -------
    numpy.ndarray
        A copy of ``darkness`` with the skin lift applied.
    """
    if skin_share <= 0.0 or not skin.any():
        return darkness.copy()
    result = darkness.copy()
    labels, count = ndimage.label(skin)
    if count == 0:
        return result
    share = float(np.clip(skin_share, 0.0, 1.0))
    for index in range(1, count + 1):
        patch = labels == index
        size = int(patch.sum())
        if size == 0 or size < skin_island_px:
            continue
        values = darkness[patch]
        order = np.argsort(values, kind="stable")
        ranks = np.empty(size, dtype=np.float64)
        ranks[order] = (np.arange(size, dtype=np.float64) + 0.5) / size
        cut = 1.0 - share
        shadow = ranks >= cut
        lifted = np.full(size, _LIGHT_DARKNESS)
        if share > 0.0 and shadow.any():
            strength = (ranks[shadow] - cut) / max(share, 1e-6)
            lifted[shadow] = _SHADOW_START + _SHADOW_SPAN * np.clip(strength, 0.0, 1.0)
        result[patch] = lifted
    return result


def lift_skin_image(
    image: Image.Image,
    skin: NDArray[np.bool_],
    skin_share: float = 0.15,
    skin_island_px: float = 0.0,
    edge_ramp_px: float = 0.0,
) -> Image.Image:
    """Apply :func:`lift_skin_darkness` to a PIL image, returning an ``L`` image.

    With ``edge_ramp_px`` > 0 the lifting fades over that Gaussian sigma around
    the mask edge, so the hatch thins out gradually instead of stopping at a
    hard cut-out line.
    """
    grey = np.asarray(image.convert("L"), dtype=np.float64) / 255.0
    darkness = 1.0 - grey
    lifted = lift_skin_darkness(darkness, skin, skin_share, skin_island_px)
    if edge_ramp_px > 0.0 and skin.any():
        # Ramp inside the mask only: 0 at the mask boundary to 1 after
        # edge_ramp_px. Pixels outside the mask are left untouched.
        distance = ndimage.distance_transform_edt(skin)
        weight = np.clip(distance / max(edge_ramp_px, 1e-6), 0.0, 1.0)
        lifted = darkness * (1.0 - weight) + lifted * weight
    return Image.fromarray(np.clip(np.rint((1.0 - lifted) * 255.0), 0, 255).astype(np.uint8))


def skin_feature_lines(
    image: Image.Image,
    skin: NDArray[np.bool_],
    pixels_per_mm: float,
    *,
    line_scale_mm: float = 0.22,
    line_threshold: float = 0.008,
    line_weak: float = 0.45,
    line_join_mm: float = 1.0,
    line_min_mm: float = 1.5,
    busy: float = 0.0,
) -> list[LineString]:
    """Eyes, mouths and folds as smooth feature strokes inside the skin mask.

    Uses the same XDoG + hysteresis + join + smooth chain as
    ``pen_and_ink``, restricted to the skin (dilated slightly so edges of the
    eyes and lips are included). Strokes are in working-image pixels.
    """
    if not skin.any() or pixels_per_mm <= 0.0:
        return []
    from penpath.core.image.smooth import guided_smooth

    grey = np.asarray(image.convert("L"), dtype=np.float64) / 255.0
    darkness = 1.0 - grey
    guided = guided_smooth(darkness, radius=max(1, round(0.6 * pixels_per_mm)), eps=0.004)
    light = 1.0 - guided
    sigma = max(0.8, line_scale_mm * pixels_per_mm)
    ink = xdog_mask(light, sigma, line_threshold, line_weak)
    ink &= ndimage.binary_dilation(skin, iterations=max(1, round(0.5 * pixels_per_mm)))
    if not ink.any():
        return []
    ink = _drop_small(ink, 0.6 * pixels_per_mm**2)
    arrays = [np.asarray(path, dtype=np.float64) for path in skeleton_paths(ink)]
    if line_join_mm > 0.0:
        arrays = join_lines(arrays, line_join_mm * pixels_per_mm)
    arrays = [smooth_path(path) for path in arrays]
    arrays = [path for path in arrays if path_length(path) >= line_min_mm * pixels_per_mm]
    if busy > 0.0:
        arrays = drop_busy(arrays, ink, 4.0 * pixels_per_mm, busy, 4.0 * pixels_per_mm)
    lines: list[LineString] = []
    for path in arrays:
        if len(path) < 2:
            continue
        line = LineString(path[:, ::-1])
        if line.length > 0.0:
            lines.append(line)
    return lines


def _drop_small(mask: NDArray[np.bool_], min_pixels: float) -> NDArray[np.bool_]:
    labels, count = ndimage.label(mask)
    if count == 0:
        return mask
    sizes = np.bincount(labels.ravel())[1:]
    return np.asarray(np.isin(labels, 1 + np.flatnonzero(sizes >= min_pixels)))


__all__ = ["lift_skin_darkness", "lift_skin_image", "skin_feature_lines"]
