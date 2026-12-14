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
   long straight runs; inside each candidate the angle with the most of them
   is its first grid direction.
3. Across each direction (refined to the degree) the top-hat is averaged
   along every line through the candidate. Peaks of that profile over its
   local median, well covered along their length, are the bars. The second
   direction is the first of the best profiles at least ``_MIN_TURN_DEG``
   away whose bars pass.
4. Each bar is kept only where its response along the line is there, with
   short gaps bridged, so a peak does not draw a line through blank wall.

The candidates are the elements and, first, groups of elements: colour
segmentation cuts a window into light and dark panes, none of which holds
the grid, but the window is a hole in its wall. With the photo's chroma the
wall's own stone (an arch ring, a sill) is taken out of a group, and a window
found grows over neighbouring pixels of its glass's chroma that segmentation
gave to the wall. The window's area is its frame (drawn by ``regions``).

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
_MIN_TURN_DEG = 60
"""Least angle between an element's two bar directions."""
_COARSE_DEG = 3
"""Step of the first search for the second bar direction."""
_SECOND_TRIES = 4
"""Best profiles tried, in turn, as the second bar direction."""
_MIN_BARS = 3
"""Bars an element needs in each of its two directions to count as a grid."""
_MIN_BARS_LONG = 4
"""Bars a grid needs in at least one of its two directions."""
_SPAN = 0.4
"""A direction's bars must be, at the median, this share of the element's longest chord."""
_ASPECT = 4.0
"""Elements longer than this many times their width are skipped (bands, not windows)."""
_GROUP_MM2 = (1500.0, 400.0)
"""Element sizes (square millimetres) whose enclosed holes are searched as windows."""
_WALL_CHROMA = 8.0
"""Lab chroma (a, b) distance under which an element of a hole is the wall's own stone."""
_GROW_MM = 6.0
"""How far a window may grow over pixels of its own chroma."""
_GROW_BAR_MM = 2.0
"""How far past its outermost bars a window may grow sideways or below (#302).

Above the bars it may reach ``_GROW_MM`` instead: that is up in the picture (toward
smaller grid y), which assumes an upright photo whose arches point up; on a tilted
or rotated picture the long reach is on that side whatever it shows.
"""
_SPUR_MM = 1.5
"""Radius of the opening that takes thin spurs (a pipe, a gap) off a window's area."""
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
_DARK_BRIGHTNESS = 0.55
"""Candidate mean brightness at which ``thin_contrast`` stops being discounted (#302)."""
_DARK_MIN_FACTOR = 0.45
"""Smallest discount on the contrast for a dark candidate (#302)."""
_MIN_BAR_MM = 8.0
"""Shortest median bar length a direction needs to count as a window (#302)."""
_PIECE_SPAN = 0.15
"""Median piece of a bar must span at least this share of the longest chord (#302)."""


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
    """Top-hat maps of the picture and the settings the bar search runs with."""

    light: NDArray[np.float64]
    dark: NDArray[np.float64]
    response: NDArray[np.float64]
    strong: NDArray[np.bool_]
    """Long straight runs at each of ``_ANGLES`` directions."""
    run: int
    contrast: float
    grid: float
    grey: NDArray[np.float64]
    """Smoothed grey of the picture, for a candidate's mean brightness."""


