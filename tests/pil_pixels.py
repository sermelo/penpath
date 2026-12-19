"""Pixel values of a Pillow image, the same on every supported Pillow version."""

from __future__ import annotations

from typing import Any

from PIL import Image


def pixel_values(image: Image.Image) -> list[Any]:
    """Return the image's pixels row by row: ints for one band, tuples for several.

    ``Image.getdata`` is deprecated from Pillow 12.1 and removed in 14 (#392);
    its replacement ``get_flattened_data`` doesn't exist in Pillow 11, which
    penpath still allows. Use the new call where there is one.
    """
    flattened = getattr(image, "get_flattened_data", None)
    data = flattened() if flattened is not None else image.getdata()
    return list(data)
