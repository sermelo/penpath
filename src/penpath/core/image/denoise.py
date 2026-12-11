"""Remove photo noise and grain before drawing (#270).

High-ISO phone shots and dim indoor photos carry grain that styles with fine
feature lines (``pen_and_ink``, ``contour``, ``edge_sketch``) turn into
scribbles. :func:`denoise` is non-local means (Buades, Coll and Morel 2005):
each pixel becomes a weighted mean of pixels whose surrounding 5 x 5 patch
looks alike, so repeated texture and edges survive while random grain
averages away.

Its strength follows the noise measured in the photo itself
(:func:`estimate_noise`, Immerkaer's fast method), so a clean photo is left
almost as it is and the filter can be used whenever a photo looks grainy.
Colour photos are filtered in CIE Lab, the colour channels ``chroma`` times
harder than lightness: colour blotches are the most visible part of camera
noise and the eye barely misses colour detail.

On the #249 test photos (grain sigma 18 of 255, JPEG quality 70) it took
``pen_and_ink``'s short marks from 2176 to 759 over four photos (the clean
originals give 1139, SCUNet 948) in about 2 s per 900 px photo, with no model.
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from scipy import ndimage  # type: ignore[import-untyped]

_LAPLACIAN_DIFF = np.array([[1.0, -2.0, 1.0], [-2.0, 4.0, -2.0], [1.0, -2.0, 1.0]])
_EDGE_SHARE = 0.1  # share of strongest-gradient pixels left out of the noise estimate
_H_PER_SIGMA = 0.8  # NL-means filtering parameter h per estimated sigma (scikit-image's advice)


def estimate_noise(channel: NDArray[np.float64]) -> float:
    """Estimate the standard deviation of white noise in one channel.

    Immerkaer's method ("Fast noise variance estimation", 1996): a 3 x 3
    difference of Laplacians cancels smooth image structure and keeps noise;
    the mean absolute response times ``sqrt(pi / 2) / 6`` is sigma. The 10 %
    of pixels with the strongest gradient are left out, so edges and texture
    are not counted as noise.

    Parameters
    ----------
    channel : numpy.ndarray
        2-D array, any range (sigma comes out in the same units).

    Returns
    -------
    float
        Estimated noise sigma; 0 for images smaller than 3 x 3.
    """
    if channel.ndim != 2 or min(channel.shape) < 3:
        return 0.0
    response = ndimage.convolve(channel, _LAPLACIAN_DIFF, mode="reflect")[1:-1, 1:-1]
    gradient = np.hypot(ndimage.sobel(channel, axis=0), ndimage.sobel(channel, axis=1))[1:-1, 1:-1]
    keep = gradient <= np.quantile(gradient, 1.0 - _EDGE_SHARE)
    if not keep.any():
        return 0.0
    return float(math.sqrt(math.pi / 2.0) / 6.0 * np.mean(np.abs(response[keep])))


def _nl_means(channel: NDArray[np.float64], strength: float) -> NDArray[np.float64]:
    """Non-local means of one channel with h set from its own noise level."""
    sigma = estimate_noise(channel)
    if sigma <= 0.0 or strength <= 0.0:
        return channel
    from skimage.restoration import denoise_nl_means

    out = denoise_nl_means(
        channel,
        h=_H_PER_SIGMA * strength * sigma,
        sigma=sigma,
        patch_size=5,
        patch_distance=6,
        fast_mode=True,
    )
    return np.asarray(out, dtype=np.float64)


def denoise(image: Image.Image, strength: float = 1.0, chroma: float = 2.0) -> Image.Image:
    """Remove noise and grain, as strongly as the photo needs (non-local means).

    Parameters
    ----------
    image : PIL.Image.Image
        Input image in any mode; alpha is kept.
    strength : float
        0 - 3 (default 1). Scales the filtering relative to the noise measured
        in the photo: 1 removes typical camera grain, 2 - 3 also flattens fine
        texture, 0 leaves the image unchanged.
    chroma : float
        1 - 5 (default 2): how much harder colour noise is filtered than
        lightness noise (CIE Lab a*/b* against L*). Ignored for grey images.

    Returns
    -------
    PIL.Image.Image
        The denoised image, same mode and size.

    Raises
    ------
    ValueError
        If a setting is out of range.
    """
    if not 0.0 <= strength <= 3.0:
        raise ValueError(f"strength must be in [0, 3], got {strength}")
    if not 1.0 <= chroma <= 5.0:
        raise ValueError(f"chroma must be in [1, 5], got {chroma}")
    if strength <= 0.0:
        return image.copy()
    from skimage import color

    source = image if image.mode in ("L", "LA", "RGB", "RGBA") else image.convert("RGBA")
    data = np.asarray(source, dtype=np.float64) / 255.0
    if data.ndim == 2:
        out = _nl_means(data, strength)
    else:
        colours = 1 if source.mode == "LA" else 3
        alpha = data[..., colours:]
        if colours == 1:
            filtered = _nl_means(data[..., 0], strength)[..., None]
        else:
            lab = np.asarray(color.rgb2lab(data[..., :3]), dtype=np.float64)
            for index, factor in ((0, 1.0), (1, chroma), (2, chroma)):
                lab[..., index] = _nl_means(lab[..., index], strength * factor)
            filtered = np.asarray(color.lab2rgb(lab), dtype=np.float64)
        out = np.concatenate([filtered, alpha], axis=2)
    result = Image.fromarray(np.clip(np.rint(out * 255.0), 0, 255).astype(np.uint8))
    return result if result.mode == image.mode else result.convert(image.mode)


__all__ = ["denoise", "estimate_noise"]
