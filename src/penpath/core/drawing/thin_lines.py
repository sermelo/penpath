"""Thin straight structures inside picture elements: window frames, mullions, glazing bars.

A window seen in a photo is a grid of bars a pixel or two wide, lighter or
darker than the glass between them. Segmentation at a few square millimetres
merges them into the panes, and a per-pixel line detector on such thin,
low-contrast bars is broken and noisy. Bars are straight and run across the
whole window, though, so their evidence adds up along their length (#278):

1. A grey top-hat with a disk of half the largest bar width (``width``) gives
   the response of structures narrower than it, lighter or darker than their
   surroundings.
2. Openings with a straight line of ``_STRONG_MM`` at a few angles keep only
   long straight runs. Inside each element the two angles (at least 45
   degrees apart) with the most of those runs are its grid directions.
3. Across each direction (refined to the degree) the top-hat is averaged
   along every line through the element. Peaks of that profile over its local
   median, well covered along their length, are the bars.
4. Each bar is kept only where its response along the line is there, with
   short gaps bridged, so a peak does not draw a line through blank wall.

Everything here works on the regions grid; widths and lengths are in grid
pixels after the caller's millimetre conversion.
"""

from __future__ import annotations

import math
import operator
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage, signal  # type: ignore[import-untyped]
from skimage import draw, morphology

_ANGLES = 12
"""Directions tried for the long straight runs (every 15 degrees)."""
_STRONG_MM = 6.0
"""Length of the straight run that sets an element's grid directions."""
_STRONG = 0.08
"""Top-hat response a straight run needs to count for the directions."""
_MIN_RUNS = 3
"""Least number of strong runs (in run lengths) for an element to have a direction."""
_MIN_TURN_DEG = 45
"""Least angle between an element's two bar directions."""
_COARSE_DEG = 3
"""Step of the first search for the second bar direction."""
_MIN_BARS = 3
"""Bars an element needs in each of its two directions to count as a grid."""
_SPAN = 0.4
"""A direction's bars must be, at the median, this share of the element's longest chord."""
_ASPECT = 4.0
"""Elements longer than this many times their width are skipped (bands, not windows)."""
_MIN_ELEMENT_MM2 = 80.0
"""Smallest element searched for bars, in square millimetres."""
_MIN_CHORD_MM = 6.0
"""Shortest line through the element a bar can lie on."""
_BASE_MM = 3.0
"""Window of the running median the profile peaks are measured over."""
_BAR_GAP_MM = 1.5
"""Least distance between two bars of one direction."""
_COVER = 0.4
"""Share of a bar's line where the response is at least half the contrast."""
_REFINE_DEG = 7
"""Degrees searched either side of the strongest run direction, one at a time."""
_RUN_BLUR_MM = 1.0
"""Smoothing of the response along a bar before its runs are cut."""
_RUN_BRIDGE_MM = 1.5
"""Longest gap bridged along a bar."""
_RUN_MIN_MM = 2.0
"""Shortest piece of bar kept."""


@dataclass(frozen=True)
class ThinLine:
    """One straight piece of a bar, in grid (x, y) coordinates."""

    start: tuple[float, float]
    end: tuple[float, float]
    light: bool
    """Lighter than its surroundings (left as paper) rather than darker (drawn)."""


def _line_footprint(length: int, angle: float) -> NDArray[np.bool_]:
    half = (length - 1) / 2.0
    dx, dy = math.cos(angle) * half, math.sin(angle) * half
    size = math.ceil(max(abs(dx), abs(dy)))
    footprint = np.zeros((2 * size + 1, 2 * size + 1), dtype=bool)
    rows, cols = draw.line(  # type: ignore[no-untyped-call]
        round(size - dy), round(size - dx), round(size + dy), round(size + dx)
    )
    footprint[rows, cols] = True
    return footprint


def _profile_peaks(
    xs: NDArray[np.float64],
    ys: NDArray[np.float64],
    response: NDArray[np.float64],
    angle: float,
    contrast: float,
    grid: float,
) -> tuple[list[float], float]:
    """Across-line offsets of the bars at ``angle`` (degrees) and their summed strength."""
    theta = math.radians(angle)
    across = -xs * math.sin(theta) + ys * math.cos(theta)
    low = float(across.min())
    bins = np.rint(across - low).astype(np.intp)
    count = np.bincount(bins)
    total = np.bincount(bins, weights=response)
    hits = np.bincount(bins, weights=(response > contrast / 2.0).astype(np.float64))
    long_enough = count >= _MIN_CHORD_MM * grid
    safe = np.maximum(count, 1)
    profile = np.where(long_enough, total / safe, 0.0)
    cover = np.where(long_enough, hits / safe, 0.0)
    if profile.size < 3:
        return [], 0.0
    detrended = profile - ndimage.median_filter(profile, size=max(3, round(_BASE_MM * grid)))
    peaks, _ = signal.find_peaks(
        detrended, height=contrast, distance=max(1, round(_BAR_GAP_MM * grid))
    )
    kept = [int(p) for p in peaks if cover[p] >= _COVER]
    return [p + low for p in kept], float(detrended[kept].sum()) if kept else 0.0


