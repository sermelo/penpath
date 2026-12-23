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

A grid whose panes are as busy as its bars is brick or stone, not a window.
Windows with too few bars for a grid come from
:mod:`penpath.core.drawing.sash_windows` (#317).

Everything here works on the regions grid; widths and lengths are in grid
pixels after the caller's millimetre conversion.
"""

from __future__ import annotations

import math
import operator
from dataclasses import dataclass
from itertools import starmap

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage, signal, spatial  # type: ignore[import-untyped]
from shapely import MultiPoint
from skimage import draw, morphology, segmentation

from penpath.core.drawing.sash_windows import find_sash_windows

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
_RUN_DENSITY_MM = 3.0
"""Side of the square over which straight-run pixels are counted for a run candidate."""
_RUN_DENSITY = 0.2
"""Share of straight-run pixels in that square that makes it part of a run candidate."""
_RUN_CLOSE_MM = 1.0
"""Closing that joins the run pixels of one window across its panes."""
_RUN_OPEN_MM = 1.5
"""Opening that takes thin runs (a cornice line, a pipe) off a run candidate."""
_RUN_NECK_MM = 2.0
"""Run candidates are split where they narrow by this much (a railing joining two windows)."""
_RUN_BARS_LONG = 6
"""Bars a run candidate needs in one of its two directions (``_MIN_BARS_LONG`` for elements)."""
_RUN_BAR_GAP = 2.0
"""Median bar spacings past which a run window's outermost bar is no bar of it (a pipe)."""
_RUN_CLAIMED = 0.2
"""Run candidates with more than this share already in a window are skipped."""
_RUN_RING_MM = 3.0
"""A run candidate's surroundings: the ring from this far to twice as far round it."""
_RUN_WALL_GREY = 0.25
"""Largest median grey difference between a run candidate and its surroundings."""
_FLAT_CHROMA = 2.0
"""Lab chroma under which, at the 99th percentile, a colour photo is taken as grey."""
_PANE_BAR_MM = 0.8
"""Distance from a bar, and from the window's edge, at which its panes start (#317)."""
_PANE_BUSY = 0.035
"""Largest median top-hat response in calm panes: brick and stone are busier than glass."""
_DENSE_PANES = 0.4
"""Largest share of a window its panes may take for its grid to count as dense."""
_DENSE_PIECES = 11
"""Bar pieces a dense grid has at least; a panel of brick has 7 - 10."""
_PLAIN_LEVELS = (0.2, 0.3, 0.4)
"""Brightness limits tried for a window that is one dark patch without its bars."""
_PLAIN_RECT = 0.85
"""Share of its smallest rectangle such a patch fills."""
_PLAIN_SHARE = 0.25
"""Largest share of the picture it covers."""
_PLAIN_OPEN_MM = 1.5
"""Patches joined by a neck narrower than twice this are cut apart."""
_SASH_CLAIMED = 0.2
"""Sash windows with more than this share already in a window are skipped."""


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
    bars_long: int = _MIN_BARS_LONG,
) -> tuple[list[float], list[ThinLine]]:
    """Find the element's two bar directions and their bars (fewer when it is no grid).

    The first direction is refined around the angle bin with the most strong
    runs (``strongest``). The second is searched at least ``_MIN_TURN_DEG``
    away: the ``_SECOND_TRIES`` best profiles there (local maxima, refined to
    the degree) are tried in turn and the first whose bars pass is kept, so a
    checkerboard of light and dark panes, whose diagonal profile can beat the
    bars, does not hide them. A direction counts when it has ``_MIN_BARS``
    bars whose median length is ``_SPAN`` of the element's longest chord, and
    one of the two needs ``bars_long`` (a badge or a sign with a few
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
        if second_bars is not None and max(first_bars[0], second_bars[0]) >= bars_long:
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


def _run_candidates(maps: _Maps) -> list[tuple[_Box, NDArray[np.bool_]]]:
    """Masks where long straight runs are dense: windows segmentation cannot isolate (#302).

    Without the photo's chroma, light panes have the lightness of the wall
    round them and segmentation merges them into it, so the window is no
    hole of its wall and no element or group covers it. Its bars are still
    there, and they are long straight runs packed closer than anywhere on a
    plain wall. The pixels where runs (any direction) fill ``_RUN_DENSITY`` of
    a ``_RUN_DENSITY_MM`` square are closed over the panes, holes filled,
    thin runs opened off, and split at necks (two windows joined by a
    railing): a watershed of the distance to the edge from its maxima at
    least ``_RUN_NECK_MM`` high, with pieces sharing a long border joined
    again (``_join_wide``). Smallest first.
    """
    grid = maps.grid
    side = max(3, round(_RUN_DENSITY_MM * grid))
    dense = ndimage.uniform_filter(maps.strong.any(axis=0).astype(np.float64), size=side)
    mask = ndimage.binary_closing(
        dense > _RUN_DENSITY,
        structure=morphology.disk(max(1, round(_RUN_CLOSE_MM * grid))),  # type: ignore[no-untyped-call]
    )
    radius = max(1, round(_RUN_OPEN_MM * grid))
    mask = ndimage.binary_opening(
        np.pad(ndimage.binary_fill_holes(mask), radius),
        structure=morphology.disk(radius),  # type: ignore[no-untyped-call]
    )[radius:-radius, radius:-radius]
    if not mask.any():
        return []
    distance = ndimage.distance_transform_edt(mask)
    peaks, _ = ndimage.label(
        morphology.h_maxima(distance, max(1, round(_RUN_NECK_MM * grid)))  # type: ignore[no-untyped-call]
    )
    pieces = _join_wide(segmentation.watershed(-distance, peaks, mask=mask), distance)  # type: ignore[no-untyped-call]
    smallest = _MIN_ELEMENT_MM2 * grid * grid
    found = [
        (box, pieces[box] == label)
        for label, box in enumerate(ndimage.find_objects(pieces), start=1)
        if box is not None
    ]
    found = [candidate for candidate in found if candidate[1].sum() >= smallest]
    return sorted(found, key=lambda candidate: int(candidate[1].sum()))


def _plain_candidates(maps: _Maps) -> list[tuple[_Box, NDArray[np.bool_]]]:
    """Dark rectangles left once the light bars are taken out (#317).

    Segmentation can merge a barred window with the door, shadow or sign
    beside it, or cut it into its panes. Without its bars it is one dark
    patch in its wall. Patches that only touch at a corner are cut apart, and
    a light pane at the edge is taken in again by the convex hull.
    """
    grid = maps.grid
    plain = maps.grey - maps.light
    smallest, largest = _MIN_ELEMENT_MM2 * grid * grid, _PLAIN_SHARE * plain.size
    radius = max(1, round(_PLAIN_OPEN_MM * grid))
    found: list[tuple[_Box, NDArray[np.bool_]]] = []
    for level in _PLAIN_LEVELS:
        core = ndimage.distance_transform_edt(np.pad(plain < level, 1))[1:-1, 1:-1] > radius
        labels, _ = ndimage.label(ndimage.distance_transform_edt(~core) <= radius)
        sizes = np.bincount(labels.ravel())
        for label, box in enumerate(ndimage.find_objects(labels), start=1):
            if box is None or not smallest <= sizes[label] <= largest:
                continue
            patch = labels[box] == label
            rows, cols = np.nonzero(patch & ~ndimage.binary_erosion(patch))
            points = MultiPoint(np.stack([cols, rows], axis=1))
            if patch.sum() < _PLAIN_RECT * max(points.minimum_rotated_rectangle.area, 1.0):
                continue
            mask = morphology.convex_hull_image(patch)  # type: ignore[no-untyped-call]
            found.append((box, np.asarray(mask, dtype=bool)))
    return sorted(found, key=lambda candidate: int(candidate[1].sum()))


def _run_window(
    grid_found: tuple[list[float], list[ThinLine]],
    claimed: NDArray[np.bool_],
    grid: float,
) -> tuple[_Box, NDArray[np.bool_]]:
    """Return the area of a window found from a run candidate: the hull of its own bars.

    Run density follows the bars, so the candidate's outline is ragged
    where panes are blank and spills over a railing or a pipe beside the
    window. The convex hull of the bars, grown by ``_GROW_BAR_MM``, is a clean
    outline in the window's own perspective. Bars that are not the window's
    are left out first: pieces shorter than half their direction's median
    bar, and an outermost bar more than ``_RUN_BAR_GAP`` median spacings from
    the next (a pipe beside the window). Bars of the other direction can
    still run on over such a pipe, so the hull is cut ``_GROW_MM`` past the
    outermost bars kept in each direction. Returns the box and mask,
    without pixels other windows claimed.
    """
    angles, bars = grid_found
    height, width = claimed.shape
    rows, cols = np.mgrid[0:height, 0:width]
    within = np.ones((height, width), dtype=bool)
    kept: list[ThinLine] = []
    reach = _GROW_MM * grid
    for angle in angles:
        theta = math.radians(angle)

        def offset(bar: ThinLine, theta: float = theta) -> float:
            centre_x = 0.5 * (bar.start[0] + bar.end[0])
            centre_y = 0.5 * (bar.start[1] + bar.end[1])
            return -centre_x * math.sin(theta) + centre_y * math.cos(theta)

        family = [bar for bar in bars if _angle_gap(_bar_angle(bar), angle) < 30.0]
        median = float(np.median([math.dist(bar.start, bar.end) for bar in family]))
        family = sorted(
            (bar for bar in family if math.dist(bar.start, bar.end) >= 0.5 * median), key=offset
        )
        while len(family) >= 3:
            gaps = np.diff([offset(bar) for bar in family])
            limit = _RUN_BAR_GAP * float(np.median(gaps))
            if gaps[0] > limit:
                family = family[1:]
            elif gaps[-1] > limit:
                family = family[:-1]
            else:
                break
        kept += family
        across = -cols * math.sin(theta) + rows * math.cos(theta)
        within &= (across >= offset(family[0]) - reach) & (across <= offset(family[-1]) + reach)
    points = np.array([point for bar in kept for point in (bar.start, bar.end)])
    hull = np.zeros((height, width), dtype=bool)
    corners = points[spatial.ConvexHull(points).vertices]
    hull_rows, hull_cols = draw.polygon(  # type: ignore[no-untyped-call]
        corners[:, 1], corners[:, 0], hull.shape
    )
    hull[hull_rows, hull_cols] = True
    margin = max(1, round(_GROW_BAR_MM * grid))
    area = ndimage.binary_dilation(hull, iterations=margin) & within & ~claimed
    found = ndimage.find_objects(area.astype(np.intp))[0]
    if found is None:  # pragma: no cover - the bars lie inside their own hull
        return (slice(0, 1), slice(0, 1)), np.zeros((1, 1), dtype=bool)
    return found, area[found]


def _bar_angle(bar: ThinLine) -> float:
    (x0, y0), (x1, y1) = bar.start, bar.end
    return math.degrees(math.atan2(y1 - y0, x1 - x0)) % 180.0


def _angle_gap(first: float, second: float) -> float:
    gap = abs(first - second) % 180.0
    return min(gap, 180.0 - gap)


def _join_wide(pieces: NDArray[np.intp], distance: NDArray[np.float64]) -> NDArray[np.intp]:
    """Join watershed pieces whose shared border is as long as the narrower one's half-width.

    A neck (a railing between two windows) is short against the pieces it
    joins; a cut across the middle of one long window is as wide as the
    window, and is undone here.
    """
    count = int(pieces.max())
    if count < 2:
        return pieces
    half = ndimage.maximum(distance, pieces, index=np.arange(1, count + 1))
    border: dict[tuple[int, int], int] = {}
    for first, second in (
        (pieces[:, :-1], pieces[:, 1:]),
        (pieces[:-1, :], pieces[1:, :]),
    ):
        touching = (first != second) & (first > 0) & (second > 0)
        pairs = np.sort(np.stack([first[touching], second[touching]], axis=1), axis=1)
        for (one, two), length in zip(*np.unique(pairs, axis=0, return_counts=True), strict=True):
            border[int(one), int(two)] = border.get((int(one), int(two)), 0) + int(length)
    parent = list(range(count + 1))

    def root(label: int) -> int:
        while parent[label] != label:
            parent[label] = parent[parent[label]]
            label = parent[label]
        return label

    for (one, two), length in border.items():
        if length >= min(half[one - 1], half[two - 1]):
            parent[root(one)] = root(two)
    return np.asarray([root(label) for label in range(count + 1)], dtype=np.intp)[pieces]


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
        pixels of its own chroma. None for a grey picture, and a colour
        photo with no chroma (a black-and-white scan) is taken as one. A grey
        picture also searches, after the elements, the places dense with
        straight runs (see ``_run_candidates``), with stricter tests.
    """
    if ab is not None and float(np.percentile(np.linalg.norm(ab, axis=-1), 99)) < _FLAT_CHROMA:
        ab = None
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
    candidates = [(box, mask, False) for box, mask in _candidates(elements, grid, chroma)]
    if ab is None:
        candidates += [(box, mask, True) for box, mask in _run_candidates(maps)]
    for box, candidate, strict in candidates:
        mask = candidate & ~claimed[box]
        if strict and (
            mask.sum() < (1.0 - _RUN_CLAIMED) * candidate.sum()
            or not _like_its_wall(box, mask, smooth, grid)
        ):
            continue  # mostly a window found already, or no glass merged into its wall
        grid_found = _grid_in(box, mask, maps, strict=strict)
        if grid_found is None or not _calm_panes(box, mask, grid_found[1], response, grid):
            continue
        area = box
        if strict:
            area, mask = _run_window(grid_found, claimed, grid)
        elif ab is not None:
            area, mask, grid_found = _grow(box, mask, grid_found, ab, claimed, maps)
        bar_angles, element_bars = grid_found
        found += element_bars
        claimed[area] |= mask
        window = np.zeros(elements.shape, dtype=bool)
        window[area] = _without_spurs(mask, grid)
        windows.append(Window(window, pane_angle(bar_angles)))
    for box, mask in _plain_candidates(maps):
        if (mask & claimed[box]).sum() > _SASH_CLAIMED * mask.sum():
            continue
        grid_found = _grid_in(box, mask, maps, strict=True)
        if grid_found is None or not _calm_panes(box, mask, grid_found[1], response, grid):
            continue
        found += grid_found[1]
        claimed[box] |= mask
        window = np.zeros(elements.shape, dtype=bool)
        window[box] = mask
        windows.append(Window(window, pane_angle(grid_found[0])))
    for sash in find_sash_windows(grey, grid):
        if (sash.mask & claimed).sum() > _SASH_CLAIMED * sash.mask.sum():
            continue
        rails = list(starmap(ThinLine, sash.rails))
        found += rails
        claimed |= sash.mask
        windows.append(Window(sash.mask, _sash_angle(rails)))
    return found, windows


def _sash_angle(rails: list[ThinLine]) -> float:
    """Pane hatch angle for a sash window: across its longest rail and any crossing it."""
    if not rails:  # pragma: no cover - joined panes have a rail between them
        return 45.0
    rails = sorted(rails, key=lambda rail: -math.dist(rail.start, rail.end))
    first = _bar_angle(rails[0])
    crossing = [
        angle for rail in rails[1:] if _angle_gap(angle := _bar_angle(rail), first) >= _MIN_TURN_DEG
    ]
    return pane_angle([first, *crossing[:1]])


def _calm_panes(
    box: _Box,
    mask: NDArray[np.bool_],
    bars: list[ThinLine],
    response: NDArray[np.float64],
    grid: float,
) -> bool:
    """Whether the panes between the bars are glass rather than brick or stone (#317).

    Courses and joints make a grid too, but what lies between the few lines
    found is as busy as the lines. Only a dense grid of many bars, whose small
    panes are full of reflections and lead, passes with busy panes.
    """
    offset_x, offset_y = float(box[1].start or 0), float(box[0].start or 0)
    local = [
        ThinLine(
            (bar.start[0] - offset_x, bar.start[1] - offset_y),
            (bar.end[0] - offset_x, bar.end[1] - offset_y),
            bar.light,
        )
        for bar in bars
    ]
    height, width = mask.shape
    inner = ndimage.binary_erosion(mask, iterations=max(1, round(_PANE_BAR_MM * grid)))
    panes = inner & ~carve_mask(local, (height, width), _PANE_BAR_MM * grid)
    if not panes.any() or float(np.median(response[box][panes])) <= _PANE_BUSY:
        return True
    return len(bars) >= _DENSE_PIECES and bool(panes.sum() <= _DENSE_PANES * mask.sum())


def _grid_in(
    box: _Box, mask: NDArray[np.bool_], maps: _Maps, *, strict: bool = False
) -> tuple[list[float], list[ThinLine]] | None:
    """Return the bar directions and bars of the masked area if it is a window, else None.

    ``strict`` is for run candidates, which segmentation does not back up:
    dark ones get no discount on the contrast (foliage, rocks and a dark
    frieze pass with it) and one direction needs ``_RUN_BARS_LONG`` bars.
    """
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
    discount = 1.0 if strict else max(_DARK_MIN_FACTOR, brightness / _DARK_BRIGHTNESS)
    effective = maps.contrast * min(1.0, discount)
    bar_angles, bars = _element_grid(
        xs,
        ys,
        maps,
        maps.response[box][mask],
        int(counts.argmax()),
        effective,
        _RUN_BARS_LONG if strict else _MIN_BARS_LONG,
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
    reach_box = _bars_box(outer, filled.shape, grid_found[1], maps.grid)
    grown = _without_spurs(seed | (filled & reach_box), maps.grid)
    if grown.sum() <= seed.sum():
        return box, mask, grid_found
    again = _grid_in(outer, grown, maps)
    return outer, grown, grid_found if again is None else again


def _bars_box(
    box: _Box, shape: tuple[int, ...], bars: list[ThinLine], grid: float
) -> NDArray[np.bool_]:
    """Pixels of ``box`` (of ``shape``) within the bars' extent.

    That is ``_GROW_BAR_MM`` past the outermost bars sideways and below, and
    ``_GROW_MM`` above them (see ``_GROW_BAR_MM``).
    """
    points = [point for bar in bars for point in (bar.start, bar.end)]
    side = round(_GROW_BAR_MM * grid)
    reach = max(1, round(_GROW_MM * grid))
    row0, col0 = int(box[0].start or 0), int(box[1].start or 0)
    inside = np.zeros(shape[:2], dtype=bool)
    top = max(0, int(min(y for _, y in points)) - reach - row0)
    bottom = min(shape[0], int(max(y for _, y in points)) + side + 1 - row0)
    left = max(0, int(min(x for x, _ in points)) - side - col0)
    right = min(shape[1], int(max(x for x, _ in points)) + side + 1 - col0)
    inside[top:bottom, left:right] = True
    return inside


def _like_its_wall(
    box: _Box, mask: NDArray[np.bool_], grey: NDArray[np.float64], grid: float
) -> bool:
    """Whether a run candidate is about as light as the pixels round it (``_RUN_WALL_GREY``).

    Run candidates are for glass that segmentation merged into its wall
    because both are equally light; anything clearly lighter or darker than
    its surroundings (a dark tree against the sky, a dark arcade) is
    separated by segmentation already and tested there.
    """
    height, width = grey.shape
    reach = max(1, round(_RUN_RING_MM * grid))
    outer = (
        slice(
            max(0, int(box[0].start or 0) - 2 * reach), min(height, int(box[0].stop) + 2 * reach)
        ),
        slice(max(0, int(box[1].start or 0) - 2 * reach), min(width, int(box[1].stop) + 2 * reach)),
    )
    full = np.zeros((outer[0].stop - outer[0].start, outer[1].stop - outer[1].start), dtype=bool)
    full[
        box[0].start - outer[0].start : box[0].stop - outer[0].start,
        box[1].start - outer[1].start : box[1].stop - outer[1].start,
    ] = mask
    ring = ndimage.binary_dilation(full, iterations=2 * reach) & ~ndimage.binary_dilation(
        full, iterations=reach
    )
    if not ring.any():
        return False
    values = grey[outer]
    return abs(float(np.median(values[full])) - float(np.median(values[ring]))) <= _RUN_WALL_GREY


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
