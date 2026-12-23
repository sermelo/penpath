"""Orientation fields shared by the drawing algorithms.

Hand hatching follows the form: strokes run along the edges and the shading of
the picture. The direction of those edges is read from the *structure tensor*
of the darkness image: the smoothed outer product of the gradient with itself.
Its main eigenvector points across the edge (along the gradient), the other one
along it. A tensor, unlike a plain gradient vector, can be smoothed without
opposite gradients on the two sides of a line cancelling out, because ``g`` and
``-g`` give the same tensor.

:func:`structure_tensor` returns the tensor components. :func:`orientation_field`
turns them into a tangent direction and a coherence (how clearly the image has
one direction there, 0 - 1). Flat areas such as a cheek or a sky have almost no
gradient, so their direction is noise; ``fill_sigma_px`` fills them from the
clear directions around them (normalised convolution of the doubled-angle
vectors, weighted by coherence), and where nothing clear is near they fall back
to ``default_angle``.

Angles are in radians in image pixel coordinates (x to the right, y down), in
``[0, pi)``: a direction and its opposite are the same hatch direction.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

import numpy as np
from numpy.typing import NDArray
from skimage.filters import gaussian

if TYPE_CHECKING:
    from collections.abc import Iterator

_EPS = 1e-9
_FILL_TAKEOVER = 0.1
"""Filled-direction confidence from which the default angle no longer mixes in."""
_SEED_BLOCK = 256
"""Fallback seeds looked up at once."""


def _blur(values: NDArray[np.float64], sigma: float) -> NDArray[np.float64]:
    result = gaussian(values, sigma=sigma, preserve_range=True)  # type: ignore[no-untyped-call]
    return np.asarray(result, dtype=np.float64)


def structure_tensor(
    darkness: NDArray[np.float64], sigma_px: float
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """Return the smoothed structure tensor components ``Jxx, Jyy, Jxy``.

    Parameters
    ----------
    darkness : numpy.ndarray
        2-D array of darkness values (any scale).
    sigma_px : float
        Gaussian sigma of the tensor smoothing, in pixels. The gradient is
        taken after a lighter pre-blur of ``max(0.5, sigma_px / 4)``.

    Returns
    -------
    tuple of numpy.ndarray
        ``(Jxx, Jyy, Jxy)``, each the shape of ``darkness``.
    """
    smooth = _blur(darkness, max(0.5, sigma_px / 4.0))
    gradients = np.gradient(smooth)
    grad_y = np.asarray(gradients[0], dtype=np.float64)
    grad_x = np.asarray(gradients[1], dtype=np.float64)
    return (
        _blur(grad_x * grad_x, sigma_px),
        _blur(grad_y * grad_y, sigma_px),
        _blur(grad_x * grad_y, sigma_px),
    )


def tensor_orientation(
    jxx: NDArray[np.float64], jyy: NDArray[np.float64], jxy: NDArray[np.float64]
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Tangent angle and coherence of a structure tensor field.

    Parameters
    ----------
    jxx, jyy, jxy : numpy.ndarray
        Structure tensor components (see :func:`structure_tensor`).

    Returns
    -------
    tuple of numpy.ndarray
        ``(angle, coherence)``. ``angle`` is the direction along the edges in
        radians in ``[0, pi)``; ``coherence`` is
        ``(l1 - l2) / (l1 + l2)`` of the eigenvalues, 0 where the trace is 0.
    """
    trace = jxx + jyy
    spread = np.sqrt((jxx - jyy) ** 2 + 4.0 * jxy * jxy)
    coherence = np.where(trace > _EPS, spread / np.maximum(trace, _EPS), 0.0)
    gradient_angle = 0.5 * np.arctan2(2.0 * jxy, jxx - jyy)
    angle = np.mod(gradient_angle + math.pi / 2.0, math.pi)
    return angle, np.clip(coherence, 0.0, 1.0)


