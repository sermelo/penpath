"""Windows with few bars: calm panes in line, set off from the wall round them (#317).

A sash window has one or two rails, too few for the grid search of
:mod:`penpath.core.drawing.thin_lines`, and segmentation often merges its
glass into the wall. Its panes are still easy to see:

1. **Panes** are calm areas (little grey change per millimetre) of a roughly
   rectangular outline.
2. Panes a rail apart whose union nearly fills its convex hull belong
   together: they line up and share a whole side.
3. The group must be lighter or darker than what lies round it, on all four
   sides, just outside (a frame) or a little further out (the wall). Stone
   blocks line up as well as panes do, but they look like the wall they are
   part of. Glass darker than its wall may miss one side (a shaded sill).
   A large window is also compared with the wall past a wide frame.
4. A frame lighter than the glass on some sides and darker on others counts
   only when the same window is found again nearby: windows repeat.

Everything here works on the regions grid; lengths are given in millimetres.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage  # type: ignore[import-untyped]
from shapely import MultiPoint, Polygon
from skimage import draw

_SMOOTH_MM = 0.2
"""Smoothing of the grey before its slope is measured."""
_CALM = 0.07
"""Largest grey change per millimetre inside a pane."""
_PANE_ERODE_MM = 0.5
"""Erosion that separates calm areas joined through a gap in an edge."""
_PANE_MM2 = (40.0, 6000.0)
"""Smallest and largest pane, in square millimetres."""
_PANE_HULL = 0.85
"""Share of its convex hull a pane fills."""
_PANE_SOLID = 0.8
"""Share of a pane that is calm; the rest are specks in it (a reflection, a hole)."""
_PANE_RECT = 0.66
"""Share of its smallest rectangle a pane fills (a pane in perspective is a slanted one)."""
_PANE_ASPECT = 5.0
"""Panes longer than this many times their width are skipped."""
_RAIL_MM = 5.0
"""Widest gap between two panes of one window."""
_PAIR_FILL = 0.8
"""Share of their common hull two neighbouring panes fill."""
_GROUP_FILL = 0.72
"""Share of its hull a whole group fills (more rails than a pair)."""
_GROUP_ASPECT = 4.0
"""Groups longer than this many times their width are skipped (a course of stone)."""
_RINGS_MM = ((1.0, 2.5), (2.5, 6.0))
"""Distances from the glass at which its surroundings are looked at: the frame, the wall."""
_CONTRAST = 0.15
"""Least grey difference between the glass and each side of a ring."""
_DARK_CONTRAST = 0.2
"""The same on three sides, for glass darker than its wall, when the fourth is weaker."""
_WIDE_FRAME = (0.1, 0.25)
"""A third ring, as shares of the glass's shorter side: the wall past a wide frame."""
_TWIN_CONTRAST = 0.12
"""Least grey difference, lighter or darker, on three sides of a window that has a twin."""
_TWIN_SIZE = 1.25
"""Largest ratio between the sides of two twins."""
_TWIN_GREY = 0.08
"""Largest grey difference between the glass of two twins."""
_TWIN_REACH = 3.0
"""Farthest distance between the centres of two twins, in their longer sides."""
_SIDE_CORE = 0.9
"""Share of each side that is looked at; the corners belong to two sides."""

_Points = NDArray[np.float64]


@dataclass(frozen=True)
class SashWindow:
    """A window made of a few panes."""

    mask: NDArray[np.bool_]
    """Pixels of the window: the convex hull of its panes."""
    rails: list[tuple[tuple[float, float], tuple[float, float], bool]]
    """Middle line of each rail as ``(start, end, light)``, in grid (x, y) coordinates;
    ``light`` when it is lighter than the panes beside it."""


@dataclass(frozen=True)
class _Pane:
    outline: _Points
    area: float
    grey: float


def _hull(outlines: list[_Points]) -> Polygon | None:
    hull = MultiPoint(np.vstack(outlines)).convex_hull
    return hull if isinstance(hull, Polygon) and hull.area > 0.0 else None


def _sides(points: _Points) -> tuple[Polygon, float, float] | None:
    """Smallest rectangle round the points and its two side lengths."""
    box = MultiPoint(points).minimum_rotated_rectangle
    if not isinstance(box, Polygon):
        return None
    corners = np.asarray(box.exterior.coords)
    one, two = (math.dist(corners[k], corners[k + 1]) for k in (0, 1))
    return (box, one, two) if min(one, two) > 0.0 else None


