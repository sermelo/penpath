"""Pen-and-ink PFM: engraving-style cross-hatching made from the photo itself.

The look an image model gives when asked to "redraw this photo as a
black-and-white pen-and-ink engraving with cross-hatching", without the model:

1. **Subject.** The white area touching the image border is background (a
   cut-out from ``penpath cutout`` or any plain white background); everything
   else is the subject.
2. **Tone by share.** The photo is smoothed with an edge-preserving guided
   filter, and each pixel's darkness is ranked among the subject's pixels. Hatch
   family ``k`` covers the darkest ``shares[k]`` of the subject, so the lightest
   part (skin, white clothes) stays paper whatever the photo's exposure.
3. **Curved hatching.** Each family is a set of parallel lines at its own angle,
   drawn as level lines of ``position across the lines + bulge * depth``: with a
   depth map they bow over near forms like the hatching of a relief engraving.
4. **Soft edges.** Hatch patches smaller than ``island`` are dropped, and each
   line's ends follow the tone with a small random offset (``jitter``), so
   neighbouring lines stop at different places and tone boundaries blend
   instead of being cut in a straight line. ``jitter=0`` gives hard,
   graphic tone blocks (preset ``bold``).
5. **Silhouette.** The subject's outline, smoothed, so a light figure on white
   paper still has an edge.

The work is done on a grid of at least ``grid`` pixels per millimetre (the
working image is upsampled), so the curves stay smooth at any working
resolution. Lengths are in millimetres on paper.
"""

from __future__ import annotations

import math
import random
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, Field, model_validator
from scipy import ndimage  # type: ignore[import-untyped]
from shapely import LineString
from skimage import measure

from penpath.core.drawing.common import check_scale, darkness_map

if TYPE_CHECKING:
    from PIL import Image

_PAPER_DARKNESS = 0.03
"""Darkness below which a border-connected pixel counts as white background."""


class PenAndInkSettings(BaseModel):
    """Settings for the Pen-and-ink PFM (engraving-style cross-hatching).

    Parameters
    ----------
    shares : tuple[float, ...]
        Share of the subject's pixels each hatch family covers, from the first
        (lightest) family to the last; decreasing, each in (0, 1], 1 to 4 values.
        Default ``(0.38, 0.16, 0.04)``: 62 % of the subject stays paper.
    angles : tuple[float, ...]
        Direction of each family in degrees (-360 - 360), same length as
        ``shares``. Default ``(45, -45, 0)``.
    spacing : tuple[float, ...]
        Distance between the lines of each family in millimetres (> 0, never
        below the pen width), same length as ``shares``. Default ``(1.2, 1.1, 1.0)``.
    jitter : float
        Random tone offset per line (0 - 0.5, in shares of the subject): line ends
        are staggered so tone boundaries blend. 0 cuts them straight. Default 0.07.
    island : float
        Smallest hatch patch kept, in square millimetres (>= 0). Default 6.
    depth : str
        Depth map of the same image (near = white), ``auto`` to make one with the
        optional model, or empty for none. Default empty.
    bulge : float
        How far the lines bow over the nearest forms, in millimetres (>= 0);
        needs ``depth``. Default 16.
    depth_blur : float
        Smoothing of the depth before bowing the lines, in millimetres (>= 0).
        Default 1.5.
    tone_blur : float
        Smoothing of the tone before it is ranked, in millimetres (>= 0).
        Default 0.5.
    min_length : float
        Shortest hatch line kept, in millimetres (>= 0). Default 1.2.
    silhouette : bool
        Draw the subject's outline (outlines shorter than 10 mm are skipped).
        Default True.
    grid : float
        Least pixels per millimetre of the internal grid (2 - 16). Default 8.
    seed : int | None
        Seed for the line-end offsets. Equal seeds give equal strokes; ``None`` is 0.
    """

    shares: tuple[float, ...] = (0.38, 0.16, 0.04)
    angles: tuple[float, ...] = (45.0, -45.0, 0.0)
    spacing: tuple[float, ...] = (1.2, 1.1, 1.0)
    jitter: float = Field(default=0.07, ge=0.0, le=0.5)
    island: float = Field(default=6.0, ge=0.0)
    depth: str = ""
    bulge: float = Field(default=16.0, ge=0.0)
    depth_blur: float = Field(default=1.5, ge=0.0)
    tone_blur: float = Field(default=0.5, ge=0.0)
    min_length: float = Field(default=1.2, ge=0.0)
    silhouette: bool = True
    grid: float = Field(default=8.0, ge=2.0, le=16.0)
    seed: int | None = None

    @model_validator(mode="after")
    def _check_families(self) -> PenAndInkSettings:
        count = len(self.shares)
        if not 1 <= count <= 4:
            raise ValueError("shares needs 1 to 4 values")
        if len(self.angles) != count or len(self.spacing) != count:
            raise ValueError("shares, angles and spacing need the same number of values")
        if any(not 0.0 < share <= 1.0 for share in self.shares):
            raise ValueError("every share must be in (0, 1]")
        if any(b > a for a, b in zip(self.shares, self.shares[1:], strict=False)):
            raise ValueError("shares must not increase: later families cover the darker part")
        if any(not -360.0 <= angle <= 360.0 for angle in self.angles):
            raise ValueError("angles must be within -360 - 360")
        if any(gap <= 0.0 for gap in self.spacing):
            raise ValueError("every spacing must be positive")
        return self


