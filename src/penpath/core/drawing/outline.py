"""Optional outline pass that turns image edges into plottable contour strokes."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Literal, cast

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, Field
from shapely import LineString
from skimage.feature import canny
from skimage.filters import gaussian
from skimage.morphology import closing, disk, label, thin

if TYPE_CHECKING:
    from PIL import Image

_NEIGHBORS: tuple[tuple[int, int], ...] = (
    (0, -1),
    (1, -1),
    (1, 0),
    (1, 1),
    (0, 1),
    (-1, 1),
    (-1, 0),
    (-1, -1),
)


class OutlineSettings(BaseModel):
    """Settings for the edge/outline stroke pass.

    Parameters
    ----------
    blur_sigma : float
        Gaussian blur sigma applied before edge detection (0 - 10). Zero
        disables the extra blur. Defaults to 1.0 so JPEG noise does not become
        dozens of tiny contours.
    edge_sigma : float
        Sigma of scikit-image's Canny edge detector in pixels (0.1 - 10).
    low_threshold : float
        Canny's low gradient threshold on the 0 - 1 luminance scale (0 - 1).
    high_threshold : float
        Canny's high gradient threshold on the 0 - 1 luminance scale (0 - 1).
        Must be greater than ``low_threshold``.
    close_radius : int
        Radius of the disk used to close one-pixel gaps in edges (0 - 20).
        Zero disables closing.
    min_component_pixels : int
        Thin skeleton components with fewer pixels than this are dropped as
        specks (1 - 10000).
    min_length : float
        Minimum length in image pixels of an emitted stroke (1 - 10000).
    simplify_tolerance : float
        Shapely simplification tolerance in image pixels (0 - 100). Zero keeps
        every skeleton pixel.
    edge_method : {"canny", "fdog"}
        ``canny`` (default): scikit-image's Canny detector on the blurred image.
        ``fdog``: flow-based Difference of Gaussians (Kang, Lee and Chui 2007):
        a DoG across the local edge direction, smoothed along the edge flow,
        so lines follow features as connected strokes; it finds more inner
        lines (eyes, glasses, folds) on portraits. ``blur_sigma``,
        ``edge_sigma`` and the Canny thresholds are not used by ``fdog``.
    fdog_sigma : float
        For ``fdog``: scale of the DoG across the edge in pixels (0.5 - 5);
        larger finds broader, fewer lines. Default 2.0.
    fdog_tau : float
        For ``fdog``: edge threshold (0.01 - 0.99); higher keeps fainter
        lines. Default 0.5.
    fdog_flow : float
        For ``fdog``: how far the response is smoothed along the edge flow, in
        pixels (0 - 10); 0 turns the flow smoothing off. Default 3.0.
    seed : int | None
        Accepted for symmetry with the other drawing settings. The tracer is
        fully deterministic and uses no randomness, so the seed has no effect.
    """

    blur_sigma: float = Field(default=1.0, ge=0.0, le=10.0)
    edge_sigma: float = Field(default=1.0, ge=0.1, le=10.0)
    low_threshold: float = Field(default=0.1, ge=0.0, le=1.0)
    high_threshold: float = Field(default=0.2, ge=0.0, le=1.0)
    close_radius: int = Field(default=1, ge=0, le=20)
    min_component_pixels: int = Field(default=12, ge=1, le=10000)
    min_length: float = Field(default=12.0, ge=1.0, le=10000.0)
    simplify_tolerance: float = Field(default=1.0, ge=0.0, le=100.0)
    edge_method: Literal["canny", "fdog"] = "canny"
    fdog_sigma: float = Field(default=2.0, ge=0.5, le=5.0)
    fdog_tau: float = Field(default=0.5, ge=0.01, le=0.99)
    fdog_flow: float = Field(default=3.0, ge=0.0, le=10.0)
    seed: int | None = None

    def model_post_init(self, __context: object) -> None:
        """Reject settings whose paired limits are in the wrong order."""
        if self.high_threshold <= self.low_threshold:
            raise ValueError("high_threshold must be greater than low_threshold")


_FDOG_RHO = 0.99
"""Weight of the surround Gaussian in the DoG (Kang et al.: 0.99)."""
_FDOG_SURROUND = 1.6
"""Surround Gaussian sigma as a multiple of the centre sigma (Marr-Hildreth)."""
_FDOG_STEEPNESS = 40.0
"""Steepness of the tanh threshold on 0 - 1 grey values."""


def _gauss(offset: float, sigma: float) -> float:
    return math.exp(-offset * offset / (2.0 * sigma * sigma)) / (math.sqrt(2.0 * math.pi) * sigma)


def fdog_edges(
    gray: NDArray[np.float64],
    sigma: float = 2.0,
    *,
    tau: float = 0.5,
    flow_sigma: float = 3.0,
    tensor_sigma: float = 2.0,
) -> NDArray[np.bool_]:
    """Flow-based Difference-of-Gaussians edge map (Kang, Lee and Chui 2007).

    The edge flow comes from the shared structure tensor
    (:mod:`penpath.core.drawing.flow_field`). At every pixel a 1-D DoG is
    sampled across the flow (centre ``sigma``, surround ``1.6 sigma``,
    surround weight 0.99), then that response is averaged with a Gaussian of
    ``flow_sigma`` along the flow curve, followed step by step in both
    directions. A pixel is an edge where the smoothed response is negative
    (the dark side of a step, or a dark line) and ``1 + tanh(40 H) < tau``.

    Parameters
    ----------
    gray : numpy.ndarray
        2-D luminance in ``[0, 1]``.
    sigma : float
        Centre sigma of the DoG across the edge, in pixels.
    tau : float
        Threshold in ``(0, 1)``; higher keeps fainter lines.
    flow_sigma : float
        Sigma of the smoothing along the flow, in pixels; 0 skips it.
    tensor_sigma : float
        Smoothing of the structure tensor that gives the flow, in pixels.

    Returns
    -------
    numpy.ndarray
        Boolean edge map, the shape of ``gray``.
    """
    from scipy import ndimage  # type: ignore[import-untyped]

    from penpath.core.drawing.flow_field import structure_tensor, tensor_orientation

    height, width = gray.shape
    jxx, jyy, jxy = structure_tensor(gray, tensor_sigma)
    angle, _ = tensor_orientation(jxx, jyy, jxy)
    tangent_x, tangent_y = np.cos(angle), np.sin(angle)
    rows, cols = np.mgrid[0:height, 0:width].astype(np.float64)

    surround = _FDOG_SURROUND * sigma
    reach = math.ceil(3.0 * surround)
    response = np.zeros((height, width))
    for offset in range(-reach, reach + 1):
        weight = _gauss(offset, sigma) - _FDOG_RHO * _gauss(offset, surround)
        # Across the edge is the tangent turned by 90 degrees: (-ty, tx).
        sample = ndimage.map_coordinates(
            gray, [rows + offset * tangent_x, cols - offset * tangent_y], order=1, mode="nearest"
        )
        response += weight * sample

    if flow_sigma > 0.0:
        total = _gauss(0.0, flow_sigma)
        smoothed = total * response
        steps = math.ceil(2.0 * flow_sigma)
        for direction in (1.0, -1.0):
            row, col = rows.copy(), cols.copy()
            step_x, step_y = direction * tangent_x, direction * tangent_y
            for step in range(1, steps + 1):
                row += step_y
                col += step_x
                weight = _gauss(step, flow_sigma)
                smoothed += weight * ndimage.map_coordinates(
                    response, [row, col], order=1, mode="nearest"
                )
                total += weight
                next_x = ndimage.map_coordinates(tangent_x, [row, col], order=0, mode="nearest")
                next_y = ndimage.map_coordinates(tangent_y, [row, col], order=0, mode="nearest")
                # The tangent's sign is arbitrary: keep walking the same way.
                flip = np.where(next_x * step_x + next_y * step_y < 0.0, -1.0, 1.0)
                step_x, step_y = next_x * flip, next_y * flip
        response = smoothed / total
    return np.asarray(
        (response < 0.0) & (1.0 + np.tanh(_FDOG_STEEPNESS * response) < tau), dtype=np.bool_
    )


def _edge_skeleton(gray: NDArray[np.float64], settings: OutlineSettings) -> NDArray[np.bool_]:
    """Detect, close, thin and clean image edges into a one-pixel skeleton."""
    if settings.edge_method == "fdog":
        edges = fdog_edges(
            gray, settings.fdog_sigma, tau=settings.fdog_tau, flow_sigma=settings.fdog_flow
        )
    else:
        if settings.blur_sigma > 0.0:
            gray = gaussian(  # type: ignore[no-untyped-call]
                gray, sigma=settings.blur_sigma, preserve_range=True
            )
        edges = canny(  # type: ignore[no-untyped-call]
            gray,
            sigma=settings.edge_sigma,
            low_threshold=settings.low_threshold,
            high_threshold=settings.high_threshold,
            use_quantiles=False,
        )
    if settings.close_radius > 0:
        footprint = disk(settings.close_radius)  # type: ignore[no-untyped-call]
        edges = closing(edges, footprint)
    skeleton = thin(edges)  # type: ignore[no-untyped-call]
    components = label(skeleton, connectivity=2)  # type: ignore[no-untyped-call]
    sizes = np.bincount(components.ravel())
    sizes[0] = 0
    return cast("NDArray[np.bool_]", sizes[components] >= settings.min_component_pixels)


def _pixel_set(skeleton: NDArray[np.bool_]) -> set[tuple[int, int]]:
    """Return the skeleton's ``(x, y)`` pixels as a set."""
    ys, xs = np.nonzero(skeleton)
    return {(int(x), int(y)) for x, y in zip(xs, ys, strict=True)}