def _element_grid(
    xs: NDArray[np.float64],
    ys: NDArray[np.float64],
    maps: _Maps,
    values: NDArray[np.float64],
    strongest: int,
    contrast: float,
) -> tuple[list[float], list[ThinLine]]:
    """Find the element's two bar directions and their bars (fewer when it is no grid).

    The first direction is refined around the angle bin with the most strong
    runs (``strongest``). The second is searched at least ``_MIN_TURN_DEG``
    away: the ``_SECOND_TRIES`` best profiles there (local maxima, refined to
    the degree) are tried in turn and the first whose bars pass is kept, so a
    checkerboard of light and dark panes, whose diagonal profile can beat the
    bars, does not hide them. A direction counts when it has ``_MIN_BARS``
    bars whose median length is ``_SPAN`` of the element's longest chord, and
    one of the two needs ``_MIN_BARS_LONG`` (a badge or a sign with a few
    crossing strokes is no window).
    """
    grid = maps.grid

    def peaks_at(angle: float) -> tuple[float, list[float], float]:
        offsets, score = _profile_peaks(xs, ys, values, angle % 180.0, contrast, grid)
        return angle % 180.0, offsets, score

    def bars_at(angle: float, offsets: list[float]) -> tuple[int, list[ThinLine]] | None:
        bars = [
            pieces
            for offset in offsets
            if (pieces := _bar_runs(xs, ys, maps.light, maps.dark, angle, offset, contrast, grid))
        ]
        chord = _longest_chord(xs, ys, angle)
        if (
            len(bars) < _MIN_BARS
            or float(np.median([_length(pieces) for pieces in bars]))
            < max(_SPAN * chord, _MIN_BAR_MM * grid)
            or float(np.median([_length([piece]) for pieces in bars for piece in pieces]))
            < _PIECE_SPAN * chord
        ):
            return None
        return len(bars), [piece for pieces in bars for piece in pieces]

    by_score = operator.itemgetter(2)
    base = 180.0 * strongest / _ANGLES
    first = max(
        (peaks_at(base + step) for step in range(-_REFINE_DEG, _REFINE_DEG + 1)), key=by_score
    )
    first_bars = bars_at(first[0], first[1])
    if first_bars is None:
        return [], []
    coarse = [
        peaks_at(first[0] + turn) for turn in range(_MIN_TURN_DEG, 181 - _MIN_TURN_DEG, _COARSE_DEG)
    ]
    scores = [score for _, _, score in coarse]
    maxima = [
        index
        for index, score in enumerate(scores)
        if score > 0.0
        and score >= (scores[index - 1] if index > 0 else 0.0)
        and score >= (scores[index + 1] if index + 1 < len(scores) else 0.0)
    ]
    maxima.sort(key=lambda index: -scores[index])
    for index in maxima[:_SECOND_TRIES]:
        rough = coarse[index][0]
        angle, offsets, _ = max(
            (peaks_at(rough + step) for step in range(1 - _COARSE_DEG, _COARSE_DEG)),
            key=by_score,
        )
        second_bars = bars_at(angle, offsets)
        if second_bars is not None and max(first_bars[0], second_bars[0]) >= _MIN_BARS_LONG:
            return [first[0], angle], first_bars[1] + second_bars[1]
    return [first[0]], first_bars[1]


@dataclass(frozen=True)
class Window:
    """A grid of bars: where its glass is and the angle its panes are hatched at."""

    mask: NDArray[np.bool_]
    """Pixels of the window on the grid (the element or group, holes filled)."""
    angle: float
    """Pane hatch angle in degrees (0 = along x, y down), between the bar directions."""


_Box = tuple[slice, slice]


def _groups(
    elements: NDArray[np.intp],
    sizes: NDArray[np.intp],
    group_px: float,
    chroma: NDArray[np.float64] | None,
) -> list[tuple[_Box, NDArray[np.bool_]]]:
    """Holes of the union of the elements of at least ``group_px`` pixels (walls).

    The image border counts as wall. With ``chroma`` (each element's mean
    Lab a, b), the elements of a hole that match the chroma of a wall round
    it within ``_WALL_CHROMA`` are left out: they are the wall's own stone (an
    arch ring, a sill, a frame) in another light, not the window. What stays
    is split into its connected pieces.
    """
    wall_labels = np.flatnonzero(sizes >= group_px)
    walls = np.isin(elements, wall_labels)
    if not walls.any():
        return []
    closed = np.pad(walls, 1, constant_values=True)
    holes = (ndimage.binary_fill_holes(closed) & ~closed)[1:-1, 1:-1]
    groups, _ = ndimage.label(holes)
    found: list[tuple[_Box, NDArray[np.bool_]]] = []
    height, width = elements.shape
    for label, box in enumerate(ndimage.find_objects(groups), start=1):
        if box is None:
            continue
        # One pixel more on each side, to see the walls round the hole.
        outer = (
            slice(max(0, box[0].start - 1), min(height, box[0].stop + 1)),
            slice(max(0, box[1].start - 1), min(width, box[1].stop + 1)),
        )
        hole = groups[outer] == label
        if chroma is not None:
            labels = elements[outer]
            ring = ndimage.binary_dilation(hole) & ~hole
            round_it = np.unique(labels[ring & np.isin(labels, wall_labels)])
            inside = np.unique(labels[hole])
            if round_it.size and inside.size:
                gaps = np.linalg.norm(
                    chroma[inside][:, None, :] - chroma[round_it][None, :, :], axis=2
                ).min(axis=1)
                hole &= np.isin(labels, inside[gaps >= _WALL_CHROMA])
        pieces, _ = ndimage.label(ndimage.binary_fill_holes(hole))
        for piece, piece_box in enumerate(ndimage.find_objects(pieces), start=1):
            if piece_box is None:
                continue
            mask = pieces[piece_box] == piece
            full = (
                slice(outer[0].start + piece_box[0].start, outer[0].start + piece_box[0].stop),
                slice(outer[1].start + piece_box[1].start, outer[1].start + piece_box[1].stop),
            )
            found.append((full, mask))
    return found


