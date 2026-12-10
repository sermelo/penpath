"""Relief PFM: the subject's 3D shape as raised ridgelines.

Parallel lines run across the page, and each point is lifted towards the top
of the page by the height of the surface under it, so near parts of the
subject rise like a terrain seen from the front (the "Joy Division" or
ridgeline plot). Lines are processed from the front (bottom) to the back,
and a line is hidden wherever a line in front of it already rose above it
(floating-horizon hidden-line removal), so the subject reads as a solid
shape. The result is a few long strokes, one or a few per line, whatever the
photo's lighting or colours.

The height comes from a depth map (near = white; ``depth=auto`` in
``penpath convert`` makes one with the optional ``ml`` extra). Without one
the image's darkness is used as the height, which gives the classic
brightness-terrain plot. The height is made in three steps:

1. **Stretch.** With a depth map, the depth range of the near subject
   (Otsu split of the depth) is stretched to 0 - 1 and the background clipped
   to 0, so the subject's own relief uses the whole ``height`` and the
   background stays flat.
2. **Detail.** The small forms (eyes, nose, folds) are weak in a monocular
   depth map. ``detail`` adds back the difference between the depth and a
   blur of it (``detail_size`` across), blurred inside the subject only so
   the silhouette's step does not ring.
3. **Edges.** Near the silhouette the height is blended into a blur of
   itself over ``edge``, so lines climb onto the subject as slopes instead
   of stacking into vertical walls.

Thin near structures (whiskers, twigs) are removed first (``thin``), or they
stand up as spikes.

Lengths are in millimetres on paper.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, Field
from scipy import ndimage  # type: ignore[import-untyped]
from shapely import LineString, MultiLineString, clip_by_rect

from penpath.core.drawing.common import check_scale, darkness_map

if TYPE_CHECKING:
    from PIL import Image

_MIN_SUBJECT_SHARE = 0.01
"""Smallest share of the image the near subject must cover to be stretched alone."""

_DARKNESS_BLUR = 1.5
"""Smallest blur of the darkness used as height without a depth map, in millimetres."""

_MIN_RANGE = 0.05
"""Smallest depth range inside the subject worth stretching; a flatter subject is kept as is."""

_FLAT = 1e-3
"""Height below which a line counts as lying flat on the background."""


class ReliefSettings(BaseModel):
    """Settings for the Relief PFM (ridgelines raised by depth).

    Parameters
    ----------
    depth : str
        Depth map (near = white), or ``auto`` for ``penpath convert`` to make
        one with the depth model (``ml`` extra). Empty uses the image's
        darkness (blurred by at least 1.5 mm) as the height instead: dark is
        raised. Default empty.
    spacing : float
        Distance between the lines before they are raised, in millimetres
        (> 0). Default 2.0.
    height : float
        How far the nearest point is raised, in millimetres (>= 0). About 8
        to 12 times ``spacing`` gives a strong relief. Default 20.0.
    angle : float
        Direction of the lines in degrees (-90 - 90); 0 is horizontal and
        raises towards the top of the page. Default 0.
    thin : float
        Near structures narrower than this are removed from the depth, in
        millimetres (>= 0): whiskers, hair and twigs would otherwise stand up
        as spikes. 0 keeps them. Only with a depth map. Default 1.5.
    stretch : bool
        With a depth map, stretch the near subject's depth to the full height
        and flatten the background. Default True.
    detail : float
        Boost of small depth features (eyes, nose, folds): the depth minus
        its blur, times this, is added back (0 - 10). 0 keeps the depth map's
        own shape; 2 shows more of a face but also more texture. Only with a
        depth map. Default 1.0.
    detail_size : float
        Size of the features ``detail`` boosts, in millimetres (> 0): the
        blur's standard deviation. Default 4.0.
    edge : float
        Width over which the subject's step off the background is spread, in
        millimetres (>= 0), so the lines climb the silhouette as slopes instead
        of stacking up as vertical walls. 0 keeps sharp walls. Needs a
        subject (``stretch`` with a depth map). Default 3.0.
    smooth : float
        Blur of the final height, in millimetres (>= 0), against jagged lines
        from pixel noise. Default 0.4.
    background : bool
        Draw the flat parts of the lines (where the height is 0). False keeps
        only the raised subject. Default True.
    min_length : float
        Visible pieces shorter than this are dropped, in millimetres (>= 0).
        Default 1.0.
    seed : int | None
        Accepted like the other PFMs; the drawing has no randomness.
        Default None.
    """

    depth: str = ""
    spacing: float = Field(default=2.0, gt=0.0)
    height: float = Field(default=20.0, ge=0.0)
    angle: float = Field(default=0.0, ge=-90.0, le=90.0)
    thin: float = Field(default=1.5, ge=0.0)
    stretch: bool = True
    detail: float = Field(default=1.0, ge=0.0, le=10.0)
    detail_size: float = Field(default=4.0, gt=0.0)
    edge: float = Field(default=3.0, ge=0.0)
    smooth: float = Field(default=0.4, ge=0.0)
    background: bool = True
    min_length: float = Field(default=1.0, ge=0.0)
    seed: int | None = None


def _subject(depth: NDArray[np.float64]) -> NDArray[np.bool_] | None:
    """Find the near subject of a depth map; None when it is too small to use."""
    from penpath.core.image.depth import subject_mask

    near = subject_mask(depth) > 0.5
    if near.mean() < _MIN_SUBJECT_SHARE:
        return None
    return np.asarray(near)


def _masked_blur(
    values: NDArray[np.float64], mask: NDArray[np.bool_], sigma: float
) -> NDArray[np.float64]:
    """Gaussian blur of ``values`` using only the pixels inside ``mask``."""
    weight = ndimage.gaussian_filter(mask.astype(np.float64), sigma)
    blurred = ndimage.gaussian_filter(np.where(mask, values, 0.0), sigma)
    return np.asarray(np.where(mask, blurred / np.maximum(weight, 1e-6), values))


def _soften_edge(
    field: NDArray[np.float64], subject: NDArray[np.bool_], width: float
) -> NDArray[np.float64]:
    """Blend ``field`` into a blur of itself within ``width`` pixels of the subject's outline."""
    inner = ndimage.distance_transform_edt(subject)
    outer = ndimage.distance_transform_edt(~subject)
    distance = np.where(subject, inner, outer)
    keep = np.clip(distance / width, 0.0, 1.0)
    blurred = ndimage.gaussian_filter(field, width / 2.0)
    return np.asarray(keep * field + (1.0 - keep) * blurred)


