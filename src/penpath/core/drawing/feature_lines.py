"""Feature lines (eyes, mouths, folds) as whole pen strokes.

Thin dark structures are found with an extended difference of Gaussians (XDoG,
Winnemöller 2012), thinned to one-pixel skeletons and traced into polylines.
Hysteresis keeps faint parts that touch strong ones, so an eye comes out as one
stroke instead of dashes; ends that nearly meet and point at each other are
joined; and in busy textures (zips, knits) the short marks can be dropped.

All functions work on (row, col) grids; lengths are given in grid pixels.
"""

from __future__ import annotations

import math
from collections.abc import Iterator

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage  # type: ignore[import-untyped]
from scipy.spatial import cKDTree  # type: ignore[import-untyped]
from skimage.filters import apply_hysteresis_threshold
from skimage.morphology import skeletonize

_NEIGHBOURS = [(dr, dc) for dr in (-1, 0, 1) for dc in (-1, 0, 1) if dr or dc]

Path = NDArray[np.float64]


def xdog_mask(
    light: NDArray[np.float64], sigma: float, threshold: float, weak: float = 0.0
) -> NDArray[np.bool_]:
    """Return the thin dark structures of ``light`` (0 black - 1 white).

    Parameters
    ----------
    light : numpy.ndarray
        Lightness, 0 (black) - 1 (white).
    sigma : float
        Scale of the structures in pixels.
    threshold : float
        Response a pixel needs (> 0); smaller finds fainter lines.
    weak : float
        With ``weak`` in (0, 1), pixels down to ``weak * threshold`` are kept
        when they connect to ones above ``threshold`` (hysteresis); 0 is off.
    """
    response = ndimage.gaussian_filter(light, 1.6 * sigma) * 0.99 - ndimage.gaussian_filter(
        light, sigma
    )
    # The 0.99 (XDoG's tau) lets flat areas sit just below zero, so only real
    # dark lines pass a positive threshold.
    return response_mask(response, threshold, weak)


def response_mask(
    response: NDArray[np.float64], threshold: float, weak: float = 0.0
) -> NDArray[np.bool_]:
    """Thin structures in an edge response by threshold, with optional hysteresis.

    Parameters
    ----------
    response : numpy.ndarray
        Edge response (XDoG difference, or a learned model's probability).
    threshold : float
        Response a pixel needs (> 0); smaller finds fainter lines.
    weak : float
        With ``weak`` in (0, 1), pixels down to ``weak * threshold`` are kept
        when they connect to ones above ``threshold`` (hysteresis); 0 is off.
    """
    if weak <= 0.0:
        return np.asarray(response > threshold)
    high = apply_hysteresis_threshold(  # type: ignore[no-untyped-call]
        response, weak * threshold, threshold
    )
    return np.asarray(high, dtype=np.bool_)


def trace_skeleton(skeleton: NDArray[np.bool_]) -> list[Path]:
    """Trace one-pixel-wide skeleton pixels into (row, col) polylines, split at junctions."""
    points = set(zip(*(axis.tolist() for axis in np.nonzero(skeleton)), strict=True))

    def neighbours(point: tuple[int, int]) -> Iterator[tuple[int, int]]:
        for dr, dc in _NEIGHBOURS:
            other = (point[0] + dr, point[1] + dc)
            if other in points:
                yield other

    degree = {point: sum(1 for _ in neighbours(point)) for point in points}
    seen: set[tuple[tuple[int, int], tuple[int, int]]] = set()

    def walk(start: tuple[int, int], step: tuple[int, int]) -> Path:
        path = [start, step]
        seen.update({(start, step), (step, start)})
        while degree[path[-1]] == 2:
            ahead = [q for q in neighbours(path[-1]) if (path[-1], q) not in seen]
            if not ahead:
                break
            seen.update({(path[-1], ahead[0]), (ahead[0], path[-1])})
            path.append(ahead[0])
        return np.asarray(path, dtype=np.float64)

    paths: list[Path] = []
    # Ends and junctions first, so plain loops are only walked when nothing else reaches them.
    for point in sorted(points, key=lambda p: (degree[p] == 2, p)):
        # A generator, so each check sees the edges the previous walks marked.
        paths.extend(walk(point, o) for o in neighbours(point) if (point, o) not in seen)
    return paths


