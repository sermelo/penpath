"""Edge Sketch PFM: short, nearly straight strokes grown along the image's edges.

Port of the algorithm of img2plot by Evan Fletcher
(https://github.com/evanfletcher42/img2plot, MIT licence, 2018), rewritten for
penpath with settings in millimetres. The result looks like a quick notebook
sketch: strokes follow outlines and shading edges, and darker parts of the
picture get more of them.

1. The greyscale image is stretched to the full range, optionally given local
   contrast (CLAHE, img2plot's default; off here) and a small blur.
2. Importance is the gradient magnitude (Sobel) times the local darkness, so
   strong edges in dark areas come first.
3. The strongest remaining pixel seeds a stroke. It grows both ways along the
   edge (across the gradient); its direction follows the edge through a
   low-pass filter, so a stroke bends a little but stays nearly straight. A side
   stops where importance falls below ``continue_ratio`` of the seed's, where it
   reaches an earlier stroke, or once it has turned more than ``max_bend``.
4. Strokes shorter than ``min_length`` are dropped. Importance within
   ``line_spacing`` of a drawn stroke is cleared, so the next stroke goes
   elsewhere.
5. Drawing stops when the strongest remaining seed is weaker than
   ``stop_ratio`` of the first one.

Differences from img2plot: the edge direction comes from a smoothed structure
tensor (no sign flips on thin lines), the low-pass filter works on direction
vectors (no angle wrap-around), seeds are visited in one sorted pass instead of
an ``argmax`` per stroke, and a stroke keeps its slight bend instead of being
redrawn as one straight segment.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, Field, model_validator
from scipy import ndimage  # type: ignore[import-untyped]
from shapely import LineString
from skimage import exposure

from penpath.core.cancel import check_cancelled
from penpath.core.drawing.common import check_scale, darkness_map

if TYPE_CHECKING:
    from PIL import Image

_MIN_GRID = 5.0
"""Least pixels per millimetre of the internal grid the strokes are grown on."""
_DARKNESS_BLUR_MM = 1.0
"""Blur of the darkness that weights the edges, in millimetres."""
_TENSOR_BLUR_MM = 0.6
_BUSY_BLUR_MM = 1.5
"""Window over which ``busy`` measures how consistent the edge direction is."""
_BUSY_EXPONENT = 3.0
"""Blur of the structure tensor that gives the edge direction, in millimetres."""
_DIRECTION_MEMORY_MM = 5.0
"""Low-pass length of the stroke direction: the edge direction is followed with
weight ``step / memory`` per step (img2plot: 0.05 per pixel)."""
_PEAK_PERCENTILE = 99.9
"""The first peak is this percentile of importance, so one hot pixel cannot set it."""
_CLAHE_TILES = 8
"""CLAHE tiles along the shorter image side."""
_SIMPLIFY_MM = 0.05
"""Stroke simplification tolerance, in millimetres."""


class EdgeSketchSettings(BaseModel):
    """Settings for the Edge Sketch PFM.

    Lengths are in millimetres on paper; the image scale is passed to
    :func:`edge_sketch_strokes`.

    Parameters
    ----------
    min_length : float
        Shortest stroke drawn, in millimetres (> 0). Longer gives a looser
        sketch that leaves out small details. Default 2.5.
    max_length : float
        Longest stroke, in millimetres (>= ``min_length``). Default 25.
    line_spacing : float
        Space kept clear around a drawn stroke, in millimetres (> 0): no new
        stroke starts or runs within it. Smaller packs strokes closer: darker
        and more ink. Default 0.7.
    max_bend : float
        How far a stroke may turn from its starting direction before it ends,
        in degrees (1 - 90). Small gives straight dashes, large lets strokes
        follow curves. Default 20.
    stop_ratio : float
        Drawing stops when the strongest remaining edge is weaker than this
        share of the strongest one (0 - 1, exclusive). Smaller draws more,
        fainter edges. Default 0.15.
    continue_ratio : float
        A stroke ends where the edge is weaker than this share of the edge it
        started on (0 - 1, exclusive of 1). Larger gives shorter strokes.
        Default 0.1.
    blur : float
        Gaussian blur before edges are measured, in millimetres (>= 0).
        Larger ignores fine texture and gives longer strokes. Default 0.25.
    local_contrast : bool
        Equalise contrast locally (CLAHE) first, as img2plot does, so edges
        in light areas get strokes too. Busier; off by default so the darkness
        weighting keeps light areas open. Default False.
    busy : float
        Thin out strokes on busy texture (feathers, fur, foliage, stone), 0 -
        1. Edges are weighted by how consistent their direction is over about
        1.5 mm (structure-tensor coherence): an outline keeps its weight,
        criss-crossing texture loses it. 0 (default) is off; 0.5 calms
        feathers and leaves; 1 keeps little more than outlines. Also thins
        wanted texture (stone, small facial features), so it stays off by
        default.
    seed : int | None
        Random seed that breaks ties between equally strong edges. None is
        non-deterministic only for such ties. Default None.
    """

    min_length: float = Field(default=2.5, gt=0.0, le=200.0)
    max_length: float = Field(default=25.0, gt=0.0, le=1000.0)
    line_spacing: float = Field(default=0.7, gt=0.0, le=20.0)
    max_bend: float = Field(default=20.0, ge=1.0, le=90.0)
    stop_ratio: float = Field(default=0.15, gt=0.0, lt=1.0)
    continue_ratio: float = Field(default=0.1, ge=0.0, lt=1.0)
    blur: float = Field(default=0.25, ge=0.0, le=10.0)
    local_contrast: bool = False
    busy: float = Field(default=0.0, ge=0.0, le=1.0)
    seed: int | None = None

    @model_validator(mode="after")
    def _check_lengths(self) -> EdgeSketchSettings:
        if self.max_length < self.min_length:
            raise ValueError(
                f"max_length ({self.max_length} mm) must be at least "
                f"min_length ({self.min_length} mm)"
            )
        return self


def _prepared(image: Image.Image, settings: EdgeSketchSettings, grid: float) -> NDArray[np.float64]:
    """Lightness 0 - 1 on the internal grid: stretched, local contrast, blurred."""
    light = 1.0 - darkness_map(image)
    low, high = float(light.min()), float(light.max())
    if high - low < 1e-6:
        return np.ones_like(light)
    light = (light - low) / (high - low)
    if settings.local_contrast:
        tile = max(8, min(light.shape) // _CLAHE_TILES)
        light = np.asarray(exposure.equalize_adapthist(light, kernel_size=tile), dtype=np.float64)
    if settings.blur > 0.0:
        light = ndimage.gaussian_filter(light, settings.blur * grid)
    return np.asarray(light, dtype=np.float64)


def edge_fields(
    light: NDArray[np.float64], grid: float, busy: float = 0.0
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """Return importance and the unit edge direction ``(tx, ty)`` per pixel.

    Parameters
    ----------
    light : NDArray[np.float64]
        Prepared lightness, 0 black to 1 white.
    grid : float
        Pixels per millimetre of ``light``.
    busy : float
        0 - 1: how much importance falls where the edge direction is not
        consistent (texture); see :class:`EdgeSketchSettings`.

    Returns
    -------
    tuple of NDArray[np.float64]
        Importance (gradient magnitude times local darkness, >= 0) and the x
        and y components of the direction along the edge.
    """
    gx = ndimage.sobel(light, axis=1)
    gy = ndimage.sobel(light, axis=0)
    soft = ndimage.gaussian_filter(light, _DARKNESS_BLUR_MM * grid)
    importance = np.hypot(gx, gy) * (soft.max() - soft)
    sigma = _TENSOR_BLUR_MM * grid
    jxx = ndimage.gaussian_filter(gx * gx, sigma)
    jyy = ndimage.gaussian_filter(gy * gy, sigma)
    jxy = ndimage.gaussian_filter(gx * gy, sigma)
    # The gradient orientation; the edge runs at right angles to it.
    theta = 0.5 * np.arctan2(2.0 * jxy, jxx - jyy)
    if busy > 0.0:
        wide = _BUSY_BLUR_MM * grid
        bxx = ndimage.gaussian_filter(gx * gx, wide)
        byy = ndimage.gaussian_filter(gy * gy, wide)
        bxy = ndimage.gaussian_filter(gx * gy, wide)
        coherence = np.sqrt((bxx - byy) ** 2 + 4.0 * bxy**2) / (bxx + byy + 1e-12)
        importance = importance * np.clip(coherence, 0.0, 1.0) ** (_BUSY_EXPONENT * busy)
    return importance, -np.sin(theta), np.cos(theta)


def _grow_side(
    importance: NDArray[np.float64],
    tangent: tuple[NDArray[np.float64], NDArray[np.float64]],
    start: tuple[float, float],
    heading: tuple[float, float],
    limits: tuple[float, float, int],
) -> list[tuple[float, float]]:
    """Grow one side of a stroke from ``start``; return its points, seed excluded."""
    floor, min_cos, max_steps = limits
    tx, ty = tangent
    height, width = importance.shape
    x, y = start
    hx, hy = heading
    dx, dy = hx, hy
    follow = 1.0 / _DIRECTION_MEMORY_MM
    points: list[tuple[float, float]] = []
    for _ in range(max_steps):
        nx, ny = x + dx, y + dy
        col, row = round(nx), round(ny)
        if not (0 <= col < width and 0 <= row < height):
            break
        if importance[row, col] <= floor:
            break
        ex, ey = float(tx[row, col]), float(ty[row, col])
        if ex * dx + ey * dy < 0.0:
            ex, ey = -ex, -ey
        dx, dy = dx + follow * (ex - dx), dy + follow * (ey - dy)
        norm = math.hypot(dx, dy)
        if norm < 1e-9:
            break
        dx, dy = dx / norm, dy / norm
        if dx * hx + dy * hy < min_cos:
            break
        x, y = nx, ny
        points.append((x, y))
    return points


def _clear(importance: NDArray[np.float64], path: NDArray[np.float64], radius: float) -> None:
    """Zero ``importance`` within ``radius`` pixels of the points of ``path``."""
    height, width = importance.shape
    reach = math.ceil(radius)
    oy, ox = np.mgrid[-reach : reach + 1, -reach : reach + 1]
    inside = ox * ox + oy * oy <= radius * radius
    cols = np.rint(path[:, 0]).astype(np.int64)[:, None] + ox[inside][None, :]
    rows = np.rint(path[:, 1]).astype(np.int64)[:, None] + oy[inside][None, :]
    keep = (cols >= 0) & (cols < width) & (rows >= 0) & (rows < height)
    importance[rows[keep], cols[keep]] = 0.0


def grow_strokes(
    importance: NDArray[np.float64],
    tangent: tuple[NDArray[np.float64], NDArray[np.float64]],
    settings: EdgeSketchSettings,
    grid: float,
) -> list[NDArray[np.float64]]:
    """Grow strokes from the strongest seeds until the stop ratio is reached.

    Parameters
    ----------
    importance : NDArray[np.float64]
        Seed strength per pixel; cleared in place under drawn strokes.
    tangent : tuple of NDArray[np.float64]
        Unit edge direction ``(tx, ty)`` per pixel.
    settings : EdgeSketchSettings
        Lengths in millimetres, angles in degrees.
    grid : float
        Pixels per millimetre of the arrays.

    Returns
    -------
    list[NDArray[np.float64]]
        Strokes as ``(n, 2)`` arrays of ``(x, y)`` pixel positions, in the
        order they were drawn (strongest edges first).
    """
    peak = float(np.percentile(importance, _PEAK_PERCENTILE)) if importance.size else 0.0
    if peak <= 0.0:
        return []
    rng = np.random.default_rng(settings.seed)
    # Tiny noise only reorders exactly equal seeds (flat synthetic edges).
    order_key = importance + rng.random(importance.shape) * peak * 1e-9
    flat = np.flatnonzero(order_key >= settings.stop_ratio * peak)
    flat = flat[np.argsort(-order_key.ravel()[flat], kind="stable")]
    width = importance.shape[1]
    min_cos = math.cos(math.radians(settings.max_bend))
    side_steps = max(1, round(settings.max_length * grid / 2.0))
    min_steps = settings.min_length * grid
    radius = settings.line_spacing * grid
    strokes: list[NDArray[np.float64]] = []
    for index in flat.tolist():
        check_cancelled()
        row, col = divmod(index, width)
        strength = float(importance[row, col])
        if strength < settings.stop_ratio * peak:
            continue
        hx, hy = float(tangent[0][row, col]), float(tangent[1][row, col])
        limits = (settings.continue_ratio * strength, min_cos, side_steps)
        ahead = _grow_side(importance, tangent, (col, row), (hx, hy), limits)
        behind = _grow_side(importance, tangent, (col, row), (-hx, -hy), limits)
        if len(ahead) + len(behind) < min_steps:
            importance[row, col] = 0.0
            continue
        path = np.array([*behind[::-1], (float(col), float(row)), *ahead], dtype=np.float64)
        _clear(importance, path, radius)
        strokes.append(path)
    return strokes


def edge_sketch_strokes(
    image: Image.Image,
    settings: EdgeSketchSettings,
    pixels_per_mm: float,
    pen_width_mm: float,
) -> list[LineString]:
    """Draw the image as short strokes grown along its edges.

    Registered as the ``edge_sketch`` PFM (``--pfm edge_sketch``).

    Parameters
    ----------
    image : PIL.Image.Image
        Input image (any mode, converted to greyscale).
    settings : EdgeSketchSettings
        Algorithm configuration, in millimetres on paper.
    pixels_per_mm : float
        Working-image pixels per paper millimetre. Must be positive.
    pen_width_mm : float
        Pen tip width in millimetres. Must be positive; accepted for the same
        call signature as the other millimetre-based PFMs.

    Returns
    -------
    list[LineString]
        Strokes in working-image pixel coordinates (origin top-left), strongest
        edges first. A blank or flat image returns an empty list.

    Raises
    ------
    ValueError
        If ``pixels_per_mm`` or ``pen_width_mm`` is not a positive number.
    """
    check_scale(pixels_per_mm, pen_width_mm)
    from PIL import Image as PILImage

    if image.width < 2 or image.height < 2:
        return []
    upscale = max(1.0, _MIN_GRID / pixels_per_mm)
    grid = pixels_per_mm * upscale
    size = (max(2, round(image.width * upscale)), max(2, round(image.height * upscale)))
    fine = image.convert("L")
    if size != fine.size:
        fine = fine.resize(size, PILImage.Resampling.BICUBIC)
    importance, tx, ty = edge_fields(_prepared(fine, settings, grid), grid, settings.busy)
    limit = np.array([image.width - 1.0, image.height - 1.0])
    strokes: list[LineString] = []
    for path in grow_strokes(importance, (tx, ty), settings, grid):
        points = np.clip(path / upscale, 0.0, limit)
        line = LineString(points).simplify(_SIMPLIFY_MM * pixels_per_mm)
        if isinstance(line, LineString) and line.length > 0.0:
            strokes.append(line)
    return strokes


__all__ = ["EdgeSketchSettings", "edge_fields", "edge_sketch_strokes", "grow_strokes"]