def subject_of(darkness: NDArray[np.float64]) -> NDArray[np.bool_]:
    """Everything except the near-white area that touches the image border."""
    paper = darkness < _PAPER_DARKNESS
    labels, _ = ndimage.label(paper)
    border = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    background = np.isin(labels, border[border > 0])
    return np.asarray(~background)


def guided_smooth(image: NDArray[np.float64], radius: int, eps: float) -> NDArray[np.float64]:
    """Edge-preserving blur: the guided filter (He et al. 2010) with the image as guide."""

    def mean(values: NDArray[np.float64]) -> NDArray[np.float64]:
        return np.asarray(ndimage.uniform_filter(values, 2 * radius + 1, mode="reflect"))

    local = mean(image)
    variance = mean(image * image) - local * local
    gain = variance / (variance + eps)
    return mean(gain) * image + mean(local - gain * local)


def tone_rank(darkness: NDArray[np.float64], subject: NDArray[np.bool_]) -> NDArray[np.float64]:
    """Darkness as its rank among the subject's pixels, 0 (lightest) - 1 (darkest)."""
    values = np.sort(darkness[subject])
    if values.size == 0:
        return np.zeros(darkness.shape)
    return np.searchsorted(values, darkness, side="right") / values.size


def family_regions(
    rank: NDArray[np.float64],
    subject: NDArray[np.bool_],
    shares: tuple[float, ...],
    island_px: int,
    reach_px: int,
) -> list[NDArray[np.bool_]]:
    """Where each family may draw: its tone region without small islands, grown by ``reach_px``."""
    regions = []
    for share in shares:
        region = (rank >= 1.0 - share) & subject
        region = ndimage.median_filter(region.astype(np.uint8), size=max(3, reach_px)) > 0
        labels, count = ndimage.label(region)
        if count:
            sizes = np.bincount(labels.ravel())[1:]
            region = np.isin(labels, 1 + np.flatnonzero(sizes >= island_px))
        if reach_px > 0:
            region = ndimage.binary_dilation(region, iterations=reach_px)
        regions.append(np.asarray(region & subject))
    return regions


def _resample(path: NDArray[np.float64], step: float) -> NDArray[np.float64]:
    lengths = np.r_[0.0, np.cumsum(np.hypot(*np.diff(path, axis=0).T))]
    if lengths[-1] <= step:
        return path
    at = np.arange(0.0, lengths[-1], step)
    return np.column_stack([np.interp(at, lengths, path[:, 0]), np.interp(at, lengths, path[:, 1])])


def hatch_family(
    allowed: NDArray[np.bool_],
    rank: NDArray[np.float64],
    threshold: float,
    relief: NDArray[np.float64],
    angle_deg: float,
    spacing_px: float,
    jitter: float,
    min_px: float,
    rng: random.Random,
) -> list[NDArray[np.float64]]:
    """Trace one hatch family as (row, col) paths.

    The lines are level lines of ``position across the lines + relief`` inside
    ``allowed``, kept where the tone plus a random offset per line reaches
    ``threshold``.
    """
    height, width = rank.shape
    angle = math.radians(angle_deg)
    rows, cols = np.mgrid[0:height, 0:width].astype(np.float64)
    field = rows * math.cos(angle) - cols * math.sin(angle) + relief
    paths = []
    level = float(field.min()) + 0.37 * spacing_px
    while level < field.max():
        for contour in measure.find_contours(  # type: ignore[no-untyped-call]
            field, level, mask=allowed
        ):
            if len(contour) < 2:
                continue
            points = _resample(np.asarray(contour, dtype=np.float64), 0.5)
            tone = ndimage.map_coordinates(rank, points.T, order=1, mode="nearest")
            on = tone + rng.uniform(-jitter, jitter) >= threshold
            edges = np.flatnonzero(np.diff(np.r_[0, on.astype(np.int8), 0]))
            for start, stop in zip(edges[::2], edges[1::2], strict=True):
                piece = points[start:stop]
                if len(piece) > 1 and float(np.hypot(*np.diff(piece, axis=0).T).sum()) >= min_px:
                    paths.append(piece)
        level += spacing_px
    return paths