def _degree(pixel: tuple[int, int], pixels: set[tuple[int, int]]) -> int:
    """Count the skeleton neighbours of a pixel using 8-connectivity."""
    x, y = pixel
    return sum((x + dx, y + dy) in pixels for dx, dy in _NEIGHBORS)


def _trace_path(
    start: tuple[int, int],
    pixels: set[tuple[int, int]],
    degrees: dict[tuple[int, int], int],
) -> list[tuple[int, int]]:
    """Walk one skeleton path, preferring straight continuation at forks."""
    points = [start]
    pixels.remove(start)
    previous: tuple[int, int] | None = None
    current = start

    while True:
        neighbours = [
            (index, (current[0] + dx, current[1] + dy))
            for index, (dx, dy) in enumerate(_NEIGHBORS)
            if (current[0] + dx, current[1] + dy) in pixels
        ]
        if not neighbours:
            break

        direction = (
            (0, 0) if previous is None else (current[0] - previous[0], current[1] - previous[1])
        )
        next_pixel = max(
            neighbours,
            key=lambda item: (
                direction[0] * (item[1][0] - current[0]) + direction[1] * (item[1][1] - current[1]),
                -item[0],
            ),
        )[1]

        pixels.remove(next_pixel)
        points.append(next_pixel)
        previous, current = current, next_pixel
        if degrees[next_pixel] >= 3:
            break

    return points


