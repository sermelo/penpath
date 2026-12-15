"""Black key layer: edge strokes drawn on top of the colour layers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

import numpy as np
from numpy.typing import NDArray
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
    skin: NDArray[np.bool_] | None = None,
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
    skin : numpy.ndarray | None
        Optional skin mask. With ``smooth``, face detail comes from the clean
        skin feature-line pass and the polygon outline pass is kept only
        outside the mask.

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
        if skin is not None and skin.any():
            return _portrait_key_strokes(image, pixels_per_mm, skin)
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


def _portrait_key_strokes(
    image: Image.Image, pixels_per_mm: float, skin: NDArray[np.bool_]
) -> list[LineString]:
    """Key edges outside the face plus clean skin feature lines inside it.

    The polygon outline tracer distorts faces; inside the skin mask we use the
    same XDoG hysteresis + joining + smoothing as the ``--skin`` feature-line
    pass. Outside, ordinary outline strokes are kept, split so they do not run
    through the face.
    """
    settings = STYLE_PRESETS["outline"].outline
    if settings is None:
        raise ValueError("The outline saved look has no edge settings")
    outside: list[LineString] = []
    for stroke in outline_strokes(image, settings):
        coords = [tuple(point[:2]) for point in stroke.coords]
        run: list[tuple[float, float]] = []
        for x, y in coords:
            col = min(max(round(x), 0), skin.shape[1] - 1)
            row = min(max(round(y), 0), skin.shape[0] - 1)
            if skin[row, col]:
                if len(run) >= 2:
                    outside.append(LineString(run))
                run = []
            else:
                run.append((x, y))
        if len(run) >= 2:
            outside.append(LineString(run))
    return [*_skin_key_strokes(image, pixels_per_mm, skin), *outside]


def _skin_key_strokes(
    image: Image.Image, pixels_per_mm: float, skin: NDArray[np.bool_]
) -> list[LineString]:
    """Clean eyes/mouths/folds inside the skin mask, as in the --skin pass."""
    from scipy import ndimage  # type: ignore[import-untyped]

    from penpath.core.drawing.feature_lines import (
        drop_busy,
        join_lines,
        path_length,
        skeleton_paths,
        smooth_path,
        xdog_mask,
    )
    from penpath.core.image.smooth import guided_smooth

    grey = np.asarray(image.convert("L"), dtype=np.float64) / 255.0
    darkness = 1.0 - grey
    guided = guided_smooth(darkness, radius=max(1, round(0.6 * pixels_per_mm)), eps=0.004)
    sigma = max(0.8, 0.22 * pixels_per_mm)
    ink = xdog_mask(1.0 - guided, sigma, 0.008, 0.45)
    ink &= ndimage.binary_dilation(skin, iterations=max(1, round(0.5 * pixels_per_mm)))
    labels, count = ndimage.label(ink)
    if count:
        sizes = np.bincount(labels.ravel())
        keep = 1 + np.flatnonzero(sizes[1:] >= max(4.0, 0.6 * pixels_per_mm**2))
        ink = np.isin(labels, keep)
    if not ink.any():
        return []
    paths = [np.asarray(path, dtype=np.float64) for path in skeleton_paths(ink)]
    paths = join_lines(paths, 1.0 * pixels_per_mm)
    paths = [smooth_path(path, passes=2) for path in paths]
    paths = [path for path in paths if path_length(path) >= 2.0 * pixels_per_mm]
    paths = drop_busy(paths, ink, 4.0 * pixels_per_mm, 0.2, 4.0 * pixels_per_mm)
    strokes: list[LineString] = []
    for path in paths:
        if len(path) < 2:
            continue
        line = LineString(path[:, ::-1])
        if line.length > 0.0:
            strokes.append(line)
    return strokes


def _xdog_key_strokes(image: Image.Image, pixels_per_mm: float) -> list[LineString]:
    """Smooth, joined feature lines for portraits, following eyes and faces.

    Traces on a finer grid (at least 8 px/mm, like ``pen_and_ink``) with the
    guided-smoothed image, XDoG hysteresis, end joining, corner smoothing and
    the same minimum length as the skin feature-line pass, then maps the
    strokes back to the working-image pixels. This avoids staircase steps and
    short jagged cracks from tracing on a coarse working image.
    """
    from PIL import Image as PILImage
    from scipy import ndimage

    from penpath.core.drawing.feature_lines import (
        join_lines,
        path_length,
        skeleton_paths,
        smooth_path,
        xdog_mask,
    )
    from penpath.core.image.smooth import guided_smooth

    if image.width < 2 or image.height < 2:
        return []
    upscale = max(1.0, 8.0 / pixels_per_mm)
    width = max(2, round(image.width * upscale))
    height = max(2, round(image.height * upscale))
    grid = pixels_per_mm * upscale
    grey_image = (
        image.convert("L")
        if upscale <= 1.0 + 1e-9
        else image.convert("L").resize((width, height), PILImage.Resampling.BICUBIC)
    )
    grey = np.asarray(grey_image, dtype=np.float64) / 255.0
    if grey.max() <= grey.min():
        return []
    darkness = 1.0 - grey
    guided = guided_smooth(darkness, radius=max(1, round(0.6 * grid)), eps=0.004)
    ink = xdog_mask(1.0 - guided, 0.22 * grid, 0.006, 0.45)
    labels, count = ndimage.label(ink)
    if count:
        sizes = np.bincount(labels.ravel())
        keep = 1 + np.flatnonzero(sizes[1:] >= max(4.0, 0.6 * grid**2))
        ink = np.isin(labels, keep)
    if not ink.any():
        return []
    paths = [np.asarray(path, dtype=np.float64) for path in skeleton_paths(ink)]
    paths = join_lines(paths, 1.0 * grid)
    paths = [smooth_path(path, passes=3) for path in paths]
    strokes: list[LineString] = []
    for path in paths:
        if path_length(path) < 1.2 * grid or len(path) < 2:
            continue
        scaled = path / upscale
        line = LineString(scaled[:, ::-1])
        if line.length > 0.0:
            strokes.append(line)
    return strokes
