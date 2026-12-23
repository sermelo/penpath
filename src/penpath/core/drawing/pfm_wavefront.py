"""Wavefront PFM: lines that sweep over the page and slow down where it is dark.

A front starts at one edge of the page (or at a point) and travels across the
image. Dark areas slow it down. The strokes are its positions at equal time
steps, so they crowd together in the dark, open up in the light, and bend
round faces and shapes like water round a stone. The look is known among
plotter artists as a fast marching drawing.

The arrival time ``T`` solves the eikonal equation ``|grad T| = lines per
pixel``, here with the fast sweeping method (Zhao, 2005). The strokes are the
level lines of ``T``.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, Field
from shapely import LineString
from skimage.filters import gaussian
from skimage.measure import find_contours
from skimage.transform import resize

from penpath.core.cancel import check_cancelled
from penpath.core.drawing.common import check_scale, darkness_map

if TYPE_CHECKING:
    from PIL import Image

WavefrontStart = Literal["left", "right", "top", "bottom", "point"]

_PIXELS_PER_LINE = 3.0
"""Grid pixels between the closest two lines: fewer makes them jagged."""

_MAX_GRID_PIXELS = 3_000_000
"""Largest grid the front is solved on; bigger pages use a coarser one."""

_PEN_WIDTHS_APART = 1.25
"""Closest line spacing in pen widths when ``min_spacing`` is not set."""

_WHITE_DARKNESS = 0.03
"""Darkness below which ``skip_white`` takes the paper for white."""

_EDGE_ORDER: tuple[WavefrontStart, ...] = ("left", "top", "right", "bottom")
_SIMPLIFY_GRID_PX = 0.05
_MAX_SWEEP_ROUNDS = 12
_SWEEP_TOLERANCE = 0.01  # in lines: a hundredth of a line spacing


class WavefrontSettings(BaseModel):
    """Settings for the Wavefront PFM.

    Lengths are in millimetres on paper; the image scale is passed to
    :func:`wavefront_strokes`.

    Parameters
    ----------
    start : Literal["left", "right", "top", "bottom", "point"]
        Where the front starts. An edge gives straight lines along that edge,
        ``point`` gives rings round (``centre_x``, ``centre_y``). Default
        ``left``.
    centre_x : float
        Starting point as a fraction of the image width (0 - 1), only used
        with ``start="point"``. Default 0.5.
    centre_y : float
        Starting point as a fraction of the image height (0 - 1), only used
        with ``start="point"``. Default 0.5.
    line_spacing : float
        Distance between lines on white paper in millimetres (> 0).
        Default 2.4.
    min_spacing : float | None
        Distance between lines on black in millimetres (> 0). ``None``
        (default) takes 1.25 pen widths.
    tone_gamma : float
        Exponent applied to the darkness (> 0); above 1 keeps mid-tones
        lighter. Default 1.6.
    smooth : float
        Blur of the tones in millimetres (0 - 20). More gives calmer lines
        with less detail. Default 0.6.
    min_length : float
        Lines shorter than this are left out, in millimetres (>= 0).
        Default 2.0.
    skip_white : bool
        Lift the pen over white paper instead of drawing the widely spaced
        lines there. Default False.
    seed : int | None
        Accepted for symmetry with the other PFMs; the algorithm is
        deterministic. Default None.
    """

    start: WavefrontStart = "left"
    centre_x: float = Field(default=0.5, ge=0.0, le=1.0)
    centre_y: float = Field(default=0.5, ge=0.0, le=1.0)
    line_spacing: float = Field(default=2.4, gt=0.0)
    min_spacing: float | None = Field(default=None, gt=0.0)
    tone_gamma: float = Field(default=1.6, gt=0.0)
    smooth: float = Field(default=0.6, ge=0.0, le=20.0)
    min_length: float = Field(default=2.0, ge=0.0)
    skip_white: bool = False
    seed: int | None = None

    def model_post_init(self, __context: object) -> None:
        """Check the spacing range."""
        if self.min_spacing is not None and self.min_spacing > self.line_spacing:
            raise ValueError("min_spacing must be <= line_spacing")


def with_start_offset(settings: WavefrontSettings, steps: int) -> WavefrontSettings:
    """Return settings whose front starts ``steps`` edges further round the page.

    Used for the pens of a palette, so their lines cross instead of lying on
    top of each other. A ``point`` start is kept.
    """
    if settings.start == "point":
        return settings
    index = (_EDGE_ORDER.index(settings.start) + steps) % len(_EDGE_ORDER)
    return settings.model_copy(update={"start": _EDGE_ORDER[index]})


def _runs(points: NDArray[np.float64], keep: NDArray[np.bool_]) -> list[NDArray[np.float64]]:
    """Stretches of ``points`` where ``keep`` is set."""
    changes = np.flatnonzero(np.diff(np.concatenate(([False], keep, [False])).astype(np.int8)))
    return [
        points[start:end]
        for start, end in zip(changes[0::2].tolist(), changes[1::2].tolist(), strict=True)
        if end - start >= 2
    ]


def _cell_range(
    low: NDArray[np.float64], high: NDArray[np.float64]
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Range of values between each two neighbouring rows (or columns)."""
    return np.minimum(low[:-1], low[1:]), np.maximum(high[:-1], high[1:])


