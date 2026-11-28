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

import numpy as np
from numpy.typing import NDArray
from skimage.filters import gaussian

_EPS = 1e-9
_FILL_TAKEOVER = 0.1
"""Filled-direction confidence from which the default angle no longer mixes in."""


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
        """Unit direction at a point, bilinearly interpolated.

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


__all__ = [
    "OrientationField",
    "orientation_field",
    "structure_tensor",
    "tensor_orientation",
]