def _bar_runs(
    xs: NDArray[np.float64],
    ys: NDArray[np.float64],
    light: NDArray[np.float64],
    dark: NDArray[np.float64],
    angle: float,
    offset: float,
    contrast: float,
    grid: float,
) -> list[ThinLine]:
    """Pieces of the bar at ``offset`` where its response is there."""
    theta = math.radians(angle)
    dx, dy = math.cos(theta), math.sin(theta)
    across = -xs * dy + ys * dx
    on = np.abs(across - offset) < 0.6
    if not on.any():
        return []
    bx, by = xs[on], ys[on]
    along = bx * dx + by * dy
    first = float(along.min())
    bins = np.rint(along - first).astype(np.intp)
    count = np.bincount(bins)
    rows, cols = by.astype(np.intp), bx.astype(np.intp)
    bright = np.bincount(bins, weights=light[rows, cols])
    shade = np.bincount(bins, weights=dark[rows, cols])
    present = count > 0
    strength = np.where(present, np.maximum(bright, shade) / np.maximum(count, 1), 0.0)
    strength = ndimage.uniform_filter1d(strength, max(1, round(_RUN_BLUR_MM * grid)))
    on_bar = present & (strength >= contrast / 2.0)
    on_bar = (
        ndimage.binary_closing(
            on_bar, structure=np.ones(max(1, round(_RUN_BRIDGE_MM * grid)) + 1, dtype=bool)
        )
        & present
    )
    labels, _ = ndimage.label(on_bar)
    pieces: list[ThinLine] = []
    for run in ndimage.find_objects(labels):
        if run is None:
            continue
        start, stop = run[0].start, run[0].stop - 1
        if stop - start < _RUN_MIN_MM * grid:
            continue
        is_light = bool(bright[start : stop + 1].sum() >= shade[start : stop + 1].sum())
        ends = [
            (
                (first + t) * dx - offset * dy,
                (first + t) * dy + offset * dx,
            )
            for t in (start, stop)
        ]
        pieces.append(ThinLine(ends[0], ends[1], is_light))
    return pieces


@dataclass(frozen=True)
class _Maps:
    """Top-hat maps of the picture and the response at an element's pixels."""

    light: NDArray[np.float64]
    dark: NDArray[np.float64]
    values: NDArray[np.float64]


def _element_grid(
    xs: NDArray[np.float64],
    ys: NDArray[np.float64],
    maps: _Maps,
    strongest: int,
    contrast: float,
    grid: float,
) -> tuple[list[float], list[ThinLine]]:
    """Find the element's two bar directions and their bars (fewer when it is no grid).

    The first direction is refined around the angle bin with the most strong
    runs (``strongest``); the second is the best profile at least
    ``_MIN_TURN_DEG`` away. A direction counts when it has ``_MIN_BARS`` bars
    whose median length is ``_SPAN`` of the element's longest chord.
    """

    def peaks_at(angle: float) -> tuple[float, list[float], float]:
        offsets, score = _profile_peaks(xs, ys, maps.values, angle % 180.0, contrast, grid)
        return angle % 180.0, offsets, score

    by_score = operator.itemgetter(2)
    base = 180.0 * strongest / _ANGLES
    first = max(
        (peaks_at(base + step) for step in range(-_REFINE_DEG, _REFINE_DEG + 1)), key=by_score
    )
    coarse = [
        peaks_at(first[0] + turn) for turn in range(_MIN_TURN_DEG, 181 - _MIN_TURN_DEG, _COARSE_DEG)
    ]
    rough = max(coarse, key=by_score)[0]
    second = max(
        (peaks_at(rough + step) for step in range(1 - _COARSE_DEG, _COARSE_DEG)), key=by_score
    )
    bar_angles: list[float] = []
    element_bars: list[ThinLine] = []
    for angle, offsets, _ in (first, second):
        bars = [
            pieces
            for offset in offsets
            if (pieces := _bar_runs(xs, ys, maps.light, maps.dark, angle, offset, contrast, grid))
        ]
        chord = _longest_chord(xs, ys, angle)
        if (
            len(bars) < _MIN_BARS
            or float(np.median([_length(pieces) for pieces in bars])) < _SPAN * chord
        ):
            break
        element_bars += [piece for pieces in bars for piece in pieces]
        bar_angles.append(angle)
    return bar_angles, element_bars