def _find_panes(smooth: NDArray[np.float64], grid: float) -> list[_Pane]:
    """Return the calm, roughly rectangular areas, away from the picture's edge."""
    height, width = smooth.shape
    slope_y, slope_x = np.gradient(smooth)
    erode = max(1, round(_PANE_ERODE_MM * grid))
    calm = ndimage.binary_erosion(np.hypot(slope_x, slope_y) * grid < _CALM, iterations=erode)
    labels, _ = ndimage.label(calm)
    smallest, largest = (area * grid * grid for area in _PANE_MM2)
    sizes = np.bincount(labels.ravel())
    panes: list[_Pane] = []
    for label, found in enumerate(ndimage.find_objects(labels), start=1):
        if found is None or not 0.3 * smallest <= sizes[label] <= largest:
            continue
        top, left = found[0].start - erode - 1, found[1].start - erode - 1
        bottom, right = found[0].stop + erode + 1, found[1].stop + erode + 1
        if top < 0 or left < 0 or bottom > height or right > width:
            continue
        box = (slice(top, bottom), slice(left, right))
        solid = ndimage.binary_dilation(labels[box] == label, iterations=erode)
        mask = ndimage.binary_fill_holes(solid)
        area = float(mask.sum())
        # A calm ring is a frame round the panes, not a pane.
        if not smallest <= area <= largest or solid.sum() < _PANE_SOLID * area:
            continue
        rows, cols = np.nonzero(mask & ~ndimage.binary_erosion(mask))
        outline = np.stack([cols + left, rows + top], axis=1).astype(np.float64)
        hull, sides = _hull([outline]), _sides(outline)
        if (
            hull is None
            or sides is None
            or area < _PANE_HULL * hull.area
            or area < _PANE_RECT * sides[0].area
            or max(sides[1:]) > _PANE_ASPECT * min(sides[1:])
        ):
            continue
        panes.append(_Pane(outline, area, float(np.median(smooth[box][mask]))))
    return panes


def _fill(panes: list[_Pane]) -> float:
    hull = _hull([pane.outline for pane in panes])
    return 0.0 if hull is None else sum(pane.area for pane in panes) / hull.area


def _grouped(panes: list[_Pane], grid: float) -> list[tuple[list[int], list[tuple[int, int]]]]:
    """Group panes a rail apart, best matching pairs first: member indices and joined pairs."""
    from scipy.spatial import cKDTree  # type: ignore[import-untyped]

    trees = [cKDTree(pane.outline) for pane in panes]
    pairs: list[tuple[float, int, int]] = []
    for one, two in itertools.combinations(range(len(panes)), 2):
        gap = float(trees[one].query(panes[two].outline)[0].min())
        if gap <= _RAIL_MM * grid:
            fill = _fill([panes[one], panes[two]])
            if fill >= _PAIR_FILL:
                pairs.append((-fill, one, two))
    group_of = {index: [index] for index in range(len(panes))}
    joined: list[tuple[int, int]] = []
    for _, one, two in sorted(pairs):
        first, second = group_of[one], group_of[two]
        if first is not second:
            both = first + second
            if _fill([panes[index] for index in both]) < _GROUP_FILL:
                continue
            for index in both:
                group_of[index] = both
        joined.append((one, two))
    groups = {id(group): group for group in group_of.values() if len(group) > 1}
    return [
        (sorted(group), [pair for pair in joined if pair[0] in group]) for group in groups.values()
    ]


def _side_steps(
    hull: Polygon, box: Polygon, glass: float, smooth: NDArray[np.float64], grid: float
) -> list[list[float]]:
    """How much lighter than the glass each side of each ring is, smallest first."""
    height, width = smooth.shape
    corners = np.asarray(box.exterior.coords)
    short = min(math.dist(corners[k], corners[k + 1]) for k in (0, 1)) / grid
    rings = [*_RINGS_MM, (_WIDE_FRAME[0] * short, _WIDE_FRAME[1] * short)]
    reach = math.ceil(max(high for _, high in rings) * grid) + 1
    left, top, right, bottom = (int(value) for value in hull.bounds)
    rows = slice(max(0, top - reach), min(height, bottom + reach + 1))
    cols = slice(max(0, left - reach), min(width, right + reach + 1))
    near = smooth[rows, cols]
    inside = _polygon_mask(hull, near.shape, (cols.start, rows.start))
    distance = ndimage.distance_transform_edt(~inside) / grid
    # Position in the box's own frame: -1 to 1 between opposite sides.
    centre = corners[:4].mean(axis=0)
    y, x = np.mgrid[rows, cols]
    along = []
    for k in (0, 1):
        side = corners[k + 1] - corners[k]
        half = float(np.hypot(*side)) / 2.0
        unit = side / (2.0 * half)
        along.append(((x - centre[0]) * unit[0] + (y - centre[1]) * unit[1]) / half)
    u, v = along
    side_of = np.where(np.abs(u) > np.abs(v), np.where(u > 0, 0, 1), np.where(v > 0, 2, 3))
    core = np.minimum(np.abs(u), np.abs(v)) < _SIDE_CORE
    found: list[list[float]] = []
    for low, high in rings:
        ring = core & (distance > low) & (distance <= high)
        parts = [near[ring & (side_of == side)] for side in range(4)]
        if any(part.size == 0 for part in parts):
            continue
        found.append(sorted(float(np.median(part)) - glass for part in parts))
    return found


