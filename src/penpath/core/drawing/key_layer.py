"""Black key layer: edge strokes drawn on top of the colour layers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

import numpy as np
from shapely import LineString

from penpath.core.drawing.outline import outline_strokes
from penpath.core.styles import STYLE_PRESETS

if TYPE_CHECKING:
    from PIL import Image


def key_layer_strokes(
    image: Image.Image,
    method: Literal["canny", "fdog"] = "canny",
    *,
    smooth: bool = False,
    pixels_per_mm: float | None = None,
) -> list[LineString]:
    """Trace the image's contours for a final black key layer.

    The pass reuses the already-tuned edge settings of the ``outline`` saved
    look, so the key layer follows the same contour quality as
    ``penpath convert --style outline`` with no extra tuning. Strokes come back
    in image pixel coordinates with the origin at the top-left. The tracer uses
    no randomness, so the same image always gives the same strokes in the same
    order.

    Parameters
    ----------
    image : PIL.Image.Image
        Working image in any mode (converted to greyscale for edge detection).
    method : {"canny", "fdog"}
        Edge detector (see ``OutlineSettings.edge_method``). Default ``canny``.
    smooth : bool
        Use the smooth XDoG feature-line tracer for portraits instead of the
        polygon outline pass (used by palette mode when skin is present).
        Default False keeps the exact outline pass strokes.
    pixels_per_mm : float | None
        Working-image pixels per paper millimetre, needed for ``smooth``.

    Returns
    -------
    list[LineString]
        Contour strokes in image pixel coordinates. A blank or edgeless image
        returns an empty list.

    Raises
    ------
    ValueError
        If the ``outline`` saved look has no edge settings.
    """
    settings = STYLE_PRESETS["outline"].outline
    if settings is None:
        raise ValueError("The outline saved look has no edge settings")
    if method != settings.edge_method:
        settings = settings.model_copy(update={"edge_method": method})
    if smooth and pixels_per_mm is not None and pixels_per_mm > 0.0:
        return _xdog_key_strokes(image, pixels_per_mm)
    strokes = outline_strokes(image, settings)
    if not smooth:
        return strokes
    from penpath.core.drawing.feature_lines import smooth_path

    smoothed: list[LineString] = []
    for stroke in strokes:
        coords = [c[:2] for c in stroke.coords]
        rounded = smooth_path(np.asarray(coords, dtype=np.float64))
        line = LineString(rounded).simplify(0.25)
        if isinstance(line, LineString) and line.length > 0.0:
            smoothed.append(line)
    return smoothed


def _xdog_key_strokes(image: Image.Image, pixels_per_mm: float) -> list[LineString]:
    """Smooth, joined feature lines for portraits, following eyes and faces."""
    from scipy import ndimage  # type: ignore[import-untyped]

    from penpath.core.drawing.feature_lines import (
        join_lines,
        path_length,
        skeleton_paths,
        smooth_path,
        xdog_mask,
    )

    grey = np.asarray(image.convert("L"), dtype=np.float64) / 255.0
    if grey.max() <= grey.min():
        return []
    sigma = max(0.8, 0.3 * pixels_per_mm)
    ink = xdog_mask(grey, sigma, 0.008, 0.45)
    labels, count = ndimage.label(ink)
    if count:
        sizes = np.bincount(labels.ravel())
        keep = 1 + np.flatnonzero(sizes[1:] >= max(4.0, 0.5 * pixels_per_mm**2))
        ink = np.isin(labels, keep)
    if not ink.any():
        return []
    paths = [np.asarray(path, dtype=np.float64) for path in skeleton_paths(ink)]
    paths = join_lines(paths, 1.0 * pixels_per_mm)
    paths = [smooth_path(path) for path in paths]
    strokes: list[LineString] = []
    for path in paths:
        if path_length(path) < 1.2 * pixels_per_mm or len(path) < 2:
            continue
        line = LineString(path[:, ::-1])
        if line.length > 0.0:
            strokes.append(line)
    return strokes


__all__ = ["key_layer_strokes"]
