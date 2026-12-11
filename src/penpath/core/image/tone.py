"""Tone filters: levels, S-curve, channel mix and shadows/highlights (#238).

Photo-editing steps that change how dark each part of the picture is before a
drawing style turns darkness into lines:

* :func:`levels`: black and white points plus a gamma, as in an image editor.
* :func:`curve`: an S-curve (more mid-tone contrast) or its inverse (flatter).
* :func:`channel_mix`: colour to grey with chosen channel weights, like a
  colour filter in black-and-white photography (a red filter darkens a blue
  sky and lightens skin). Put it first: with ``-f`` there is no automatic
  grayscale step before it. ``filter=auto`` picks the weights itself so that
  colours that differ stay different in grey (:func:`auto_mix_weights`).
* :func:`shadows_highlights`: open up dark areas and/or recover light ones,
  judged on a blurred copy so fine detail keeps its contrast.

All work on 8-bit images; colour images keep their mode except for
``channel_mix``, which returns greyscale.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from scipy import ndimage  # type: ignore[import-untyped]

from penpath.core.image.kernel import per_channel

Array = NDArray[np.float64]

CHANNEL_FILTERS: dict[str, tuple[float, float, float]] = {
    "red": (0.80, 0.20, 0.00),
    "orange": (0.60, 0.35, 0.05),
    "yellow": (0.45, 0.45, 0.10),
    "green": (0.20, 0.70, 0.10),
    "blue": (0.10, 0.30, 0.60),
}
"""Channel weights of the named ``channel_mix`` filters, as in black-and-white photography."""

LUMINANCE = (0.299, 0.587, 0.114)
"""The usual luminance weights (ITU-R BT.601), ``channel_mix``'s defaults."""

_AUTO_SIZE = 64
_AUTO_STEP = 10
_AUTO_SIGMA = 0.05


def auto_mix_weights(image: Image.Image, seed: int = 0) -> tuple[float, float, float]:
    """Channel weights that keep colour differences as grey differences.

    Contrast-preserving decolourisation (Lu, Xu and Jia, "Real-time contrast
    preserving decolorization", 2012): on a 64 x 64 copy, every pixel is
    paired with its right and lower neighbours and with one random pixel; for
    each candidate mix (non-negative weights adding up to 1, in steps of 0.1)
    the grey difference of each pair is compared with its colour difference,
    and the mix that matches best, with either sign, wins. A yellow flower on
    green leaves, the same luminance, gets a red-heavy mix that keeps them
    apart. Photos often get a single channel.

    Parameters
    ----------
    image : PIL.Image.Image
        Colour image.
    seed : int
        Seed of the random pairs.

    Returns
    -------
    tuple of float
        ``(red, green, blue)`` weights adding up to 1.
    """
    small = image.convert("RGB").resize((_AUTO_SIZE, _AUTO_SIZE), Image.Resampling.BILINEAR)
    rgb = np.asarray(small, dtype=np.float64).reshape(-1, 3) / 255.0
    count = rgb.shape[0]
    index = np.arange(count).reshape(_AUTO_SIZE, _AUTO_SIZE)
    random_pair = np.random.default_rng(seed).permutation(count)
    first = np.concatenate([index[:, :-1].ravel(), index[:-1, :].ravel(), np.arange(count)])
    second = np.concatenate([index[:, 1:].ravel(), index[1:, :].ravel(), random_pair])
    colour_step = rgb[first] - rgb[second]
    colour_contrast = np.linalg.norm(colour_step, axis=1)[:, None]
    n = _AUTO_STEP
    candidates = np.array(
        [(r / n, g / n, (n - r - g) / n) for r in range(n + 1) for g in range(n + 1 - r)]
    )
    grey_step = colour_step @ candidates.T
    two_var = 2.0 * _AUTO_SIGMA**2
    likelihood = np.exp(-((grey_step - colour_contrast) ** 2) / two_var) + np.exp(
        -((grey_step + colour_contrast) ** 2) / two_var
    )
    energy = -np.log(likelihood + 1e-300).sum(axis=0)
    red, green, blue = candidates[int(np.argmin(energy))]
    return float(red), float(green), float(blue)


def levels(image: Image.Image, black: int = 0, white: int = 255, gamma: float = 1.0) -> Image.Image:
    """Map ``black`` to black and ``white`` to white, with a mid-tone gamma.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image.
    black, white : int
        Input levels that become pure black and pure white, 0 - 255,
        ``black < white``. Tones outside are clipped.
    gamma : float
        Mid-tone gamma, 0.1 - 10; above 1 lightens the mid-tones, below 1
        darkens them (the middle slider of an image editor's levels).

    Returns
    -------
    PIL.Image.Image
        Adjusted image in the input's mode.

    Raises
    ------
    ValueError
        If a setting is out of range.
    """
    if not 0 <= black < white <= 255:
        raise ValueError(f"levels needs 0 <= black < white <= 255, got {black} and {white}")
    if not 0.1 <= gamma <= 10.0:
        raise ValueError(f"gamma must be in [0.1, 10], got {gamma}")
    span = float(white - black)
    return per_channel(
        image,
        lambda c: 255.0 * np.clip((c - black) / span, 0.0, 1.0) ** (1.0 / gamma),
    )