def height_field(
    image: Image.Image, settings: ReliefSettings, pixels_per_mm: float
) -> NDArray[np.float64]:
    """Height of the surface per image pixel, about 0 (flat) - 1 (nearest).

    Parameters
    ----------
    image : PIL.Image.Image
        Working image; its darkness is the height without a depth map.
    settings : ReliefSettings
        Algorithm configuration.
    pixels_per_mm : float
        Working-image pixels per paper millimetre.

    Returns
    -------
    numpy.ndarray
        ``(height, width)`` array, minimum 0.
    """
    if not settings.depth:
        # Photo texture is not shape: only the broad tones make a readable terrain.
        darkness = np.clip(darkness_map(image), 0.0, 1.0)
        blur = max(settings.smooth, _DARKNESS_BLUR) * pixels_per_mm
        return np.asarray(ndimage.gaussian_filter(darkness, blur), dtype=np.float64)
    from penpath.core.image.depth import load_depth

    field = load_depth(settings.depth, image.size)
    size = round(settings.thin * pixels_per_mm)
    if size >= 2:
        field = ndimage.grey_opening(field, size=(size, size))
    subject = _subject(field) if settings.stretch else None
    if subject is not None:
        low, high = np.percentile(field[subject], [2.0, 98.0])
        if high - low > _MIN_RANGE:
            field = np.clip((field - low) / (high - low), 0.0, 1.0)
    if settings.detail > 0.0:
        inside = subject if subject is not None else np.ones(field.shape, dtype=bool)
        base = _masked_blur(field, inside, settings.detail_size * pixels_per_mm)
        field = np.where(inside, field + settings.detail * (field - base), field)
    if subject is not None and settings.edge > 0.0:
        field = _soften_edge(field, subject, settings.edge * pixels_per_mm)
    if settings.smooth > 0.0:
        field = ndimage.gaussian_filter(field, settings.smooth * pixels_per_mm)
    return np.asarray(np.maximum(field, 0.0), dtype=np.float64)


def _crossing(
    s: NDArray[np.float64], lifted: NDArray[np.float64], margin: NDArray[np.float64], i: int
) -> tuple[float, float]:
    """Point between samples ``i`` and ``i + 1`` where the margin crosses zero."""
    a, b = margin[i], margin[i + 1]
    frac = a / (a - b) if math.isfinite(a) and math.isfinite(b) and a != b else 0.0
    frac = min(max(frac, 0.0), 1.0)
    return (
        float(s[i] + frac * (s[i + 1] - s[i])),
        float(lifted[i] + frac * (lifted[i + 1] - lifted[i])),
    )


def _visible_runs(
    s: NDArray[np.float64],
    lifted: NDArray[np.float64],
    margin: NDArray[np.float64],
    valid: NDArray[np.bool_],
) -> list[list[tuple[float, float]]]:
    """Pieces of one line where ``margin > 0``, ends moved to the exact crossings.

    ``margin`` is how far the line is above everything in front of it
    (``inf`` where nothing is in front); ``valid`` marks samples on the image.
    """
    shown = valid & (margin > 0.0)
    runs: list[list[tuple[float, float]]] = []
    count = len(s)
    i = 0
    while i < count:
        if not shown[i]:
            i += 1
            continue
        start = i
        while i + 1 < count and shown[i + 1]:
            i += 1
        run = [(float(s[k]), float(lifted[k])) for k in range(start, i + 1)]
        if start > 0 and valid[start - 1]:
            run.insert(0, _crossing(s, lifted, margin, start - 1))
        if i + 1 < count and valid[i + 1]:
            run.append(_crossing(s, lifted, margin, i))
        runs.append(run)
        i += 1
    return runs