def _candidates(
    elements: NDArray[np.intp], grid: float, chroma: NDArray[np.float64] | None
) -> list[tuple[_Box, NDArray[np.bool_]]]:
    """Masks a window may fill: groups of elements enclosed by larger ones, then each element.

    Segmentation by colour often cuts a window into several elements (light
    and dark panes, the bars, a reflection), none of which holds the whole
    grid. A window is enclosed by its wall, though: the holes of the elements
    of at least ``_GROUP_MM2`` (each size in turn, see ``_groups``) are tried
    first, larger sizes first, then the elements themselves (holes filled),
    each level smallest first. Each mask comes with its bounding box and is
    cut to it.
    """
    smallest = _MIN_ELEMENT_MM2 * grid * grid
    sizes = np.bincount(elements.ravel())
    masks: list[tuple[_Box, NDArray[np.bool_]]] = []
    for group_mm2 in _GROUP_MM2:
        level = [
            candidate
            for candidate in _groups(elements, sizes, group_mm2 * grid * grid, chroma)
            if candidate[1].sum() >= smallest
        ]
        masks += sorted(level, key=lambda candidate: int(candidate[1].sum()))
    level = [
        (box, ndimage.binary_fill_holes(elements[box] == label))
        for label, box in enumerate(ndimage.find_objects(elements + 1))
        if box is not None and sizes[label] >= smallest
    ]
    return masks + sorted(level, key=lambda candidate: int(candidate[1].sum()))


def _without_spurs(mask: NDArray[np.bool_], grid: float) -> NDArray[np.bool_]:
    """Return the largest piece of ``mask`` after an opening of ``_SPUR_MM`` (a pipe, a sill)."""
    radius = max(1, round(_SPUR_MM * grid))
    opened = ndimage.binary_opening(
        np.pad(mask, radius),
        structure=morphology.disk(radius),  # type: ignore[no-untyped-call]
    )[radius:-radius, radius:-radius]
    pieces, count = ndimage.label(opened)
    if count == 0:
        return mask
    return np.asarray(pieces == 1 + int(np.argmax(np.bincount(pieces.ravel())[1:])), dtype=bool)