def _sweep_order(rows: int, cols: int) -> list[list[tuple[int, int, int]]]:
    """Diagonals of a bordered grid as ``(start, stop, step)``, for the four sweeps.

    The pixels of one diagonal do not depend on each other, so each diagonal is
    updated at once. The offsets are into the flattened ``(rows + 2, cols + 2)``
    array.
    """
    width = cols + 2
    falling, rising = [], []
    for diagonal in range(rows + cols - 1):
        first = max(0, diagonal - cols + 1)
        count = min(rows - 1, diagonal) - first + 1
        start = (first + 1) * width + (diagonal - first) + 1
        falling.append((start, start + (count - 1) * (width - 1) + 1, width - 1))
        mirrored = (first + 1) * width + cols - (diagonal - first)
        rising.append((mirrored, mirrored + (count - 1) * (width + 1) + 1, width + 1))
    return [falling, falling[::-1], rising, rising[::-1]]


def arrival_times(slowness: NDArray[np.float64], sources: NDArray[np.bool_]) -> NDArray[np.float64]:
    """Time at which a front that starts at ``sources`` reaches every pixel.

    Solves ``|grad T| = slowness`` by fast sweeping: first-order upwind updates
    in four alternating diagonal orders, repeated until no time changes by more
    than a hundredth of a unit.

    Parameters
    ----------
    slowness : NDArray[np.float64]
        Time to cross one pixel (> 0), shape ``(height, width)``.
    sources : NDArray[np.bool_]
        Pixels where the front starts, at time 0. At least one must be set.

    Returns
    -------
    NDArray[np.float64]
        Arrival times, same shape as ``slowness``.
    """
    rows, cols = slowness.shape
    width = cols + 2
    grid = np.full((rows + 2, width), np.inf)
    grid[1:-1, 1:-1][sources] = 0.0
    cost = np.pad(slowness, 1, mode="edge").ravel()
    times = grid.ravel()
    order = _sweep_order(rows, cols)
    for _ in range(_MAX_SWEEP_ROUNDS):
        check_cancelled()
        before = times.copy()
        for diagonals in order:
            for start, stop, step in diagonals:
                here = slice(start, stop, step)
                a = np.minimum(
                    times[start - 1 : stop - 1 : step], times[start + 1 : stop + 1 : step]
                )
                b = np.minimum(
                    times[start - width : stop - width : step],
                    times[start + width : stop + width : step],
                )
                f = cost[here]
                low = np.minimum(a, b)
                with np.errstate(invalid="ignore"):
                    gap = np.abs(a - b)  # nan where neither neighbour is reached yet
                    both = 0.5 * (a + b + np.sqrt(np.maximum(2.0 * f * f - gap * gap, 0.0)))
                    new = np.where(gap < f, both, low + f)
                times[here] = np.minimum(times[here], new)
        with np.errstate(invalid="ignore"):
            change = np.nanmax(before - times)
        if change < _SWEEP_TOLERANCE:
            break
    return np.asarray(times.reshape(rows + 2, width)[1:-1, 1:-1], dtype=np.float64)


def _source_pixels(shape: tuple[int, int], settings: WavefrontSettings) -> NDArray[np.bool_]:
    """Pixels where the front starts."""
    height, width = shape
    sources = np.zeros(shape, dtype=np.bool_)
    if settings.start == "left":
        sources[:, 0] = True
    elif settings.start == "right":
        sources[:, -1] = True
    elif settings.start == "top":
        sources[0, :] = True
    elif settings.start == "bottom":
        sources[-1, :] = True
    else:
        row = round(settings.centre_y * (height - 1))
        col = round(settings.centre_x * (width - 1))
        sources[row, col] = True
    return sources