@dataclass(frozen=True)
class OrientationField:
    """A hatch direction per pixel.

    Attributes
    ----------
    angle : numpy.ndarray
        Direction along the edges, radians in ``[0, pi)``, image pixel
        coordinates (y down).
    coherence : numpy.ndarray
        Coherence of the image's own structure tensor, 0 - 1.
    confidence : numpy.ndarray
        How much the final direction is backed by the image, 0 - 1: the
        coherence where it is clear, the strength of the filled-in direction
        elsewhere, 0 where only ``default_angle`` was left.
    """

    angle: NDArray[np.float64]
    coherence: NDArray[np.float64]
    confidence: NDArray[np.float64]

    def direction(self, x: float, y: float) -> tuple[float, float]:
        """Return the unit direction at a point, bilinearly interpolated.

        Interpolation is done on doubled-angle vectors, so directions near 0
        and near pi blend correctly. The sign of the result is arbitrary: the
        caller flips it to agree with its previous step.

        Parameters
        ----------
        x, y : float
            Point in pixel coordinates; clamped to the field.

        Returns
        -------
        tuple[float, float]
            ``(dx, dy)`` with length 1.
        """
        height, width = self.angle.shape
        x = min(max(x, 0.0), width - 1.0)
        y = min(max(y, 0.0), height - 1.0)
        x0, y0 = int(x), int(y)
        x1, y1 = min(x0 + 1, width - 1), min(y0 + 1, height - 1)
        fx, fy = x - x0, y - y0
        c = 0.0
        s = 0.0
        for xi, yi, weight in (
            (x0, y0, (1.0 - fx) * (1.0 - fy)),
            (x1, y0, fx * (1.0 - fy)),
            (x0, y1, (1.0 - fx) * fy),
            (x1, y1, fx * fy),
        ):
            doubled = 2.0 * float(self.angle[yi, xi])
            c += weight * math.cos(doubled)
            s += weight * math.sin(doubled)
        theta = 0.5 * math.atan2(s, c) if (c * c + s * s) > _EPS else float(self.angle[y0, x0])
        return math.cos(theta), math.sin(theta)


def orientation_field(
    darkness: NDArray[np.float64],
    sigma_px: float,
    *,
    fill_sigma_px: float | None = None,
    coherence_min: float = 0.25,
    default_angle: float = 0.0,
) -> OrientationField:
    """Hatch directions that follow the image, filled in where it is flat.

    Parameters
    ----------
    darkness : numpy.ndarray
        2-D darkness image.
    sigma_px : float
        Structure tensor smoothing in pixels (see :func:`structure_tensor`).
    fill_sigma_px : float | None
        Reach of the fill, in pixels: directions with coherence of at least
        ``coherence_min`` spread into weaker areas within a few times this
        distance. ``None`` disables the fill (weak areas get
        ``default_angle``).
    coherence_min : float
        Coherence (0 - 1) from which the image's own direction is fully
        trusted; below it the direction blends towards the filled one.
    default_angle : float
        Direction in radians for areas with no clear direction anywhere near.

    Returns
    -------
    OrientationField
        Angle, raw coherence and confidence arrays.
    """
    jxx, jyy, jxy = structure_tensor(darkness, sigma_px)
    angle, coherence = tensor_orientation(jxx, jyy, jxy)
    local_c = np.cos(2.0 * angle)
    local_s = np.sin(2.0 * angle)
    trust = np.clip(coherence / max(coherence_min, _EPS), 0.0, 1.0)

    default_c = math.cos(2.0 * default_angle)
    default_s = math.sin(2.0 * default_angle)
    if fill_sigma_px is not None and fill_sigma_px > 0.0:
        weight = np.where(coherence >= coherence_min, coherence, 0.0)
        den = _blur(weight, fill_sigma_px)
        num_c = _blur(weight * local_c, fill_sigma_px)
        num_s = _blur(weight * local_s, fill_sigma_px)
        strength = np.hypot(num_c, num_s)
        # Strength relative to the strongest filled area: 0 far from any clear
        # direction, up to 1 inside clear areas. Where it is weak the default
        # angle takes over smoothly.
        top = float(strength.max())
        fill_conf = strength / top if top > _EPS else np.zeros_like(strength)
        with np.errstate(invalid="ignore", divide="ignore"):
            fill_c = np.where(den > _EPS, num_c / np.maximum(den, _EPS), 0.0)
            fill_s = np.where(den > _EPS, num_s / np.maximum(den, _EPS), 0.0)
        norm = np.hypot(fill_c, fill_s)
        fill_c = np.where(norm > _EPS, fill_c / np.maximum(norm, _EPS), default_c)
        fill_s = np.where(norm > _EPS, fill_s / np.maximum(norm, _EPS), default_s)
        # Doubled-angle vectors at right angles point in opposite directions,
        # so a plain linear blend would cancel out. The filled direction takes
        # over completely from _FILL_TAKEOVER confidence; below it the default
        # angle fades in.
        keep = np.clip(fill_conf / _FILL_TAKEOVER, 0.0, 1.0)
        fill_c = keep * fill_c + (1.0 - keep) * default_c
        fill_s = keep * fill_s + (1.0 - keep) * default_s
    else:
        fill_conf = np.zeros_like(coherence)
        fill_c = np.full_like(coherence, default_c)
        fill_s = np.full_like(coherence, default_s)

    # Same cancelling risk between the local and the filled direction: blend
    # only where the local one is at least half trusted, else use the fill.
    weight = np.clip(2.0 * trust - 1.0, 0.0, 1.0)
    vec_c = weight * local_c + (1.0 - weight) * fill_c
    vec_s = weight * local_s + (1.0 - weight) * fill_s
    final = np.mod(0.5 * np.arctan2(vec_s, vec_c), math.pi)
    confidence = np.clip(trust * coherence + (1.0 - trust) * fill_conf, 0.0, 1.0)
    return OrientationField(angle=final, coherence=coherence, confidence=confidence)


