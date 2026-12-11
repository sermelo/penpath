"""Edge-preserving smoothing with the guided filter (#238).

The guided filter (He, Sun and Tang, "Guided Image Filtering", 2010) fits, in
every window, a straight line from the guide's values to the output. Where
the window is flat (variance well below ``eps``) the line is flat and the
window is averaged; where it holds an edge (variance well above ``eps``) the
line follows the guide and the edge stays. With the image as its own guide
it is an edge-preserving blur like the bilateral filter, but its cost does
not depend on the radius and it does not leave the bilateral filter's
gradient-reversal halos.

:func:`guided_smooth` works on an array (the drawing styles use it on their
darkness maps); :func:`guided` is the ``-f guided`` filter step.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from scipy import ndimage  # type: ignore[import-untyped]

from penpath.core.image.kernel import per_channel

MAX_RADIUS = 50
"""Largest window radius of the ``guided`` filter, in working-image pixels."""


def guided_smooth(image: NDArray[np.float64], radius: int, eps: float) -> NDArray[np.float64]:
    """Edge-preserving blur: the guided filter with the image as guide.

    Parameters
    ----------
    image : numpy.ndarray
        2-D array, any range (``eps`` is in the same units squared).
    radius : int
        Window radius in pixels (window side ``2 * radius + 1``).
    eps : float
        Variance below which a window is smoothed flat.

    Returns
    -------
    numpy.ndarray
        Smoothed array, same shape.
    """

    def mean(values: NDArray[np.float64]) -> NDArray[np.float64]:
        return np.asarray(ndimage.uniform_filter(values, 2 * radius + 1, mode="reflect"))

    local = mean(image)
    variance = mean(image * image) - local * local
    gain = variance / (variance + eps)
    return mean(gain) * image + mean(local - gain * local)


def guided(image: Image.Image, radius: int = 4, eps: float = 0.01) -> Image.Image:
    """Smooth texture and noise away while keeping edges (guided filter).

    Flat areas (skin, sky, a wall) lose grain and fine texture, so hatching
    draws calm tone there instead of scattered marks; outlines stay sharp.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image; colour channels are filtered separately, alpha is kept.
    radius : int
        Window radius in working-image pixels, 1 - 50. Texture smaller than
        the window is smoothed.
    eps : float
        0.0001 - 1: how strong an edge must be to stay, as a variance of
        brightness on a 0 - 1 scale. 0.01 keeps edges of about 0.1 (a tenth
        of black to white); larger values smooth stronger edges too.

    Returns
    -------
    PIL.Image.Image
        Smoothed image in the input's mode.

    Raises
    ------
    ValueError
        If a setting is out of range.
    """
    if not 1 <= radius <= MAX_RADIUS:
        raise ValueError(f"radius must be in [1, {MAX_RADIUS}], got {radius}")
    if not 0.0001 <= eps <= 1.0:
        raise ValueError(f"eps must be in [0.0001, 1], got {eps}")
    return per_channel(image, lambda c: 255.0 * guided_smooth(c / 255.0, int(radius), eps))


__all__ = ["MAX_RADIUS", "guided", "guided_smooth"]