def _stands_out(rings: list[list[float]]) -> bool:
    """Whether the glass differs from its frame or its wall on every side (see the module)."""
    return any(
        steps[0] >= _CONTRAST
        or steps[-1] <= -_CONTRAST
        or (steps[0] >= 0.0 and steps[1] >= _DARK_CONTRAST)
        for steps in rings
    )


@dataclass(frozen=True, eq=False)
class _Group:
    """Panes that belong together, and what is needed to compare them with other groups."""

    panes: list[_Pane]
    joined: list[tuple[_Pane, _Pane]]
    hull: Polygon
    sides: tuple[float, float]
    """Shorter and longer side of the smallest rectangle round it."""
    glass: float
    rings: list[list[float]]

    def framed(self) -> bool:
        """Whether three sides of the frame differ from the glass, lighter or darker."""
        return bool(self.rings) and sorted(abs(step) for step in self.rings[0])[1] >= _TWIN_CONTRAST

    def twin_of(self, other: _Group) -> bool:
        """Whether the other is the same window again, nearby."""
        return (
            all(
                max(one, two) <= _TWIN_SIZE * min(one, two)
                for one, two in zip(self.sides, other.sides, strict=True)
            )
            and abs(self.glass - other.glass) <= _TWIN_GREY
            and self.hull.centroid.distance(other.hull.centroid) <= _TWIN_REACH * self.sides[1]
        )


def _polygon_mask(
    polygon: Polygon, shape: tuple[int, ...], origin: tuple[int, int] = (0, 0)
) -> NDArray[np.bool_]:
    mask = np.zeros(shape[:2], dtype=bool)
    corners = np.asarray(polygon.exterior.coords)
    rows, cols = draw.polygon(  # type: ignore[no-untyped-call]
        corners[:, 1] - origin[1], corners[:, 0] - origin[0], mask.shape
    )
    mask[rows, cols] = True
    return mask


def _rail(
    one: _Pane, two: _Pane, smooth: NDArray[np.float64], grid: float
) -> tuple[tuple[float, float], tuple[float, float], bool] | None:
    """Middle line between two panes: halfway from each point of one side to the other's."""
    from scipy.spatial import cKDTree

    gaps, nearest = cKDTree(two.outline).query(one.outline)
    facing = gaps <= gaps.min() + 0.5 * _RAIL_MM * grid
    middle = (one.outline[facing] + two.outline[nearest[facing]]) / 2.0
    if len(middle) < 3:
        return None
    centre = middle.mean(axis=0)
    direction = np.linalg.svd(middle - centre, full_matrices=False)[2][0]
    reach = (middle - centre) @ direction
    start, end = (centre + value * direction for value in (reach.min(), reach.max()))
    cols, rows = np.rint(middle).astype(np.intp).T
    light = float(np.median(smooth[rows, cols])) > (one.grey + two.grey) / 2.0
    return (float(start[0]), float(start[1])), (float(end[0]), float(end[1])), light


def find_sash_windows(grey: NDArray[np.float64], grid: float) -> list[SashWindow]:
    """Windows of two or more calm panes in line that stand out from their wall.

    Parameters
    ----------
    grey : ndarray
        Brightness 0 - 1 on the grid.
    grid : float
        Grid pixels per millimetre.

    Returns
    -------
    list[SashWindow]
        The windows found, largest first.
    """
    if min(grey.shape) < 3:
        return []
    smooth = np.asarray(ndimage.gaussian_filter(grey, _SMOOTH_MM * grid), dtype=np.float64)
    panes = _find_panes(smooth, grid)
    groups: list[_Group] = []
    for members, joined in _grouped(panes, grid):
        members_panes = [panes[index] for index in members]
        outline = np.vstack([pane.outline for pane in members_panes])
        hull, sides = _hull([outline]), _sides(outline)
        if hull is None or sides is None or max(sides[1:]) > _GROUP_ASPECT * min(sides[1:]):
            continue
        glass = float(np.median([pane.grey for pane in members_panes]))
        groups.append(
            _Group(
                members_panes,
                [(panes[one], panes[two]) for one, two in joined],
                hull,
                (min(sides[1:]), max(sides[1:])),
                glass,
                _side_steps(hull, sides[0], glass, smooth, grid),
            )
        )
    framed = [group for group in groups if group.framed()]
    found: list[SashWindow] = []
    for group in groups:
        if not _stands_out(group.rings) and not (
            group.framed() and any(group.twin_of(other) for other in framed if other is not group)
        ):
            continue
        rails = [_rail(one, two, smooth, grid) for one, two in group.joined]
        found.append(
            SashWindow(_polygon_mask(group.hull, grey.shape), [rail for rail in rails if rail])
        )
    return sorted(found, key=lambda window: -int(window.mask.sum()))


__all__ = ["SashWindow", "find_sash_windows"]