def find_thin_lines(
    grey: NDArray[np.float64],
    elements: NDArray[np.intp],
    width: float,
    contrast: float,
    grid: float,
) -> tuple[list[ThinLine], dict[int, float]]:
    """Straight bars narrower than ``width`` (grid pixels) inside each element.

    Returns the bars and, for every element that has some, the angle (degrees,
    0 = along x, y down) its panes are best hatched at: between its two bar
    directions, or 45 degrees off its only one, so the hatch never runs along
    a bar and hides it.

    Parameters
    ----------
    grey : ndarray
        Brightness 0 - 1 on the grid.
    elements : ndarray
        Element label map of the same shape (labels 0 upward).
    width : float
        Widest bar, in grid pixels (> 0).
    contrast : float
        How much lighter or darker than its surroundings a bar is on average
        along its line (top-hat units, 0 - 1).
    grid : float
        Grid pixels per millimetre.
    """
    smooth = ndimage.gaussian_filter(grey, 0.1 * grid)
    disk = morphology.disk(max(1, round(width / 2.0)))  # type: ignore[no-untyped-call]
    light = smooth - ndimage.grey_opening(smooth, footprint=disk)
    dark = ndimage.grey_closing(smooth, footprint=disk) - smooth
    response = np.maximum(light, dark)
    run = max(3, round(_STRONG_MM * grid))
    strong = np.stack(
        [
            ndimage.grey_opening(response, footprint=_line_footprint(run, math.pi * k / _ANGLES))
            > _STRONG
            for k in range(_ANGLES)
        ]
    )
    found: list[ThinLine] = []
    pane_angles: dict[int, float] = {}
    boxes = ndimage.find_objects(elements + 1)
    sizes = np.bincount(elements.ravel(), minlength=len(boxes))
    claimed = np.zeros(elements.shape, dtype=bool)
    # Smallest first: an element's holes are filled (the panes of a window
    # whose bars are an element of their own), so a wall holding the window
    # would find the same bars again; the window claims them first.
    for label in np.argsort(sizes, kind="stable").tolist():
        box = boxes[label]
        if box is None:
            continue
        mask = ndimage.binary_fill_holes(elements[box] == label) & ~claimed[box]
        if mask.sum() < _MIN_ELEMENT_MM2 * grid * grid:
            continue
        counts = strong[:, box[0], box[1]][:, mask].sum(axis=1)
        if counts.max() < _MIN_RUNS * run:
            continue
        rows, cols = np.nonzero(mask)
        xs = cols.astype(np.float64) + float(box[1].start or 0)
        ys = rows.astype(np.float64) + float(box[0].start or 0)
        spread = np.linalg.eigvalsh(np.cov(np.stack([xs, ys])))
        if spread[1] > _ASPECT**2 * max(float(spread[0]), 1e-9):
            continue  # a long band (cornice, string course), not a window
        maps = _Maps(light, dark, response[box][mask])
        bar_angles, element_bars = _element_grid(xs, ys, maps, int(counts.argmax()), contrast, grid)
        if len(bar_angles) == 2:
            found += element_bars
            pane_angles[label] = pane_angle(bar_angles)
            claimed[box] |= mask
    return found, pane_angles


def _longest_chord(xs: NDArray[np.float64], ys: NDArray[np.float64], angle: float) -> float:
    """Most pixels on one line at ``angle`` through the element."""
    theta = math.radians(angle)
    across = -xs * math.sin(theta) + ys * math.cos(theta)
    return float(np.bincount(np.rint(across - across.min()).astype(np.intp)).max())


def _length(pieces: list[ThinLine]) -> float:
    return sum(math.dist(piece.start, piece.end) for piece in pieces)


def pane_angle(bar_angles: list[float]) -> float:
    """Hatch angle between two bar directions, or 45 degrees off a single one."""
    first = bar_angles[0] % 180.0
    if len(bar_angles) < 2:
        return (first + 45.0) % 180.0
    gap = (bar_angles[1] - first) % 180.0
    return (first + gap / 2.0) % 180.0


def carve_mask(
    lines: list[ThinLine], shape: tuple[int, int], half_width: float
) -> NDArray[np.bool_]:
    """Pixels within ``half_width`` grid pixels of any line: kept free of hatch."""
    carved = np.zeros(shape, dtype=bool)
    if not lines:
        return carved
    height, width = shape
    for line in lines:
        (x0, y0), (x1, y1) = line.start, line.end
        rows, cols = draw.line(  # type: ignore[no-untyped-call]
            round(min(max(y0, 0), height - 1)),
            round(min(max(x0, 0), width - 1)),
            round(min(max(y1, 0), height - 1)),
            round(min(max(x1, 0), width - 1)),
        )
        carved[rows, cols] = True
    distance = ndimage.distance_transform_edt(~carved)
    return np.asarray(distance <= half_width, dtype=bool)


__all__ = ["ThinLine", "carve_mask", "find_thin_lines", "pane_angle"]