def wavefront_strokes(
    image: Image.Image,
    settings: WavefrontSettings,
    pixels_per_mm: float,
    pen_width_mm: float,
) -> list[LineString]:
    """Draw the image as the positions of a front that slows down in the dark.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image (any mode, converted to greyscale).
    settings : WavefrontSettings
        Algorithm configuration, in millimetres on paper.
    pixels_per_mm : float
        Working-image pixels per paper millimetre. Must be positive.
    pen_width_mm : float
        Pen tip width in millimetres. Must be positive; sets the closest
        spacing unless ``min_spacing`` does.

    Returns
    -------
    list[LineString]
        The lines in the order the front draws them, in image pixel
        coordinates, inside the image. They never cross.

    Raises
    ------
    ValueError
        If ``pixels_per_mm`` or ``pen_width_mm`` is not a positive number.
    """
    check_scale(pixels_per_mm, pen_width_mm)
    darkness = darkness_map(image)
    height, width = darkness.shape
    if height < 2 or width < 2:
        return []

    closest = settings.min_spacing
    if closest is None:
        closest = min(_PEN_WIDTHS_APART * pen_width_mm, settings.line_spacing)

    # The lines are as close as a pixel of the working image, so solve the
    # front on a finer grid.
    scale = max(1.0, _PIXELS_PER_LINE / (closest * pixels_per_mm))
    scale = max(1.0, min(scale, math.sqrt(_MAX_GRID_PIXELS / (height * width))))
    shape = (round((height - 1) * scale) + 1, round((width - 1) * scale) + 1)
    if shape != darkness.shape:
        darkness = resize(darkness, shape, order=1, mode="edge", anti_aliasing=False)  # type: ignore[no-untyped-call]
    grid_per_mm = pixels_per_mm * scale
    if settings.smooth > 0.0:
        darkness = gaussian(  # type: ignore[no-untyped-call]
            darkness, sigma=settings.smooth * grid_per_mm, mode="nearest", preserve_range=True
        )
    level = np.clip(darkness, 0.0, 1.0) ** settings.tone_gamma

    # Ink per area is pen width / spacing, so lines per mm, not the spacing,
    # must follow the darkness.
    sparse, dense = 1.0 / settings.line_spacing, 1.0 / closest
    slowness = np.asarray((sparse + (dense - sparse) * level) / grid_per_mm, dtype=np.float64)
    times = arrival_times(slowness, _source_pixels(shape, settings))

    to_image = np.array([(width - 1) / (shape[1] - 1), (height - 1) / (shape[0] - 1)])
    shortest = settings.min_length * pixels_per_mm
    strokes: list[LineString] = []
    # Each line crosses only some rows and columns of cells (the squares between
    # four pixels): trace it in that window.
    row_low, row_high = _cell_range(times.min(axis=1), times.max(axis=1))
    col_low, col_high = _cell_range(times.min(axis=0), times.max(axis=0))
    for time in np.arange(0.5, float(times.max()), 1.0).tolist():
        check_cancelled()
        rows = np.flatnonzero((row_low <= time) & (row_high >= time))
        cols = np.flatnonzero((col_low <= time) & (col_high >= time))
        if rows.size == 0 or cols.size == 0:
            continue
        top, left = int(rows[0]), int(cols[0])
        window = times[top : int(rows[-1]) + 2, left : int(cols[-1]) + 2]
        for contour in find_contours(window, time):  # type: ignore[no-untyped-call]
            points = np.add(contour, (top, left))
            pieces = [points]
            if settings.skip_white:
                nearest = np.rint(points).astype(np.int64)
                pieces = _runs(points, darkness[nearest[:, 0], nearest[:, 1]] > _WHITE_DARKNESS)
            for piece in pieces:
                traced = LineString(piece[:, ::-1] * to_image)
                line = traced.simplify(_SIMPLIFY_GRID_PX / scale, preserve_topology=False)
                if isinstance(line, LineString) and line.length >= max(shortest, 1e-9):
                    strokes.append(line)
    return strokes


__all__ = ["WavefrontSettings", "arrival_times", "wavefront_strokes", "with_start_offset"]