def _trace_skeleton(skeleton: NDArray[np.bool_]) -> list[list[tuple[int, int]]]:
    """Chain skeleton pixels into paths, splitting where branches meet."""
    pixels = _pixel_set(skeleton)
    degrees = {pixel: _degree(pixel, pixels) for pixel in pixels}
    paths: list[list[tuple[int, int]]] = []

    # Trace from line ends first, then junctions, then whatever is left
    # (closed loops). Each trace removes its pixels, so the membership check
    # must run as the loop goes and these cannot be comprehensions.
    starts = [
        *sorted(pixel for pixel, degree in degrees.items() if degree == 1),
        *sorted(pixel for pixel, degree in degrees.items() if degree >= 3),
        *sorted(pixels),
    ]
    for start in starts:
        if start in pixels:
            paths.append(_trace_path(start, pixels, degrees))  # ruff: ignore[manual-list-comprehension]

    return paths


def outline_strokes(image: Image.Image, settings: OutlineSettings) -> list[LineString]:
    """Extract clean contour strokes from an image, in image pixel coordinates.

    The image is converted to greyscale, smoothed, and passed through
    scikit-image's Canny detector (or :func:`fdog_edges` with
    ``edge_method="fdog"``). The edge pixels are closed, thinned to a
    one-pixel skeleton and stripped of small specks before a deterministic walk
    chains them into polylines. Each polyline is simplified with Shapely,
    clamped to the image bounds, and dropped when it degenerates or is shorter
    than ``settings.min_length``. No randomness is involved: the same image and
    settings always give the same strokes in the same order.

    This is a library-only pass. It does not change the default Sketch Lines
    path, and it is not wired into ``convert`` or ``--style`` yet.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image in any mode (converted to greyscale).
    settings : OutlineSettings
        Edge detection and stroke cleaning configuration.

    Returns
    -------
    list[LineString]
        Contour strokes in image pixel coordinates (origin top-left), each
        inside the image bounds. An empty image or an image without detectable
        edges returns an empty list.
    """
    gray = np.asarray(image.convert("L"), dtype=np.float64) / 255.0
    height, width = gray.shape
    if height == 0 or width == 0:
        return []

    skeleton = _edge_skeleton(gray, settings)
    lines: list[LineString] = []
    for path in _trace_skeleton(skeleton):
        if len(path) < 2:
            continue
        line = LineString([(float(x), float(y)) for x, y in path]).simplify(
            settings.simplify_tolerance, preserve_topology=True
        )
        if line.is_empty or not line.is_valid:
            continue
        coords = [
            (min(max(x, 0.0), float(width - 1)), min(max(y, 0.0), float(height - 1)))
            for x, y in line.coords
        ]
        stroke = LineString(coords)
        if stroke.is_valid and stroke.length >= settings.min_length:
            lines.append(stroke)

    lines.sort(key=lambda line: (*line.bounds, line.wkb_hex))
    return lines


__all__ = ["OutlineSettings", "fdog_edges", "outline_strokes"]
