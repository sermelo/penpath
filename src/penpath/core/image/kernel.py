"""Convolution-kernel filter: sharpen, edges, relief and directional blur (#238).

One filter, ``kernel``, applies either a named kernel or a matrix written by
the user. Kernels come in two kinds, told apart by the sum of their weights:

* **Tone kernels** (weights add up to something other than zero: sharpen,
  unsharp mask, motion blur, emboss, most custom matrices) give a new image.
  The result is blended with the input by ``mix``: 0 keeps the input, 1 is the
  plain kernel result, above 1 pushes further (a stronger sharpen).
* **Edge kernels** (weights add up to zero: Laplacian, Laplacian of Gaussian,
  difference of Gaussians, Sobel, Prewitt, Scharr, zero-sum custom matrices)
  give an edge strength. Edges are drawn dark on white: with
  ``keep_image=True`` (default) they darken the input, so a drawing style
  traces the edges more strongly; with ``keep_image=False`` the result is the
  edge map alone, a line drawing to feed contour or outline styles. ``mix``
  scales how dark the edges get and ``gain`` how strong an edge must be to
  reach full black.

The kernel is applied by correlation (the matrix as written, not flipped),
with mirrored borders, to every channel separately.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from scipy import ndimage  # type: ignore[import-untyped]

Array = NDArray[np.float64]

_LAPLACIAN = np.array([[0, 1, 0], [1, -4, 1], [0, 1, 0]], dtype=np.float64)
_SHARPEN = np.array([[0, -1, 0], [-1, 5, -1], [0, -1, 0]], dtype=np.float64)
_DERIVATIVES = {
    "sobel": np.array([[-1, 0, 1], [-2, 0, 2], [-1, 0, 1]], dtype=np.float64) / 4.0,
    "prewitt": np.array([[-1, 0, 1], [-1, 0, 1], [-1, 0, 1]], dtype=np.float64) / 3.0,
    "scharr": np.array([[-3, 0, 3], [-10, 0, 10], [-3, 0, 3]], dtype=np.float64) / 16.0,
}
_DOG_RATIO = 1.6
MAX_KERNEL_SIZE = 9
"""Largest side of a custom matrix, in pixels."""
_MAX_MOTION = 51


def parse_matrix(text: str) -> Array:
    """Parse a matrix written as rows separated by ``;`` and values by spaces.

    Parameters
    ----------
    text : str
        For example ``"0 -1 0; -1 5 -1; 0 -1 0"``. Commas are not accepted
        because ``-f`` uses them between filter settings.

    Returns
    -------
    numpy.ndarray
        The square matrix, odd-sized, 1x1 to 9x9.

    Raises
    ------
    ValueError
        If the text is not a square, odd-sized matrix of numbers.
    """
    rows = [row.split() for row in text.strip().split(";") if row.strip()]
    if not rows:
        raise ValueError("kernel matrix is empty")
    if any(len(row) != len(rows) for row in rows):
        raise ValueError(f"kernel matrix must be square (rows ';', values spaces), got {text!r}")
    try:
        matrix = np.array([[float(value) for value in row] for row in rows], dtype=np.float64)
    except ValueError as e:
        raise ValueError(f"kernel matrix must hold numbers, got {text!r}") from e
    size = matrix.shape[0]
    if size % 2 == 0 or size > MAX_KERNEL_SIZE:
        raise ValueError(
            f"kernel matrix side must be odd and at most {MAX_KERNEL_SIZE}, got {size}"
        )
    if not np.all(np.isfinite(matrix)):
        raise ValueError("kernel matrix values must be finite")
    return matrix


def _motion_matrix(length: int, angle: float) -> Array:
    """Build a normalised line of ``length`` pixels at ``angle`` degrees (0 = horizontal)."""
    size = length if length % 2 else length + 1
    matrix = np.zeros((size, size))
    centre = size // 2
    radians = np.deg2rad(angle)
    for step in np.linspace(-(length - 1) / 2.0, (length - 1) / 2.0, 4 * length):
        col = round(centre + float(step) * float(np.cos(radians)))
        row = round(centre - float(step) * float(np.sin(radians)))
        matrix[row, col] = 1.0
    return np.asarray(matrix / matrix.sum(), dtype=np.float64)


def _gradient(channel: Array, name: str) -> tuple[Array, Array]:
    base = _DERIVATIVES[name]
    return (
        ndimage.correlate(channel, base, mode="mirror"),
        ndimage.correlate(channel, base.T, mode="mirror"),
    )


def _named_edge(channel: Array, name: str, sigma: float) -> Array | None:
    """Edge response of a named edge kernel, or None if ``name`` is a tone kernel."""
    if name == "laplacian":
        return np.asarray(ndimage.correlate(channel, _LAPLACIAN, mode="mirror"))
    if name == "log":
        return np.asarray(ndimage.gaussian_laplace(channel, sigma, mode="mirror") * sigma**2)
    if name == "dog":
        return np.asarray(
            ndimage.gaussian_filter(channel, sigma, mode="mirror")
            - ndimage.gaussian_filter(channel, _DOG_RATIO * sigma, mode="mirror")
        )
    if name in _DERIVATIVES:
        gx, gy = _gradient(channel, name)
        return np.asarray(np.hypot(gx, gy))
    return None


def _named_tone(channel: Array, name: str, sigma: float, size: int, angle: float) -> Array:
    if name == "sharpen":
        return np.asarray(ndimage.correlate(channel, _SHARPEN, mode="mirror"))
    if name == "unsharp":
        blurred = ndimage.gaussian_filter(channel, sigma, mode="mirror")
        return np.asarray(2.0 * channel - blurred)
    if name == "motion_blur":
        return np.asarray(ndimage.correlate(channel, _motion_matrix(size, angle), mode="mirror"))
    # emboss: light from ``angle`` (0 = from the left), relief around mid grey
    gx, gy = _gradient(ndimage.gaussian_filter(channel, sigma * 0.5, mode="mirror"), "sobel")
    radians = np.deg2rad(angle)
    return np.asarray(128.0 + 2.0 * (np.cos(radians) * gx - np.sin(radians) * gy))


NAMED_KERNELS: dict[str, str] = {
    "sharpen": "3x3 sharpen (centre 5, neighbours -1)",
    "unsharp": "unsharp mask: the image plus its difference from a Gaussian blur (sigma)",
    "motion_blur": "blur along a line of `size` pixels at `angle` degrees",
    "emboss": "relief lit from `angle` degrees (0 = from the left), around mid grey",
    "laplacian": "edges: 3x3 Laplacian",
    "log": "edges: Laplacian of Gaussian (sigma)",
    "dog": "edges: difference of Gaussians (sigma and 1.6 sigma)",
    "sobel": "edges: Sobel gradient magnitude",
    "prewitt": "edges: Prewitt gradient magnitude",
    "scharr": "edges: Scharr gradient magnitude",
}
"""Built-in kernels for ``kernel:name=...``, with a short description."""
_EDGE_NAMES = frozenset({"laplacian", "log", "dog", "sobel", "prewitt", "scharr"})


def kernel(
    image: Image.Image,
    name: str = "",
    matrix: str = "",
    mix: float = 1.0,
    sigma: float = 1.0,
    size: int = 9,
    angle: float = 0.0,
    gain: float = 1.0,
    normalize: bool = True,
    keep_image: bool = True,
) -> Image.Image:
    """Apply a convolution kernel: a named one or a matrix of your own.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image; every colour channel is filtered on its own, alpha is kept.
    name : str
        A kernel from :data:`NAMED_KERNELS`. Give ``name`` or ``matrix``.
    matrix : str
        A square, odd-sized matrix up to 9x9: rows separated by ``;``, values
        by spaces, e.g. ``"0 -1 0; -1 5 -1; 0 -1 0"``. Weights that add up to
        zero make it an edge kernel.
    mix : float
        0 - 3. Tone kernels: blend from the input (0) to the kernel result (1)
        and beyond. Edge kernels: how dark full-strength edges are (0 - 1
        useful, values above 1 clip). Default 1.
    sigma : float
        Gaussian width in pixels for ``unsharp``, ``log``, ``dog`` and the
        ``emboss`` smoothing; 0.3 - 20. Default 1.
    size : int
        ``motion_blur`` length in pixels, 2 - 51. Default 9.
    angle : float
        Direction in degrees for ``motion_blur`` and ``emboss``.
    gain : float
        Edge kernels: multiplies the edge strength before it is drawn (an
        edge of ``255 / gain`` grey levels reaches full darkness). 0.1 - 20.
    normalize : bool
        Custom tone matrices are divided by the sum of their weights, so the
        image keeps its brightness. Default True.
    keep_image : bool
        Edge kernels: darken the input along edges (True, default), or give
        the edge map alone, dark lines on white (False).

    Returns
    -------
    PIL.Image.Image
        Filtered image in the input's mode.

    Raises
    ------
    ValueError
        If neither or both of ``name`` and ``matrix`` are given, the name is
        unknown, the matrix cannot be parsed, or a setting is out of range.
    """
    if bool(name) == bool(matrix):
        raise ValueError("kernel needs exactly one of name=... or matrix=...")
    if name and name not in NAMED_KERNELS:
        raise ValueError(f"unknown kernel {name!r}; choose from {', '.join(NAMED_KERNELS)}")
    if not 0.0 <= mix <= 3.0:
        raise ValueError(f"mix must be in [0, 3], got {mix}")
    if not 0.3 <= sigma <= 20.0:
        raise ValueError(f"sigma must be in [0.3, 20], got {sigma}")
    if not 2 <= size <= _MAX_MOTION:
        raise ValueError(f"size must be in [2, {_MAX_MOTION}], got {size}")
    if not 0.1 <= gain <= 20.0:
        raise ValueError(f"gain must be in [0.1, 20], got {gain}")
    custom = parse_matrix(matrix) if matrix else None
    edge_kernel = name in _EDGE_NAMES or (custom is not None and abs(float(custom.sum())) < 1e-9)
    if custom is not None and not edge_kernel and normalize:
        custom = custom / float(custom.sum())

    def apply(channel: Array) -> Array:
        if edge_kernel:
            if custom is not None:
                response = ndimage.correlate(channel, custom, mode="mirror")
            else:
                found = _named_edge(channel, name, sigma)
                assert found is not None
                response = found
            strength = np.clip(gain * np.abs(response) / 255.0, 0.0, 1.0)
            darkening = np.clip(mix * strength, 0.0, 1.0)
            base = channel if keep_image else np.full_like(channel, 255.0)
            return np.asarray(base * (1.0 - darkening))
        if custom is not None:
            result = ndimage.correlate(channel, custom, mode="mirror")
        else:
            result = _named_tone(channel, name, sigma, size, angle)
        return np.asarray(channel + mix * (result - channel))

    return per_channel(image, apply)


def per_channel(image: Image.Image, apply: Callable[[Array], Array]) -> Image.Image:
    """Apply ``apply`` to every colour channel (alpha kept); return the input's mode."""
    source = image if image.mode in ("L", "RGB", "RGBA", "LA") else image.convert("RGB")
    data = np.asarray(source, dtype=np.float64)
    if data.ndim == 2:
        out = apply(data)
    else:
        colours = data.shape[2] - (1 if source.mode in ("RGBA", "LA") else 0)
        channels = [apply(data[..., i]) for i in range(colours)]
        channels += [data[..., i] for i in range(colours, data.shape[2])]
        out = np.stack(channels, axis=2)
    result = Image.fromarray(np.clip(np.rint(out), 0, 255).astype(np.uint8))
    return result if result.mode == image.mode else result.convert(image.mode)


__all__ = ["MAX_KERNEL_SIZE", "NAMED_KERNELS", "kernel", "parse_matrix", "per_channel"]
