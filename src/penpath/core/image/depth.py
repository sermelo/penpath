"""Optional depth maps: a second input that tells what is near and what is far.

A depth map is a greyscale image the same shape as the photo, **near = white**,
far = black (8- or 16-bit PNG, or any greyscale image). penpath does not make
depth maps itself; any monocular depth tool can (for example Depth Anything V2
Small, Apache-2.0). Everything that uses depth is optional and off unless a
depth map is given.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PIL import Image

ASPECT_TOLERANCE = 0.02
"""Largest relative difference between the photo's and the depth map's aspect ratio."""


class DepthMapError(ValueError):
    """The depth map cannot be read or does not match the image."""


def load_depth(path: str | Path, size: tuple[int, int]) -> NDArray[np.float64]:
    """Read a depth map and resize it to ``size``, as floats 0 (far) - 1 (near).

    The map is stretched to its own full range, so only the order of depths
    matters, not the tool's units.

    Parameters
    ----------
    path : str | Path
        Depth map file (near = white).
    size : tuple[int, int]
        ``(width, height)`` of the image it belongs to.

    Returns
    -------
    numpy.ndarray
        ``(height, width)`` array in ``[0, 1]``.

    Raises
    ------
    DepthMapError
        If the file cannot be read, or its aspect ratio differs from the
        image's by more than :data:`ASPECT_TOLERANCE` (a map made from a
        different or cropped image).
    """
    file = Path(path)
    if str(path) == "auto":
        raise DepthMapError(
            "depth=auto is resolved by `penpath convert` (or `penpath.api.convert`); "
            "elsewhere pass a depth map file, e.g. from `penpath depth`"
        )
    try:
        with Image.open(file) as opened:
            depth_image = opened.copy()
    except (OSError, ValueError) as error:
        raise DepthMapError(f"cannot read depth map {file}: {error}") from error
    width, height = size
    map_width, map_height = depth_image.size
    if width <= 0 or height <= 0:
        raise DepthMapError(f"image size must be positive, got {size}")
    aspect, map_aspect = width / height, map_width / map_height
    if abs(map_aspect / aspect - 1.0) > ASPECT_TOLERANCE:
        raise DepthMapError(
            f"depth map {file} is {map_width}x{map_height} px, which does not match the "
            f"image's shape ({width}x{height} px); make the depth map from the same image"
        )
    if depth_image.mode in ("RGB", "RGBA", "LA", "P"):
        depth_image = depth_image.convert("L")
    values = np.asarray(depth_image, dtype=np.float32)
    resized = Image.fromarray(values).resize((width, height), Image.Resampling.BILINEAR)
    depth = np.asarray(resized, dtype=np.float64)
    low, high = float(depth.min()), float(depth.max())
    if high - low <= 0.0:
        return np.zeros((height, width), dtype=np.float64)
    return (depth - low) / (high - low)


def _otsu(values: NDArray[np.float64]) -> float:
    """Otsu threshold of values in ``[0, 1]``."""
    hist, edges = np.histogram(values, bins=256, range=(0.0, 1.0))
    centres = (edges[:-1] + edges[1:]) / 2.0
    below = np.cumsum(hist).astype(np.float64)
    above = below[-1] - below
    moment = np.cumsum(hist * centres)
    mean_below = moment / np.maximum(below, 1.0)
    mean_above = (moment[-1] - moment) / np.maximum(above, 1.0)
    score = below * above * (mean_below - mean_above) ** 2
    # Every split inside an empty gap scores the same: take the middle of the
    # tied run, not its first bin (which would hug the far values).
    tied = np.flatnonzero(score >= score.max() * (1.0 - 1e-9))
    return float((edges[tied[0] + 1] + edges[tied[-1] + 1]) / 2.0)


def subject_mask(depth: NDArray[np.float64], softness: float = 0.03) -> NDArray[np.float64]:
    """Soft mask of the near subject: 1 near, 0 far.

    The split is Otsu's threshold on the depth values; ``softness`` (in depth
    units) sets how gradually the mask goes from 0 to 1 around it, and a light
    blur (about 1/300 of the image) keeps the outline from looking cut out.

    Parameters
    ----------
    depth : numpy.ndarray
        Depth in ``[0, 1]``, near = 1.
    softness : float
        Width of the transition in depth units, > 0.

    Returns
    -------
    numpy.ndarray
        Same shape as ``depth``, values in ``[0, 1]``.
    """
    from skimage.filters import gaussian

    threshold = _otsu(depth)
    near = 1.0 / (1.0 + np.exp(-(depth - threshold) / max(softness, 1e-6)))
    sigma = max(depth.shape) / 300.0
    smooth = gaussian(near, sigma=sigma, preserve_range=True)  # type: ignore[no-untyped-call]
    return np.clip(np.asarray(smooth, dtype=np.float64), 0.0, 1.0)


def limit_slope(depth: NDArray[np.float64], max_slope: float) -> NDArray[np.float64]:
    """Depth whose slope is at most ``max_slope`` per pixel.

    The gradient is capped at ``max_slope`` (depth units per pixel) and the
    depth rebuilt from it by a Poisson solve with mirrored edges (DCT), so the
    result's slope stays within about 10 % of the cap. Gentle relief inside
    a surface is kept; a jump at a silhouette, which spans only a pixel or
    two, keeps only ``max_slope`` per pixel of its height, so the subject's
    own relief stays and its step off the background mostly goes. Lines
    shifted by the result never fold back or bunch up at silhouettes.

    Parameters
    ----------
    depth : numpy.ndarray
        2-D depth.
    max_slope : float
        Largest gradient magnitude kept, > 0.

    Returns
    -------
    numpy.ndarray
        Same shape, minimum 0.
    """
    result = depth
    for _ in range(_SLOPE_PASSES):
        result = _capped_poisson(result, max_slope)
        if _max_slope(result) <= max_slope * 1.1:
            break
    return result - float(result.min())


_SLOPE_PASSES = 6
"""Cap-and-rebuild passes: a capped gradient is not an exact gradient, so one
Poisson solve can overshoot the cap a little; repeating converges."""


def _forward_gradient(
    depth: NDArray[np.float64],
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    grad_x = np.zeros_like(depth)
    grad_y = np.zeros_like(depth)
    grad_x[:, :-1] = np.diff(depth, axis=1)
    grad_y[:-1, :] = np.diff(depth, axis=0)
    return grad_x, grad_y


def _max_slope(depth: NDArray[np.float64]) -> float:
    grad_y, grad_x = np.gradient(depth)
    return float(np.hypot(grad_x, grad_y).max())


def _capped_poisson(depth: NDArray[np.float64], max_slope: float) -> NDArray[np.float64]:
    """One pass: cap the gradient, rebuild the depth by a Neumann Poisson solve."""
    from scipy.fft import dctn, idctn  # type: ignore[import-untyped]

    # Forward differences for the gradient and backward ones for its
    # divergence give exactly the 5-point Laplacian that the DCT inverts.
    grad_x, grad_y = _forward_gradient(depth)
    magnitude = np.hypot(grad_x, grad_y)
    factor = np.minimum(1.0, max_slope / np.maximum(magnitude, 1e-12))
    grad_x, grad_y = grad_x * factor, grad_y * factor
    divergence = grad_x.copy()
    divergence[:, 1:] -= grad_x[:, :-1]
    divergence += grad_y
    divergence[1:, :] -= grad_y[:-1, :]
    height, width = depth.shape
    spectrum = dctn(divergence, type=2, norm="ortho")
    eigen_y = 2.0 * np.cos(np.pi * np.arange(height) / height) - 2.0
    eigen_x = 2.0 * np.cos(np.pi * np.arange(width) / width) - 2.0
    denominator = eigen_y[:, None] + eigen_x[None, :]
    denominator[0, 0] = 1.0
    spectrum = spectrum / denominator
    spectrum[0, 0] = 0.0
    return np.asarray(idctn(spectrum, type=2, norm="ortho"), dtype=np.float64)


__all__ = ["ASPECT_TOLERANCE", "DepthMapError", "limit_slope", "load_depth", "subject_mask"]