def path_length(path: Path) -> float:
    """Return the length of a polyline."""
    return float(np.hypot(*np.diff(path, axis=0).T).sum()) if len(path) > 1 else 0.0


def smooth_path(path: Path, passes: int = 2) -> Path:
    """Round a polyline's corners (Chaikin corner cutting), keeping its ends."""
    for _ in range(passes):
        if len(path) < 3:
            break
        near = 0.75 * path[:-1] + 0.25 * path[1:]
        far = 0.25 * path[:-1] + 0.75 * path[1:]
        middle = np.column_stack([near, far]).reshape(-1, 2)
        path = np.vstack([path[:1], middle, path[-1:]])
    return path


def _end_directions(paths: list[Path]) -> NDArray[np.float64]:
    """Outward unit tangents: heads of every path, then tails."""
    vectors = [path[0] - path[min(3, len(path) - 1)] for path in paths]
    vectors += [path[-1] - path[max(-4, -len(path))] for path in paths]
    array = np.asarray(vectors, dtype=np.float64)
    norms = np.hypot(array[:, 0], array[:, 1])
    return array / np.where(norms > 0, norms, 1.0)[:, None]


def join_lines(paths: list[Path], gap: float, max_turn_deg: float = 55.0) -> list[Path]:
    """Join polylines whose ends are closer than ``gap`` and point at each other."""
    paths = [path for path in paths if len(path) > 1]
    limit = math.cos(math.radians(max_turn_deg))
    while len(paths) > 1:
        count = len(paths)
        ends = np.asarray([p[0] for p in paths] + [p[-1] for p in paths])
        directions = _end_directions(paths)
        pairs = []
        for i, j in cKDTree(ends).query_pairs(gap):
            if i % count == j % count:
                continue
            between = ends[j] - ends[i]
            distance = float(np.hypot(*between))
            unit = between / (distance or 1.0)
            if distance > 0 and (directions[i] @ unit < limit or -directions[j] @ unit < limit):
                continue
            pairs.append((distance, i, j))
        used: set[int] = set()
        merged = []
        for _, i, j in sorted(pairs):
            first, second = i % count, j % count
            if first in used or second in used:
                continue
            tail = paths[first] if i >= count else paths[first][::-1]  # end i last
            head = paths[second] if j < count else paths[second][::-1]  # end j first
            merged.append(np.vstack([tail, head]))
            used |= {first, second}
        if not merged:
            break
        paths = [path for k, path in enumerate(paths) if k not in used] + merged
    return paths


def drop_busy(
    paths: list[Path], ink: NDArray[np.bool_], window: float, busy: float, keep_length: float
) -> list[Path]:
    """Drop lines under ``keep_length`` where ``ink`` covers more than ``busy`` of a window."""
    density = ndimage.uniform_filter(ink.astype(np.float64), size=max(3, round(window)))
    top = np.asarray(density.shape)[:, None] - 1

    def crowded(path: Path) -> bool:
        rows, cols = np.clip(path.T.round().astype(int), 0, top)
        return float(np.median(density[rows, cols])) > busy

    return [path for path in paths if path_length(path) >= keep_length or not crowded(path)]


def skeleton_paths(lines: NDArray[np.bool_]) -> list[Path]:
    """Thin ``lines`` to one pixel and trace the result."""
    thin = skeletonize(lines)  # type: ignore[no-untyped-call]
    return trace_skeleton(np.asarray(thin, dtype=np.bool_))


__all__ = [
    "drop_busy",
    "join_lines",
    "path_length",
    "response_mask",
    "skeleton_paths",
    "smooth_path",
    "trace_skeleton",
    "xdog_mask",
]