def ridgelines(
    field: NDArray[np.float64],
    spacing_px: float,
    height_px: float,
    angle_deg: float,
    gap_px: float,
    *,
    background: bool = True,
) -> list[list[tuple[float, float]]]:
    """Raise parallel lines over ``field`` and remove their hidden parts.

    Parameters
    ----------
    field : numpy.ndarray
        Height per pixel, ``(rows, cols)``, about 0 - 1.
    spacing_px : float
        Distance between the flat lines in pixels (> 0).
    height_px : float
        Lift of a height of 1, in pixels.
    angle_deg : float
        Direction of the lines; 0 is horizontal, lifted towards row 0.
    gap_px : float
        A line is hidden unless it is at least this far above every line in
        front of it, so lines never draw on top of one another.
    background : bool
        Keep the flat parts of the lines.

    Returns
    -------
    list[list[tuple[float, float]]]
        Visible pieces as ``(x, y)`` pixel points, front lines first, every
        other line reversed so the pen sweeps back and forth.
    """
    rows, cols = field.shape
    theta = math.radians(angle_deg)
    along = np.array([math.cos(theta), math.sin(theta)])
    across = np.array([-math.sin(theta), math.cos(theta)])  # towards the front
    centre = np.array([(cols - 1) / 2.0, (rows - 1) / 2.0])
    reach = math.hypot(cols, rows) / 2.0 + 1.0
    step = 1.0
    s = np.arange(-reach, reach + step, step)
    horizon = np.full(len(s), np.inf)
    pieces: list[list[tuple[float, float]]] = []
    offsets = np.arange(0.0, reach + spacing_px, spacing_px)
    offsets = np.concatenate((offsets[::-1], -offsets[1:]))  # front (+) to back (-)
    for index, t in enumerate(offsets):
        xs = centre[0] + s * along[0] + t * across[0]
        ys = centre[1] + s * along[1] + t * across[1]
        # One sample past the border, so the lines reach it once clipped.
        valid = (xs > -step) & (xs < cols - 1.0 + step) & (ys > -step) & (ys < rows - 1.0 + step)
        if not valid.any():
            continue
        height = np.zeros(len(s))
        height[valid] = ndimage.map_coordinates(
            field, [ys[valid], xs[valid]], order=1, mode="nearest"
        )
        lifted = t - height_px * height
        margin = (horizon - gap_px) - lifted
        drawn = valid if background else valid & (height > _FLAT)
        runs = _visible_runs(s, lifted, margin, drawn)
        horizon = np.where(valid, np.minimum(horizon, lifted), horizon)
        line = [
            [
                (
                    float(centre[0] + a * along[0] + b * across[0]),
                    float(centre[1] + a * along[1] + b * across[1]),
                )
                for a, b in run
            ]
            for run in runs
        ]
        if index % 2 == 1:
            line = [run[::-1] for run in line[::-1]]
        pieces.extend(line)
    return pieces


def _clipped(points: list[tuple[float, float]], cols: int, rows: int) -> list[LineString]:
    """Cut a polyline to the parts inside the image."""
    if len(points) < 2:
        return []
    inside = clip_by_rect(LineString(points), 0.0, 0.0, cols - 1.0, rows - 1.0)
    if isinstance(inside, LineString):
        return [] if inside.is_empty else [inside]
    if isinstance(inside, MultiLineString):
        return list(inside.geoms)
    return []


def relief_strokes(
    image: Image.Image,
    settings: ReliefSettings,
    pixels_per_mm: float,
    pen_width_mm: float,
) -> list[LineString]:
    """Draw the surface as ridgelines raised by depth, hidden lines removed.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image (any mode); only its size is used with a depth map.
    settings : ReliefSettings
        Algorithm configuration, in millimetres on paper.
    pixels_per_mm : float
        Working-image pixels per paper millimetre. Must be positive.
    pen_width_mm : float
        Pen tip width in millimetres. Must be positive; a line closer than
        this above the lines in front of it is hidden.

    Returns
    -------
    list[LineString]
        Strokes in image pixel coordinates, inside the image.

    Raises
    ------
    ValueError
        If ``pixels_per_mm`` or ``pen_width_mm`` is not a positive number.
    penpath.core.image.depth.DepthMapError
        If the depth map cannot be read or does not match the image.
    """
    check_scale(pixels_per_mm, pen_width_mm)
    field = height_field(image, settings, pixels_per_mm)
    spacing_px = settings.spacing * pixels_per_mm
    gap_px = min(pen_width_mm, 0.5 * settings.spacing) * pixels_per_mm
    pieces = ridgelines(
        field,
        spacing_px,
        settings.height * pixels_per_mm,
        settings.angle,
        gap_px,
        background=settings.background,
    )
    rows, cols = field.shape
    shortest = settings.min_length * pixels_per_mm
    tolerance = 0.02 * pixels_per_mm
    return [
        LineString(part.simplify(tolerance).coords)
        for piece in pieces
        for part in _clipped(piece, cols, rows)
        if part.length >= max(shortest, 1e-9)
    ]


__all__ = ["ReliefSettings", "height_field", "relief_strokes", "ridgelines"]