def _view(array: NDArray[Any]) -> memoryview[Any]:
    """Memoryview of an array: single values read from it faster than with numpy."""
    # The cast is for Python 3.11, whose numpy stubs don't call arrays buffers.
    return memoryview(cast("Any", array))


class _Occupancy:
    """Raster of places closer than a given distance to lines already drawn.

    Each accepted line is stamped with discs whose radius is the local
    distance limit, so a query is a single array lookup. The raster is finer
    than the working image (``scale`` cells per pixel) so the limit stays
    accurate for pen-width spacings. ``max_radius_px`` is the largest radius
    that will be stamped: the raster has that much room around it, so discs
    never need clipping.
    """

    def __init__(self, shape: tuple[int, int], scale: float, max_radius_px: float) -> None:
        self.scale = scale
        self.rows = math.ceil(shape[0] * scale) + 1
        self.cols = math.ceil(shape[1] * scale) + 1
        self._pad = max(0, int(max_radius_px * scale)) + 1
        padded = np.zeros((self.rows + 2 * self._pad, self.cols + 2 * self._pad), dtype=bool)
        self._stride = padded.shape[1]
        self._flat = padded.reshape(-1)
        self._cells = _view(self._flat)
        self._discs: dict[int, NDArray[np.int64]] = {}

    def _disc(self, radius: int) -> NDArray[np.int64]:
        """Flat-index offsets of the cells within ``radius`` cells of a centre."""
        disc = self._discs.get(radius)
        if disc is None:
            yy, xx = np.mgrid[-radius : radius + 1, -radius : radius + 1]
            inside = (xx * xx + yy * yy) <= radius * radius
            disc = np.asarray(yy[inside] * self._stride + xx[inside], dtype=np.int64)
            self._discs[radius] = disc
        return disc

    def taken(self, x: float, y: float) -> bool:
        row = int(y * self.scale + 0.5)
        col = int(x * self.scale + 0.5)
        if row < 0 or col < 0 or row >= self.rows or col >= self.cols:
            return True
        return bool(self._cells[(row + self._pad) * self._stride + col + self._pad])

    def _index(self, x: NDArray[np.float64], y: NDArray[np.float64]) -> NDArray[np.int64]:
        rows = (y * self.scale + 0.5).astype(np.int64)
        cols = (x * self.scale + 0.5).astype(np.int64)
        return (rows + self._pad) * self._stride + cols + self._pad

    def taken_many(self, x: NDArray[np.float64], y: NDArray[np.float64]) -> NDArray[np.bool_]:
        """:meth:`taken` for many points, all inside the image."""
        return self._flat[self._index(x, y)]

    def stamp(
        self, x: NDArray[np.float64], y: NDArray[np.float64], radius_px: NDArray[np.float64]
    ) -> None:
        """Mark a disc round every point (inside the image) of a line."""
        centres = self._index(x, y)
        radii = (radius_px * self.scale).astype(np.int64)
        for radius in np.unique(radii).tolist():
            cells = centres[radii == radius][:, None] + self._disc(radius)[None, :]
            self._flat[cells.reshape(-1)] = True


@dataclass(frozen=True)
class StreamlineSettings:
    """Tracing parameters for :func:`trace_streamlines`, in working pixels.

    Attributes
    ----------
    step_px : float
        Integration step length.
    test_ratio : float
        A line stops when it comes closer than ``test_ratio * spacing`` to
        another line (0 - 1; Jobard and Lefer's ``d_test / d_sep``).
    max_turn : float
        Largest direction change per step, in radians; sharper turns end the
        line (stops lines wiggling through noisy areas).
    min_length_px : float
        Lines shorter than this are dropped.
    max_length_px : float
        Longest line; 0 means no limit.
    angle_offset : float
        Radians added to the field direction (a crossing family).
    occupancy_scale : float
        Occupancy raster cells per working pixel.
    """

    step_px: float
    test_ratio: float = 0.6
    max_turn: float = math.radians(20.0)
    min_length_px: float = 4.0
    max_length_px: float = 0.0
    angle_offset: float = 0.0
    occupancy_scale: float = 2.0


