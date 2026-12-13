"""Contour: a picture drawn only with clean outlines (feature lines and shape edges).

Rebuilt in 0.3.0 on the line code of ``pen_and_ink`` (#230); the old version
traced grey-level iso-lines pixel by pixel and gave jagged, noisy outlines with
small blobs. Three kinds of strokes, all on an internal grid of at least
``grid`` pixels per millimetre:

1. **Feature lines.** Thin dark structures (eyes, mouths, whiskers, folds) found
   with XDoG and hysteresis, thinned to skeletons, traced, joined where ends
   point at each other and smoothed (:mod:`penpath.core.drawing.feature_lines`).
2. **Shape outlines.** Iso-lines of the tone after a guided filter and a blur
   of ``shape_blur`` mm, at each darkness in ``shape_levels``: the edges of big
   dark areas (a dark ear, a shadow), smoothed. Small closed shapes go.
3. **Silhouette.** With a white or cut-out background, the subject's outline.
4. **Depth contours** (optional, ``depth``). Lines of equal depth over the
   near subject, like the contour lines of a map, so the drawing shows the
   subject's form (a muzzle, a rounded body) as well as its edges. Where the
   depth is steep (the step at the silhouette) the lines would pile up into a
   dark band, so parts closer than ``depth_gap`` to the next line are left out.

No randomness: ``seed`` is accepted like other PFMs and has no effect.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, Field, field_validator
from scipy import ndimage  # type: ignore[import-untyped]
from shapely import LineString
from skimage import measure

from penpath.core.drawing.common import check_scale, darkness_map
from penpath.core.drawing.feature_lines import (
    drop_busy,
    join_lines,
    path_length,
    response_mask,
    skeleton_paths,
    smooth_path,
    xdog_mask,
)
from penpath.core.drawing.pfm_pen_and_ink import silhouette_paths, subject_of
from penpath.core.image.skin import drop_small
from penpath.core.image.smooth import guided_smooth

if TYPE_CHECKING:
    from PIL import Image

REMOVED_SETTINGS: dict[str, str] = {
    "threshold": "shape_levels (darkness 0 - 1, e.g. -s shape_levels=0.55)",
    "levels": "shape_levels (a list of darkness levels, e.g. -s shape_levels=0.45,0.7)",
    "turn_policy": "nothing (outlines are smoothed curves now)",
    "turd_size": "shape_min (smallest closed shape in mm²) and line_min (mm)",
    "alpha_max": "nothing (outlines are smoothed curves now)",
    "opticurve": "nothing (outlines are always smoothed)",
    "smoothing": "shape_blur (mm)",
    "simplify_tolerance": "nothing (lines are simplified to the grid)",
}
"""Settings of the pre-0.3.0 contour and what replaces them (for error messages)."""


class ContourSettings(BaseModel):
    """Settings for the Contour PFM (clean outlines only).

    Parameters
    ----------
    lines : bool
        Draw feature lines (eyes, mouths, whiskers, folds). Default True.
    line_scale : float
        Width of the structures the feature lines follow, in millimetres (> 0).
        Larger finds only bolder lines. Default 0.3.
    line_threshold : float
        Contrast a feature line needs (> 0); smaller finds fainter lines.
        Default 0.005.
    line_weak : float
        Hysteresis (0 - 1): faint line parts down to this fraction of
        ``line_threshold`` are kept when they touch strong ones. 0 is off.
        Default 0.45.
    edge_model : str
        Learned edge model replacing the XDoG response in the feature lines:
        ``"teed"`` or ``"dexined"`` (optional ``ml`` extra, downloaded once),
        or empty for XDoG. Default empty (#244 experiment).
    edge_threshold : float
        Edge probability a learned-model feature line needs (0 - 1); only
        used with ``edge_model``. Default 0.5.
    combine_edges : bool
        Union the learned response with XDoG instead of replacing it (only
        used with ``edge_model``). Default False (replace).
    line_join : float
        Join line ends closer than this, in millimetres (>= 0, 0 = off), when
        they point at each other. Default 1.
    line_min : float
        Shortest feature line kept, in millimetres (>= 0). Default 2.
    busy : float
        Drop feature lines under 4 mm where line ink covers more than this
        share of a 4 mm window (0 - 1; fur, feathers, foliage); 0 keeps all.
        Default 0.
    shape_levels : tuple[float, ...]
        Darkness levels (0 - 1, up to 8) whose outlines are drawn: the edges
        of big dark areas. Empty draws none. Default ``(0.55,)``.
    shape_blur : float
        Smoothing of the tone before its outlines are traced, in millimetres
        (>= 0). Larger gives rounder, fewer shapes. Default 0.6.
    shape_min : float
        Smallest closed shape kept, in square millimetres (>= 0). Default 25.
    silhouette : bool
        Outline the subject when the background is white or cut out.
        Default True.
    grid : float
        Least pixels per millimetre of the internal grid (2 - 16). Default 8.
    depth : str
        Depth map (near = white) for depth contours, or ``auto`` for
        ``penpath convert`` to make one (``ml`` extra). Empty draws none.
        Default empty.
    depth_levels : int
        Number of depth contours over the near subject's depth range
        (1 - 64). Default 16.
    depth_gap : float
        Parts of a depth contour closer than this to the next one are left
        out, in millimetres (>= 0; 0 keeps all): steep steps would otherwise
        pile lines into a dark band. Default 1.
    seed : int | None
        Accepted for symmetry with other PFMs; contour has no randomness.
    """

    lines: bool = True
    line_scale: float = Field(default=0.3, gt=0.0, le=5.0)
    line_threshold: float = Field(default=0.005, gt=0.0, le=1.0)
    line_weak: float = Field(default=0.45, ge=0.0, lt=1.0)
    edge_model: str = ""
    edge_threshold: float = Field(default=0.5, gt=0.0, le=1.0)
    combine_edges: bool = False
    line_join: float = Field(default=1.0, ge=0.0, le=10.0)
    line_min: float = Field(default=2.0, ge=0.0, le=100.0)
    busy: float = Field(default=0.0, ge=0.0, le=1.0)
    shape_levels: tuple[float, ...] = (0.55,)
    shape_blur: float = Field(default=0.6, ge=0.0, le=10.0)
    shape_min: float = Field(default=25.0, ge=0.0, le=10000.0)
    silhouette: bool = True
    grid: float = Field(default=8.0, ge=2.0, le=16.0)
    depth: str = ""
    depth_levels: int = Field(default=16, ge=1, le=64)
    depth_gap: float = Field(default=1.0, ge=0.0, le=10.0)
    seed: int | None = None

    @field_validator("shape_levels")
    @classmethod
    def _check_levels(cls, levels: tuple[float, ...]) -> tuple[float, ...]:
        if len(levels) > 8:
            raise ValueError(f"at most 8 shape levels, got {len(levels)}")
        if any(not 0.0 < level < 1.0 for level in levels):
            raise ValueError(f"shape levels must be in (0, 1), got {levels}")
        return tuple(sorted(levels))

    @field_validator("edge_model")
    @classmethod
    def _check_edge_model(cls, model: str) -> str:
        if model not in ("", "teed", "dexined"):
            raise ValueError("edge_model must be '', 'teed' or 'dexined'")
        return model


def _simplify(path: NDArray[np.float64], tolerance: float) -> NDArray[np.float64]:
    if len(path) < 3:
        return path
    return np.asarray(LineString(path).simplify(tolerance).coords, dtype=np.float64)


_MIN_STEP_MM = 0.5
"""Shortest segment kept inside a stroke: shorter steps slow a plotter down for nothing."""


def _thin(points: NDArray[np.float64], min_step: float) -> NDArray[np.float64]:
    """Drop interior vertices closer than ``min_step`` to the last kept one; keep both ends."""
    if len(points) < 3:
        return points
    kept = [points[0]]
    for point in points[1:-1]:
        if float(np.hypot(*(point - kept[-1]))) >= min_step:
            kept.append(point)
    if len(kept) > 1 and float(np.hypot(*(points[-1] - kept[-1]))) < min_step:
        kept.pop()
    kept.append(points[-1])
    return np.asarray(kept, dtype=np.float64)


def _enclosed_area(path: NDArray[np.float64]) -> float:
    rows, cols = path[:, 0], path[:, 1]
    return 0.5 * abs(float(np.dot(cols, np.roll(rows, 1)) - np.dot(rows, np.roll(cols, 1))))


def feature_line_paths(
    guided: NDArray[np.float64],
    subject: NDArray[np.bool_],
    settings: ContourSettings,
    grid: float,
    edge_response: NDArray[np.float64] | None = None,
) -> list[NDArray[np.float64]]:
    """Feature lines inside the subject, (row, col) paths on the grid."""
    sigma = settings.line_scale * grid
    xdog = xdog_mask(1.0 - guided, sigma, settings.line_threshold, settings.line_weak)
    if edge_response is not None:
        learned = response_mask(edge_response, settings.edge_threshold, settings.line_weak)
        ink = xdog | learned if settings.combine_edges else learned
    else:
        ink = xdog
    if not subject.all():
        # The step to white paper is drawn by the silhouette, not twice; XDoG's
        # wider Gaussian (1.6 sigma) answers up to about 3.5 sigma inside it.
        margin = round(0.8 * grid + 3.5 * sigma)
        ink &= ndimage.binary_erosion(subject, iterations=max(1, margin))
    ink = drop_small(ink, 0.6 * grid**2)
    paths = [_simplify(path, 0.6) for path in skeleton_paths(ink)]
    if settings.line_join > 0.0:
        paths = join_lines(paths, settings.line_join * grid)
    paths = [smooth_path(path) for path in paths]
    paths = [path for path in paths if path_length(path) >= settings.line_min * grid]
    if settings.busy > 0.0:
        paths = drop_busy(paths, ink, 4.0 * grid, settings.busy, 4.0 * grid)
    return paths


def shape_paths(
    guided: NDArray[np.float64], settings: ContourSettings, grid: float
) -> list[NDArray[np.float64]]:
    """Smoothed outlines of the tone at each shape level, (row, col) paths on the grid."""
    if not settings.shape_levels:
        return []
    soft = guided
    if settings.shape_blur > 0.0:
        soft = ndimage.gaussian_filter(guided, settings.shape_blur * grid)
    min_area = settings.shape_min * grid**2
    min_open = 3.0 * settings.line_min * grid
    paths: list[NDArray[np.float64]] = []
    for level in settings.shape_levels:
        for raw in measure.find_contours(soft, level):  # type: ignore[no-untyped-call]
            contour = np.asarray(raw, dtype=np.float64)
            if len(contour) < 3:
                continue
            closed = bool(np.allclose(contour[0], contour[-1]))
            if closed and _enclosed_area(contour) < min_area:
                continue
            if not closed and path_length(contour) < min_open:
                continue  # open runs end at the image border
            paths.append(smooth_path(_simplify(contour, 0.5)))
    return paths


_DEPTH_MIN_MM = 3.0
"""Shortest depth contour piece kept, in millimetres."""

_DEPTH_INSET_MM = 0.5
"""Depth contours stop this far inside the subject's outline (the silhouette's step)."""


def _runs(path: NDArray[np.float64], keep: NDArray[np.bool_]) -> list[NDArray[np.float64]]:
    """Split ``path`` into the runs of points where ``keep`` is true."""
    runs: list[NDArray[np.float64]] = []
    start = None
    for index, flag in enumerate(keep):
        if flag and start is None:
            start = index
        elif not flag and start is not None:
            runs.append(path[start:index])
            start = None
    if start is not None:
        runs.append(path[start:])
    return runs


def depth_contour_paths(
    fine: Image.Image, settings: ContourSettings, grid: float
) -> list[NDArray[np.float64]]:
    """Lines of equal depth over the near subject, (row, col) paths on the grid.

    The depth is prepared as in ``relief`` (thin structures removed, the
    subject's depth range stretched to 0 - 1, a light blur) without its detail
    boost, which makes the lines ripple. Levels are spread evenly over the
    range; points where the next level is closer than ``depth_gap`` are cut.
    """
    from penpath.core.drawing.pfm_relief import ReliefSettings, height_field
    from penpath.core.image.depth import load_depth, subject_mask

    prepared = ReliefSettings(depth=settings.depth, detail=0.0, edge=0.0, smooth=0.6)
    field = height_field(fine, prepared, grid)
    near = subject_mask(load_depth(settings.depth, fine.size)) > 0.5
    inset = max(1, round(_DEPTH_INSET_MM * grid))
    near = ndimage.binary_erosion(near, iterations=inset)
    if not near.any():
        return []
    step = 1.0 / (settings.depth_levels + 1)
    rows, cols = np.gradient(ndimage.gaussian_filter(field, 0.15 * grid))
    slope = np.hypot(rows, cols)
    spaced = step >= settings.depth_gap * grid * slope
    keep = near & spaced
    masked = np.where(near, field, np.nan)
    shortest = _DEPTH_MIN_MM * grid
    paths: list[NDArray[np.float64]] = []
    for level in np.arange(1, settings.depth_levels + 1) * step:
        for raw in measure.find_contours(masked, level):  # type: ignore[no-untyped-call]
            contour = np.asarray(raw, dtype=np.float64)
            index = np.round(contour).astype(int)
            flags = keep[
                np.clip(index[:, 0], 0, keep.shape[0] - 1),
                np.clip(index[:, 1], 0, keep.shape[1] - 1),
            ]
            paths.extend(
                smooth_path(_simplify(run, 0.5))
                for run in _runs(contour, flags)
                if len(run) >= 2 and path_length(run) >= shortest
            )
    return paths


def contour_strokes(
    image: Image.Image,
    settings: ContourSettings,
    pixels_per_mm: float,
    pen_width_mm: float,
) -> list[LineString]:
    """Draw a picture with clean outlines only: feature lines, shape edges, silhouette.

    Registered as the ``contour`` PFM (``--pfm contour``).

    Parameters
    ----------
    image : PIL.Image.Image
        Input image (any mode; a white or cut-out background stays paper).
    settings : ContourSettings
        Algorithm configuration, in millimetres on paper.
    pixels_per_mm : float
        Working-image pixels per paper millimetre. Must be positive.
    pen_width_mm : float
        Pen tip width in millimetres. Must be positive.

    Returns
    -------
    list[LineString]
        Strokes in working-image pixel coordinates (origin top-left): shape
        outlines, then feature lines, then the silhouette, then the depth
        contours. A blank image returns an empty list.

    Raises
    ------
    ValueError
        If ``pixels_per_mm`` or ``pen_width_mm`` is not a positive number.
    penpath.core.image.depth.DepthMapError
        If the depth map cannot be read or does not match the image.
    """
    check_scale(pixels_per_mm, pen_width_mm)
    from PIL import Image as PILImage

    if image.width == 0 or image.height == 0:
        return []
    upscale = max(1.0, settings.grid / pixels_per_mm)
    grid = pixels_per_mm * upscale
    width, height = (max(2, round(side * upscale)) for side in image.size)
    fine = image.convert("L").resize((width, height), PILImage.Resampling.BICUBIC)
    darkness = darkness_map(fine)
    subject = subject_of(darkness)
    if not subject.any():
        return []
    guided = guided_smooth(darkness, radius=max(1, round(0.6 * grid)), eps=0.004)

    paths = shape_paths(guided, settings, grid)
    if settings.lines:
        edge_response = None
        if settings.edge_model:
            from penpath.core.drawing.learned_edges import learned_edge_response

            raw = learned_edge_response(image.convert("RGB"), settings.edge_model)
            if raw.shape == (height, width):
                edge_response = raw
            else:
                restored = PILImage.fromarray(raw.astype(np.float32), mode="F").resize(
                    (width, height), PILImage.Resampling.BICUBIC
                )
                edge_response = np.asarray(restored, dtype=np.float64)
        paths += feature_line_paths(guided, subject, settings, grid, edge_response)
    if settings.silhouette and not subject.all():
        paths += silhouette_paths(subject, grid)
    if settings.depth:
        paths += depth_contour_paths(fine, settings, grid)
    limit = np.array([image.width - 1.0, image.height - 1.0])
    strokes: list[LineString] = []
    for path in paths:
        points = np.clip(path[:, ::-1] / upscale, 0.0, limit)
        line = LineString(_thin(points, _MIN_STEP_MM * pixels_per_mm)).simplify(0.3 / upscale)
        if isinstance(line, LineString) and not line.is_empty and line.length > 0.0:
            strokes.append(line)
    return strokes


__all__ = [
    "REMOVED_SETTINGS",
    "ContourSettings",
    "contour_strokes",
    "depth_contour_paths",
    "feature_line_paths",
    "shape_paths",
]
