"""Triangles PFM: the picture as a mesh of triangles.

Dots are placed with density following the image's darkness (the same
weighted Voronoi stippling as TSP Art), with a minimum density so light areas
still get dots, then joined by a Delaunay triangulation. Every triangle edge
is drawn: small, dense triangles read dark and large, open ones read light, so
a light subject shows as open triangles inside a dense mesh. Dots along the
image border keep the page edge straight. The edges are chained into long
strokes, each continuing as straight as the mesh allows, so the pen lifts far
less often than once per edge.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, Field
from scipy.spatial import Delaunay  # type: ignore[import-untyped]
from shapely import LineString

from penpath.core.cancel import check_cancelled
from penpath.core.drawing.common import check_scale, darkness_map
from penpath.core.drawing.pfm_tsp import stipple_points

if TYPE_CHECKING:
    from PIL import Image


class TrianglesSettings(BaseModel):
    """Settings for the Triangles PFM.

    Lengths are in millimetres on paper; the image scale is passed to
    :func:`triangles_strokes`.

    Parameters
    ----------
    point_spacing : float
        Average distance between dots where the image is black, in
        millimetres (> 0). Smaller gives more, smaller triangles: more detail
        and a longer plot. Default 1.2.
    tone_gamma : float
        Exponent applied to darkness ``1 - L/255`` before it sets the dot
        density (> 0); above 1 opens up light and mid tones. Default 2.0.
    min_density : float
        Dot density where the image is white, as a share of the density in
        black (0 - 1). It sets the largest triangles: their size is about
        ``point_spacing / sqrt(min_density)``. 0 leaves white areas to the
        border dots only. Default 0.02.
    max_points : int
        Upper bound on the number of dots, to bound run time (100 - 200000).
        Default 60000.
    relax_iterations : int
        Lloyd relaxation iterations that spread the dots evenly (0 - 50), for
        regular triangles. Default 10.
    border : bool
        Place dots along the image border, so the mesh fills the page up to a
        straight edge. Default True.
    seed : int | None
        Random seed for dot placement. None is non-deterministic.
        Default None.
    """

    point_spacing: float = Field(default=1.2, gt=0.0)
    tone_gamma: float = Field(default=2.0, gt=0.0)
    min_density: float = Field(default=0.02, ge=0.0, le=1.0)
    max_points: int = Field(default=60000, ge=100, le=200000)
    relax_iterations: int = Field(default=10, ge=0, le=50)
    border: bool = True
    seed: int | None = None


def _weights(image: Image.Image, settings: TrianglesSettings) -> NDArray[np.float64]:
    """Dot density weight per pixel: a floor plus darkness raised to ``tone_gamma``."""
    darkness = np.clip(darkness_map(image), 0.0, 1.0)
    floor = settings.min_density
    return np.asarray(floor + (1.0 - floor) * darkness**settings.tone_gamma, dtype=np.float64)


def _border_points(width: int, height: int, spacing_px: float) -> NDArray[np.float64]:
    """Evenly spaced dots along the edge of a ``width`` x ``height`` image."""
    right, bottom = width - 1.0, height - 1.0
    across = np.linspace(0.0, right, max(2, math.ceil(right / spacing_px) + 1))
    down = np.linspace(0.0, bottom, max(2, math.ceil(bottom / spacing_px) + 1))[1:-1]
    return np.vstack(
        (
            np.column_stack((across, np.zeros_like(across))),
            np.column_stack((across, np.full_like(across, bottom))),
            np.column_stack((np.zeros_like(down), down)),
            np.column_stack((np.full_like(down, right), down)),
        )
    )


def mesh_edges(points: NDArray[np.float64]) -> NDArray[np.int64]:
    """Return the unique edges ``(i, j)``, ``i < j``, of the Delaunay mesh of ``points``.

    Points all on one line (a one-pixel-wide image) have no triangles: their
    edges join each point to the next along the line.
    """
    if len(points) < 3:
        return np.empty((0, 2), dtype=np.int64)
    spread = points - points.mean(axis=0)
    if np.linalg.matrix_rank(spread, tol=1e-9) < 2:
        direction = np.linalg.svd(spread, full_matrices=False)[2][0]
        order = np.argsort(spread @ direction, kind="stable")
        pairs = np.sort(np.column_stack((order[:-1], order[1:])), axis=1)
        return np.unique(pairs, axis=0).astype(np.int64)
    simplices = Delaunay(points).simplices
    pairs = np.vstack((simplices[:, [0, 1]], simplices[:, [1, 2]], simplices[:, [0, 2]]))
    pairs.sort(axis=1)
    return np.unique(pairs, axis=0).astype(np.int64)


def _next_vertex(
    points: NDArray[np.float64],
    prev: int,
    here: int,
    free: set[int],
) -> int:
    """Pick the free neighbour of ``here`` that continues the stroke most straight."""
    heading = points[here] - points[prev]
    best, best_cos = -1, -2.0
    for other in free:
        step = points[other] - points[here]
        norm = float(np.hypot(*heading) * np.hypot(*step))
        cos = float(heading @ step) / norm if norm > 0.0 else -1.0
        if cos > best_cos:
            best, best_cos = other, cos
    return best


def chain_edges(points: NDArray[np.float64], edges: NDArray[np.int64]) -> list[list[int]]:
    """Chain edges into vertex paths that use every edge exactly once.

    Each path starts at a vertex with an odd number of unused edges where one
    exists (a path must end at such vertices) and continues along the
    straightest unused edge until it is stuck.
    """
    neighbours: list[set[int]] = [set() for _ in range(len(points))]
    for a, b in edges:
        neighbours[a].add(int(b))
        neighbours[b].add(int(a))
    odd = [v for v, near in enumerate(neighbours) if len(near) % 2 == 1]
    pending = [v for v, near in enumerate(neighbours) if near]
    paths: list[list[int]] = []
    for queue in (odd, pending):
        for start in queue:
            check_cancelled()
            while neighbours[start] and (queue is pending or len(neighbours[start]) % 2 == 1):
                path = [start]
                here = min(neighbours[start])
                while True:
                    prev = path[-1]
                    neighbours[prev].discard(here)
                    neighbours[here].discard(prev)
                    path.append(here)
                    if not neighbours[here]:
                        break
                    here = _next_vertex(points, prev, here, neighbours[here])
                paths.append(path)
    return paths


def triangles_strokes(
    image: Image.Image,
    settings: TrianglesSettings,
    pixels_per_mm: float,
    pen_width_mm: float,
) -> list[LineString]:
    """Draw the image as a triangle mesh whose density follows darkness.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image (any mode, converted to greyscale).
    settings : TrianglesSettings
        Algorithm configuration, in millimetres on paper.
    pixels_per_mm : float
        Working-image pixels per paper millimetre. Must be positive.
    pen_width_mm : float
        Pen tip width in millimetres. Must be positive; accepted for the same
        call signature as the other millimetre-based PFMs.

    Returns
    -------
    list[LineString]
        Strokes in image pixel coordinates, or an empty list when there are
        too few dots for a triangle.

    Raises
    ------
    ValueError
        If ``pixels_per_mm`` or ``pen_width_mm`` is not a positive number.
    """
    check_scale(pixels_per_mm, pen_width_mm)
    weights = _weights(image, settings)
    height, width = weights.shape
    spacing_px = settings.point_spacing * pixels_per_mm
    wanted = round(float(weights.sum()) / (spacing_px * spacing_px))
    count = min(settings.max_points, wanted)
    rng = np.random.default_rng(settings.seed)
    points = stipple_points(weights, count, settings.relax_iterations, rng)
    if settings.border:
        widest = spacing_px / math.sqrt(max(settings.min_density, 1e-2))
        points = np.vstack((points, _border_points(width, height, widest)))
    points[:, 0] = np.clip(points[:, 0], 0.0, width - 1.0)
    points[:, 1] = np.clip(points[:, 1], 0.0, height - 1.0)
    points = np.unique(points, axis=0)
    edges = mesh_edges(points)
    if len(edges) == 0:
        return []
    return [LineString(points[path]) for path in chain_edges(points, edges)]


__all__ = ["TrianglesSettings", "chain_edges", "mesh_edges", "triangles_strokes"]