def trace_streamlines(  # ruff: ignore[complex-structure]  # existing; split when next changed
    field: OrientationField,
    spacing_px: NDArray[np.float64],
    settings: StreamlineSettings,
    seed_order: NDArray[np.int64] | None = None,
) -> list[NDArray[np.float64]]:
    """Evenly spaced streamlines along an orientation field.

    Implements Jobard and Lefer's evenly spaced streamlines with a spacing
    that may change across the image: a line is integrated (second-order
    Runge-Kutta) both ways from its seed until it leaves the image, enters an
    area where ``spacing_px`` is 0 (inactive), turns too sharply, gets
    closer than ``test_ratio * spacing`` to an earlier line, or reaches its
    maximum length. New seeds are placed one spacing to either side of every
    accepted line; when they run out, the next free pixel in ``seed_order``
    starts a new line.

    Parameters
    ----------
    field : OrientationField
        Directions to follow.
    spacing_px : numpy.ndarray
        Wanted distance between neighbouring lines at each pixel, in pixels;
        0 (or less) where no line may run. Same shape as the field.
    settings : StreamlineSettings
        Tracing parameters.
    seed_order : numpy.ndarray | None
        Flat pixel indices to try as fallback seeds, in order. Default: all
        active pixels, darkest spacing (smallest) first.

    Returns
    -------
    list[numpy.ndarray]
        One ``(n, 2)`` array of ``(x, y)`` pixel coordinates per line.
    """
    height, width = spacing_px.shape
    if height < 2 or width < 2:
        return []
    active = spacing_px > 0.0
    if not active.any():
        return []
    step = max(0.05, settings.step_px)
    offset = settings.angle_offset
    cos_off, sin_off = math.cos(offset), math.sin(offset)
    doubled_c = np.cos(2.0 * field.angle)
    doubled_s = np.sin(2.0 * field.angle)
    sep = np.where(active, spacing_px, 0.0)
    # Single values are read from memoryviews: same numbers, a fraction of the
    # time of indexing the arrays.
    cos_at, sin_at, sep_at = _view(doubled_c), _view(doubled_s), _view(sep)
    widest = float(sep.max())
    scale = settings.occupancy_scale
    test_grid = _Occupancy((height, width), scale, settings.test_ratio * widest)
    seed_grid = _Occupancy((height, width), scale, widest)
    max_x, max_y = float(width - 1), float(height - 1)
    max_steps = (
        int(settings.max_length_px / step) if settings.max_length_px > 0.0 else 4 * (height + width)
    )
    cos_turn = math.cos(settings.max_turn)

    def spacing_at(x: float, y: float) -> float:
        return float(sep_at[int(y + 0.5), int(x + 0.5)])

    def direction(x: float, y: float, ref_x: float, ref_y: float) -> tuple[float, float]:
        x0, y0 = int(x), int(y)
        x1, y1 = min(x0 + 1, width - 1), min(y0 + 1, height - 1)
        fx, fy = x - x0, y - y0
        w00, w10 = (1.0 - fx) * (1.0 - fy), fx * (1.0 - fy)
        w01, w11 = (1.0 - fx) * fy, fx * fy
        c = (
            w00 * cos_at[y0, x0]
            + w10 * cos_at[y0, x1]
            + w01 * cos_at[y1, x0]
            + w11 * cos_at[y1, x1]
        )
        s = (
            w00 * sin_at[y0, x0]
            + w10 * sin_at[y0, x1]
            + w01 * sin_at[y1, x0]
            + w11 * sin_at[y1, x1]
        )
        theta = 0.5 * math.atan2(s, c)
        dx, dy = math.cos(theta), math.sin(theta)
        dx, dy = dx * cos_off - dy * sin_off, dx * sin_off + dy * cos_off
        if dx * ref_x + dy * ref_y < 0.0:
            return -dx, -dy
        return dx, dy

    def inside(x: float, y: float) -> bool:
        return 0.0 <= x <= max_x and 0.0 <= y <= max_y

    def walk(x: float, y: float, ref_x: float, ref_y: float) -> list[tuple[float, float]]:
        points: list[tuple[float, float]] = []
        own: dict[tuple[int, int], list[int]] = {}
        prev_x, prev_y = ref_x, ref_y
        for _ in range(max_steps):
            d1x, d1y = direction(x, y, prev_x, prev_y)
            if d1x * prev_x + d1y * prev_y < cos_turn:
                break
            mx, my = x + 0.5 * step * d1x, y + 0.5 * step * d1y
            if not inside(mx, my):
                break
            d2x, d2y = direction(mx, my, d1x, d1y)
            nx, ny = x + step * d2x, y + step * d2y
            if not inside(nx, ny):
                break
            local = spacing_at(nx, ny)
            if local <= 0.0 or test_grid.taken(nx, ny):
                break
            # The line must not run back into itself (loops around a vortex).
            limit = settings.test_ratio * local
            cell = (int(nx // max(limit, 1.0)), int(ny // max(limit, 1.0)))
            lag = len(points) - int(2.0 * limit / step) - 2
            hit = False
            for cx in (cell[0] - 1, cell[0], cell[0] + 1) if lag > 0 else ():
                for cy in (cell[1] - 1, cell[1], cell[1] + 1):
                    for index in own.get((cx, cy), ()):
                        if index < lag:
                            px, py = points[index]
                            if (px - nx) ** 2 + (py - ny) ** 2 < limit * limit:
                                hit = True
                                break
                    if hit:
                        break
                if hit:
                    break
            if hit:
                break
            own.setdefault(cell, []).append(len(points))
            points.append((nx, ny))
            prev_x, prev_y = d2x, d2y
            x, y = nx, ny
        return points

    def trace(sx: float, sy: float) -> NDArray[np.float64] | None:
        local = spacing_at(sx, sy)
        if local <= 0.0 or seed_grid.taken(sx, sy) or test_grid.taken(sx, sy):
            return None
        dx, dy = direction(sx, sy, 1.0, 0.0)
        forward = walk(sx, sy, dx, dy)
        backward = walk(sx, sy, -dx, -dy)
        points = [*reversed(backward), (sx, sy), *forward]
        if len(points) < 2:
            return None
        line = np.asarray(points, dtype=np.float64)
        length = float(np.hypot(*np.diff(line, axis=0).T).sum())
        if length < settings.min_length_px:
            return None
        return line

    def accept(line: NDArray[np.float64]) -> None:
        x, y = line[:, 0], line[:, 1]
        local = sep[(y + 0.5).astype(np.int64), (x + 0.5).astype(np.int64)]
        test_grid.stamp(x, y, settings.test_ratio * local)
        seed_grid.stamp(x, y, 0.98 * local)

    def free_seeds(order: NDArray[np.int64]) -> Iterator[tuple[float, float]]:
        """Yield fallback seeds in order, leaving out blocks of places already taken.

        Places are only ever added to the grids, so one that is taken when its
        block is looked up would be refused by ``trace`` later too.
        """
        for start in range(0, len(order), _SEED_BLOCK):
            rows, cols = np.divmod(order[start : start + _SEED_BLOCK], width)
            x, y = cols.astype(np.float64), rows.astype(np.float64)
            free = ~(seed_grid.taken_many(x, y) | test_grid.taken_many(x, y))
            yield from zip(x[free].tolist(), y[free].tolist(), strict=True)

    if seed_order is None:
        flat = np.flatnonzero(active.ravel())
        seed_order = flat[np.argsort(sep.ravel()[flat], kind="stable")]

    lines: list[NDArray[np.float64]] = []
    queue: list[tuple[float, float]] = []
    fallback = free_seeds(np.asarray(seed_order, dtype=np.int64))
    while True:
        line = None
        while queue and line is None:
            sx, sy = queue.pop()
            line = trace(sx, sy)
        if line is None:
            for sx, sy in fallback:
                line = trace(sx, sy)
                if line is not None:
                    break
        if line is None:
            break
        accept(line)
        lines.append(line)
        # Seeds one spacing to each side, at a few points along the line.
        stride = max(1, len(line) // max(1, int(len(line) * step / 4.0)))
        for index in range(len(line) - 1, -1, -stride):
            x, y = float(line[index, 0]), float(line[index, 1])
            local = spacing_at(x, y)
            nxt = line[min(index + 1, len(line) - 1)] - line[max(index - 1, 0)]
            norm = math.hypot(float(nxt[0]), float(nxt[1]))
            if norm <= 0.0:
                continue
            px, py = -float(nxt[1]) / norm, float(nxt[0]) / norm
            for side in (1.0, -1.0):
                qx, qy = x + side * local * px, y + side * local * py
                if inside(qx, qy):
                    queue.append((qx, qy))
    return lines


__all__ = [
    "OrientationField",
    "StreamlineSettings",
    "orientation_field",
    "structure_tensor",
    "tensor_orientation",
    "trace_streamlines",
]