def _relief(
    settings: PenAndInkSettings, subject: NDArray[np.bool_], grid: float
) -> NDArray[np.float64]:
    """Sideways line shift in grid pixels from the depth map (0 without one).

    The depth is stretched over the subject only, so the lines bow over the
    subject's own forms, not over the depth step to the background.
    """
    shape = subject.shape
    if not settings.depth or settings.bulge <= 0.0:
        return np.zeros(shape)
    from penpath.core.image.depth import load_depth

    depth = load_depth(settings.depth, (shape[1], shape[0]))
    low, high = np.percentile(depth[subject], [5.0, 95.0])
    depth = np.clip((depth - low) / max(high - low, 1e-6), 0.0, 1.0)
    if settings.depth_blur > 0.0:
        depth = ndimage.gaussian_filter(depth, settings.depth_blur * grid)
    return np.asarray(settings.bulge * grid * depth, dtype=np.float64)


def silhouette_paths(subject: NDArray[np.bool_], grid: float) -> list[NDArray[np.float64]]:
    """Smoothed outlines of the subject, (row, col) paths of at least 10 mm."""
    soft = ndimage.gaussian_filter(subject.astype(np.float64), 0.25 * grid)
    return [  # outlines stay open at the image border: no line along the edge
        np.asarray(contour, dtype=np.float64)
        for contour in measure.find_contours(soft, 0.5)  # type: ignore[no-untyped-call]
        if float(np.hypot(*np.diff(contour, axis=0).T).sum()) >= 10.0 * grid
    ]


def pen_and_ink_strokes(
    image: Image.Image,
    settings: PenAndInkSettings,
    pixels_per_mm: float,
    pen_width_mm: float,
) -> list[LineString]:
    """Draw engraving-style cross-hatching from a photo.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image (any mode; a white or cut-out background stays paper).
    settings : PenAndInkSettings
        Algorithm configuration, in millimetres on paper.
    pixels_per_mm : float
        Working-image pixels per paper millimetre. Must be positive.
    pen_width_mm : float
        Pen tip width in millimetres. Must be positive.

    Returns
    -------
    list[LineString]
        Strokes in working-image pixel coordinates (origin top-left), family by
        family from light to dark.

    Raises
    ------
    ValueError
        If ``pixels_per_mm`` or ``pen_width_mm`` is not a positive number.
    """
    check_scale(pixels_per_mm, pen_width_mm)
    from PIL import Image as PILImage

    upscale = max(1.0, settings.grid / pixels_per_mm)
    grid = pixels_per_mm * upscale
    width, height = (max(2, round(side * upscale)) for side in image.size)
    fine = image.convert("L").resize((width, height), PILImage.Resampling.BICUBIC)
    darkness = darkness_map(fine)
    subject = subject_of(darkness)
    if not subject.any():
        return []
    smooth = guided_smooth(darkness, radius=max(1, round(0.6 * grid)), eps=0.004)
    if settings.tone_blur > 0.0:
        smooth = ndimage.gaussian_filter(smooth, settings.tone_blur * grid)
    rank = tone_rank(smooth, subject)
    # Where line ends may fall: the rank smoothed inside the subject only, so the
    # white background does not lighten the subject's dark edges.
    weight = ndimage.gaussian_filter(subject.astype(np.float64), 0.8 * grid)
    calm = ndimage.gaussian_filter(rank * subject, 0.8 * grid) / np.maximum(weight, 1e-6)
    reach = round(2.0 * grid) if settings.jitter > 0.0 else round(0.6 * grid)
    regions = family_regions(
        rank, subject, settings.shares, round(settings.island * grid**2), reach
    )
    relief = _relief(settings, subject, grid)
    rng = random.Random(settings.seed or 0)

    strokes: list[LineString] = []
    for region, share, angle, gap in zip(
        regions, settings.shares, settings.angles, settings.spacing, strict=True
    ):
        paths = hatch_family(
            region,
            calm,
            1.0 - share,
            relief,
            angle,
            max(gap, pen_width_mm) * grid,
            settings.jitter,
            settings.min_length * grid,
            rng,
        )
        strokes.extend(_to_line(path, upscale) for path in paths)
    if settings.silhouette and not subject.all():
        strokes += [_to_line(path, upscale) for path in silhouette_paths(subject, grid)]
    return [line for line in strokes if not line.is_empty and line.length > 0.0]


def _to_line(path: NDArray[np.float64], upscale: float) -> LineString:
    """Convert a (row, col) grid path to a simplified line in working-image (x, y) pixels."""
    clipped = np.clip(path, 0.0, None)
    line = LineString(clipped[:, ::-1] / upscale).simplify(0.3 / upscale)
    return line if isinstance(line, LineString) else LineString()


__all__ = ["PenAndInkSettings", "pen_and_ink_strokes"]
