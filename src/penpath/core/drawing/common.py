"""Small helpers shared by the drawing algorithms (PFMs)."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from numpy.typing import NDArray
    from PIL import Image


def darkness_map(image: Image.Image) -> NDArray[np.float64]:
    """Return the darkness ``1 - L/255`` of an image of any mode, as float64.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image; colour and alpha are converted to greyscale first.

    Returns
    -------
    NDArray[np.float64]
        Array of shape ``(height, width)``: 0 is white paper, 1 is black.
    """
    gray = image.convert("L") if image.mode != "L" else image
    return 1.0 - np.asarray(gray, dtype=np.float64) / 255.0


def check_scale(pixels_per_mm: float, pen_width_mm: float) -> None:
    """Reject a working-image scale or pen width that is not a positive number.

    Parameters
    ----------
    pixels_per_mm : float
        Working-image pixels per paper millimetre.
    pen_width_mm : float
        Pen tip width in millimetres.

    Raises
    ------
    ValueError
        If either value is not finite or not positive.
    """
    if not math.isfinite(pixels_per_mm) or pixels_per_mm <= 0.0:
        raise ValueError(
            "pixels_per_mm must be a positive number; pass the working image's "
            "pixels per paper millimetre (for example 10.0)"
        )
    if not math.isfinite(pen_width_mm) or pen_width_mm <= 0.0:
        raise ValueError(
            "pen_width_mm must be a positive number; pass the pen tip width in "
            "millimetres (for example 0.3)"
        )


__all__ = ["check_scale", "darkness_map"]