def curve(image: Image.Image, strength: float = 0.5, midpoint: float = 0.5) -> Image.Image:
    """Apply an S-curve around ``midpoint``: more contrast in the mid-tones.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image.
    strength : float
        -1 - 1. Positive: S-curve (mid-tones spread, shadows and highlights
        compressed). Negative: the inverse, a flatter picture. 0 is no change.
    midpoint : float
        Brightness (0 - 1) that stays where it is, 0.05 - 0.95.

    Returns
    -------
    PIL.Image.Image
        Adjusted image in the input's mode.

    Raises
    ------
    ValueError
        If a setting is out of range.
    """
    if not -1.0 <= strength <= 1.0:
        raise ValueError(f"strength must be in [-1, 1], got {strength}")
    if not 0.05 <= midpoint <= 0.95:
        raise ValueError(f"midpoint must be in [0.05, 0.95], got {midpoint}")
    exponent = 1.0 + 3.0 * abs(strength)

    def s_curve(c: Array) -> Array:
        x = c / 255.0
        low = x < midpoint
        below = np.where(low, x / midpoint, 0.0)
        above = np.where(low, 0.0, (1.0 - x) / (1.0 - midpoint))
        if strength >= 0:
            bent_low = midpoint * below**exponent
            bent_high = 1.0 - (1.0 - midpoint) * above**exponent
        else:
            bent_low = midpoint * below ** (1.0 / exponent)
            bent_high = 1.0 - (1.0 - midpoint) * above ** (1.0 / exponent)
        return np.asarray(255.0 * np.where(low, bent_low, bent_high), dtype=np.float64)

    return per_channel(image, s_curve)


def channel_mix(
    image: Image.Image,
    filter: str = "",
    red: float = LUMINANCE[0],
    green: float = LUMINANCE[1],
    blue: float = LUMINANCE[2],
    strength: float = 1.0,
) -> Image.Image:
    """Turn a colour image grey with chosen channel weights.

    Parameters
    ----------
    image : PIL.Image.Image
        Colour input (greyscale input is returned as it is).
    filter : str
        A named filter from :data:`CHANNEL_FILTERS` (``red``, ``orange``,
        ``yellow``, ``green``, ``blue``), or ``auto`` for weights chosen from
        the photo (:func:`auto_mix_weights`); it replaces the weights.
    red, green, blue : float
        Channel weights, each -2 - 2, divided by their sum so the overall
        brightness is kept (the sum must be positive). Defaults are the usual
        luminance weights.
    strength : float
        0 - 1: how far the weights move from plain luminance (0) to the chosen
        ones (1). Below 1 softens a strong filter or an ``auto`` mix.

    Returns
    -------
    PIL.Image.Image
        ``L``-mode image.

    Raises
    ------
    ValueError
        If the filter name is unknown or a weight is out of range.
    """
    if not 0.0 <= strength <= 1.0:
        raise ValueError(f"strength must be in [0, 1], got {strength}")
    grey_input = image.mode in ("L", "LA", "1", "I", "F")
    if filter == "auto":
        if grey_input:
            return image.convert("L")
        red, green, blue = auto_mix_weights(image)
    elif filter:
        if filter not in CHANNEL_FILTERS:
            names = ", ".join([*CHANNEL_FILTERS, "auto"])
            raise ValueError(f"unknown channel_mix filter {filter!r}; choose from {names}")
        red, green, blue = CHANNEL_FILTERS[filter]
    weights = np.array([red, green, blue], dtype=np.float64)
    if np.any(np.abs(weights) > 2.0):
        raise ValueError(f"channel weights must be in [-2, 2], got {red}, {green}, {blue}")
    total = float(weights.sum())
    if total <= 1e-6:
        raise ValueError("channel weights must add up to more than zero")
    if grey_input:
        return image.convert("L")
    weights = strength * weights / total + (1.0 - strength) * np.array(LUMINANCE)
    total = float(weights.sum())
    rgb = np.asarray(image.convert("RGB"), dtype=np.float64)
    grey = rgb @ (weights / total)
    return Image.fromarray(np.clip(np.rint(grey), 0, 255).astype(np.uint8))


def shadows_highlights(
    image: Image.Image, shadows: float = 0.3, highlights: float = 0.0, radius: float = 20.0
) -> Image.Image:
    """Open up dark areas and/or recover light ones without flattening detail.

    The amount at each pixel depends on a blurred copy of the brightness, so a
    whole dark region is lifted while the detail inside it keeps its contrast.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image.
    shadows : float
        0 - 1: how far dark regions are lifted towards white.
    highlights : float
        0 - 1: how far light regions are pulled down towards black.
    radius : float
        Size of a "region" in working-image pixels, 1 - 200.

    Returns
    -------
    PIL.Image.Image
        Adjusted image in the input's mode.

    Raises
    ------
    ValueError
        If a setting is out of range.
    """
    if not 0.0 <= shadows <= 1.0:
        raise ValueError(f"shadows must be in [0, 1], got {shadows}")
    if not 0.0 <= highlights <= 1.0:
        raise ValueError(f"highlights must be in [0, 1], got {highlights}")
    if not 1.0 <= radius <= 200.0:
        raise ValueError(f"radius must be in [1, 200], got {radius}")
    luminance = np.asarray(image.convert("L"), dtype=np.float64) / 255.0
    base = ndimage.gaussian_filter(luminance, radius, mode="mirror")
    lift = shadows * (1.0 - base) ** 2
    pull = highlights * base**2

    def adjust(c: Array) -> Array:
        lifted = c + lift * (255.0 - c)
        return np.asarray(lifted - pull * lifted, dtype=np.float64)

    return per_channel(image, adjust)


__all__ = [
    "CHANNEL_FILTERS",
    "LUMINANCE",
    "auto_mix_weights",
    "channel_mix",
    "curve",
    "levels",
    "shadows_highlights",
]