def find_thin_lines(
    grey: NDArray[np.float64],
    elements: NDArray[np.intp],
    width: float,
    contrast: float,
    grid: float,
    ab: NDArray[np.float64] | None = None,
) -> tuple[list[ThinLine], list[Window]]:
    """Straight bars narrower than ``width`` (grid pixels) inside each window.

    The windows are searched among the elements and the groups of elements
    enclosed by larger ones (see ``_candidates``), smallest first. Returns the
    bars and the windows found, each with the angle its panes are best hatched
    at: between its two bar directions, so the hatch never runs along a bar
    and hides it.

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
    ab : ndarray, optional
        Lab chroma (a, b) of a colour photo on the grid, shape (rows, cols,
        2): elements of a group with the chroma of the wall round them are
        not taken for the window, and a window grows over neighbouring
        pixels of its own chroma. None for a grey picture.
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
    maps = _Maps(light, dark, response, strong, run, contrast, grid, smooth)
    chroma = None
    if ab is not None:
        sizes = np.maximum(np.bincount(elements.ravel()), 1)
        chroma = np.stack(
            [np.bincount(elements.ravel(), weights=ab[..., k].ravel()) / sizes for k in (0, 1)],
            axis=1,
        )
    found: list[ThinLine] = []
    windows: list[Window] = []
    claimed = np.zeros(elements.shape, dtype=bool)
    # A window claims its pixels, so the element or group around it (a wall
    # holding the window, holes filled) does not find the same bars again.
    for box, candidate in _candidates(elements, grid, chroma):
        mask = candidate & ~claimed[box]
        grid_found = _grid_in(box, mask, maps)
        if grid_found is None:
            continue
        area = box
        if ab is not None:
            area, mask, grid_found = _grow(box, mask, grid_found, ab, claimed, maps)
        bar_angles, element_bars = grid_found
        found += element_bars
        claimed[area] |= mask
        window = np.zeros(elements.shape, dtype=bool)
        window[area] = _without_spurs(mask, grid)
        windows.append(Window(window, pane_angle(bar_angles)))
    return found, windows


def _grid_in(
    box: _Box, mask: NDArray[np.bool_], maps: _Maps
) -> tuple[list[float], list[ThinLine]] | None:
    """Return the bar directions and bars of the masked area if it is a window, else None."""
    grid = maps.grid
    if mask.sum() < _MIN_ELEMENT_MM2 * grid * grid:
        return None
    counts = maps.strong[:, box[0], box[1]][:, mask].sum(axis=1)
    if counts.max() < _MIN_RUNS * maps.run:
        return None
    rows, cols = np.nonzero(mask)
    xs = cols.astype(np.float64) + float(box[1].start or 0)
    ys = rows.astype(np.float64) + float(box[0].start or 0)
    spread = np.linalg.eigvalsh(np.cov(np.stack([xs, ys])))
    if spread[1] > _ASPECT**2 * max(float(spread[0]), 1e-9):
        return None  # a long band (cornice, string course), not a window
    brightness = float(maps.grey[box][mask].mean()) if mask.any() else 1.0
    effective = maps.contrast * min(1.0, max(_DARK_MIN_FACTOR, brightness / _DARK_BRIGHTNESS))
    bar_angles, bars = _element_grid(
        xs, ys, maps, maps.response[box][mask], int(counts.argmax()), effective
    )
    return (bar_angles, bars) if len(bar_angles) == 2 else None


def _grow(
    box: _Box,
    mask: NDArray[np.bool_],
    grid_found: tuple[list[float], list[ThinLine]],
    ab: NDArray[np.float64],
    claimed: NDArray[np.bool_],
    maps: _Maps,
) -> tuple[_Box, NDArray[np.bool_], tuple[list[float], list[ThinLine]]]:
    """Grow a window over the glass the segmentation gave to its wall.

    Light panes can match the wall's lightness and end up in the wall's
    element. Within ``_GROW_MM`` of the window, the pixels (connected to it)
    whose chroma is nearer the window's than the wall's round it are taken
    too, and the bars are searched again over the grown area. When that
    finds no grid (faint bars over light panes) the bars found before stay.
    """
    height, width = claimed.shape
    reach = max(1, round(_GROW_MM * maps.grid))
    outer = (
        slice(max(0, int(box[0].start or 0) - reach), min(height, int(box[0].stop) + reach)),
        slice(max(0, int(box[1].start or 0) - reach), min(width, int(box[1].stop) + reach)),
    )
    seed = np.zeros((outer[0].stop - outer[0].start, outer[1].stop - outer[1].start), dtype=bool)
    seed[
        box[0].start - outer[0].start : box[0].stop - outer[0].start,
        box[1].start - outer[1].start : box[1].stop - outer[1].start,
    ] = mask
    near = ndimage.binary_dilation(seed, iterations=reach) & ~claimed[outer]
    ring = ndimage.binary_dilation(seed, iterations=2 * reach) & ~near
    colours = ab[outer]
    glass = np.median(colours[seed], axis=0)
    wall = np.median(colours[ring], axis=0) if ring.any() else None
    if wall is None or float(np.linalg.norm(glass - wall)) < _WALL_CHROMA:
        return box, mask, grid_found
    closer = np.linalg.norm(colours - glass, axis=2) < np.linalg.norm(colours - wall, axis=2)
    filled = ndimage.binary_fill_holes(
        ndimage.binary_propagation(seed, mask=seed | (near & closer))
    )
    # A vent box or railing beside the window can share the glass's chroma and
    # be grown over; the bars found first span the glass, so growth may reach
    # only a little past them sideways and below (#302). Above the bars it may
    # reach the full growth distance: the vertical bars stop below the arch,
    # and clipping there flattened the arch tops. The seed itself is always
    # kept; the box limits only what grows.
    bars = grid_found[1]
    points = [point for bar in bars for point in (bar.start, bar.end)]
    side = round(_GROW_BAR_MM * maps.grid)
    reach_box = np.zeros(filled.shape, dtype=bool)
    top = max(0, int(min(y for _, y in points)) - reach - int(outer[0].start or 0))
    bottom = min(
        filled.shape[0], int(max(y for _, y in points)) + side + 1 - int(outer[0].start or 0)
    )
    left = max(0, int(min(x for x, _ in points)) - side - int(outer[1].start or 0))
    right = min(
        filled.shape[1], int(max(x for x, _ in points)) + side + 1 - int(outer[1].start or 0)
    )
    reach_box[top:bottom, left:right] = True
    grown = _without_spurs(seed | (filled & reach_box), maps.grid)
    if grown.sum() <= seed.sum():
        return box, mask, grid_found
    again = _grid_in(outer, grown, maps)
    return outer, grown, grid_found if again is None else again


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


__all__ = ["ThinLine", "Window", "carve_mask", "find_thin_lines", "pane_angle"]
