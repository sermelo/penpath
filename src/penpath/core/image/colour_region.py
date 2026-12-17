"""Colour regions: the part of a photo near one pen's colour.

``colour_pens`` in a project give a pen a region of the photo by colour: the
red hats in a portrait drawn with a red pen while the rest of the picture
stays in the main pen. :func:`colour_region_mask` finds that region on the
colour working image, in CIE Lab LCh: pixels whose hue is near the target and
whose chroma is high enough, with skin left out by default and the region
cleaned into solid patches (small specks dropped, holes filled) so the pen
change follows whole objects rather than noise.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageColor
from scipy import ndimage  # type: ignore[import-untyped]
from skimage.color import rgb2lab

if TYPE_CHECKING:
    from penpath.core.models import Pen

DEFAULT_WIDTH = 25.0
"""Half-width in degrees of the hue window around the target."""
DEFAULT_MIN_CHROMA = 25.0
"""Lab chroma a pixel needs to count: coloured objects, not dark hair or walls."""
DEFAULT_MIN_SATURATION = 0.75
"""Lab saturation C / sqrt(C^2 + L^2) a pixel needs: deep colours (a dark red
suit as much as a bright red hat), not skin (about 0.5-0.8 and protected anyway)."""
DEFAULT_MIN_AREA_MM2 = 20.0
"""Patches smaller than this many square millimetres are dropped."""


def pen_hue(pen: Pen) -> float:
    """CIE Lab hue of a pen's colour in degrees ``[0, 360)``.

    Raises
    ------
    ValueError
        If the pen's colour cannot be read or is a grey (no hue).
    """
    try:
        rgb = np.asarray(ImageColor.getrgb(pen.color)[:3], dtype=np.float64) / 255.0
    except ValueError as error:
        raise ValueError(f"pen {pen.name!r} has an invalid colour {pen.color!r}") from error
    lab = rgb2lab(rgb.reshape(1, 1, 3))[0, 0]
    if math.hypot(float(lab[1]), float(lab[2])) < 8.0:
        raise ValueError(
            f"pen {pen.name!r} ({pen.color}) is grey, so it has no hue to match; "
            "give the colour region an explicit hue=DEGREES"
        )
    return math.degrees(math.atan2(float(lab[2]), float(lab[1]))) % 360.0


def colour_region_mask(
    image: Image.Image,
    hue: float,
    *,
    width: float = DEFAULT_WIDTH,
    min_chroma: float = DEFAULT_MIN_CHROMA,
    min_saturation: float = DEFAULT_MIN_SATURATION,
    pixels_per_mm: float = 1.0,
    min_area_mm2: float = DEFAULT_MIN_AREA_MM2,
    exclude: NDArray[np.bool_] | None = None,
) -> NDArray[np.bool_]:
    """Find the pixels of ``image`` near ``hue``, as solid patches.

    Parameters
    ----------
    image : PIL.Image.Image
        Colour image (converted to RGB).
    hue : float
        Target CIE Lab hue in degrees.
    width : float
        Half-width of the hue window in degrees, in ``(0, 180]``. Default 25.
    min_chroma : float
        Lab chroma a pixel needs, ``>= 0``. Default 25: coloured objects,
        not dark hair or pale walls.
    min_saturation : float
        Lab saturation ``C / sqrt(C^2 + L^2)`` a pixel needs, in ``[0, 1]``.
        Default 0.75: deep colours, dark or bright, rather than skin.
    pixels_per_mm : float
        Image pixels per paper millimetre, for the clean-up sizes. Default 1.
    min_area_mm2 : float
        Drop patches smaller than this many square millimetres. Default 20.
    exclude : numpy.ndarray | None
        Boolean mask of pixels never in the region (e.g. skin), the image's
        size. Patches mostly surrounded by it (ruddy skin the mask missed)
        are dropped too. Default None.

    Returns
    -------
    numpy.ndarray
        Boolean mask, True in the region, shape ``(height, width)``.

    Raises
    ------
    ValueError
        If a parameter is out of range or ``exclude`` has another size.
    """
    if not 0.0 < width <= 180.0:
        raise ValueError(f"colour region width must be in (0, 180], got {width}")
    if min_chroma < 0.0:
        raise ValueError(f"colour region min_chroma must be >= 0, got {min_chroma}")
    if not 0.0 <= min_saturation <= 1.0:
        raise ValueError(f"colour region min_saturation must be in [0, 1], got {min_saturation}")
    if pixels_per_mm <= 0.0:
        raise ValueError(f"pixels_per_mm must be positive, got {pixels_per_mm}")
    if min_area_mm2 < 0.0:
        raise ValueError(f"colour region min_area must be >= 0, got {min_area_mm2}")
    lab = rgb2lab(np.asarray(image.convert("RGB"), dtype=np.float64) / 255.0)
    chroma = np.hypot(lab[..., 1], lab[..., 2])
    hues = np.degrees(np.arctan2(lab[..., 2], lab[..., 1]))
    distance = np.abs((hues - hue + 180.0) % 360.0 - 180.0)
    saturation = chroma / np.maximum(np.hypot(chroma, lab[..., 0]), 1e-6)
    mask: NDArray[np.bool_] = (
        (distance <= width) & (chroma >= min_chroma) & (saturation >= min_saturation)
    )
    if exclude is not None:
        if exclude.shape != mask.shape:
            raise ValueError(
                f"exclude mask shape is {exclude.shape}, expected {mask.shape} (height, width)"
            )
        mask &= ~exclude
    step = max(1, round(0.4 * pixels_per_mm))
    mask = ndimage.binary_closing(mask, iterations=step)
    mask = ndimage.binary_opening(mask, iterations=step)
    mask = ndimage.binary_fill_holes(mask)
    if exclude is not None:
        mask &= ~exclude
    if not mask.any():
        return np.asarray(mask, dtype=bool)
    labels, count = ndimage.label(mask)
    sizes = np.bincount(labels.ravel(), minlength=count + 1)
    keep = sizes >= min_area_mm2 * pixels_per_mm**2
    keep[0] = False
    if exclude is not None and exclude.any():
        keep &= _not_enclosed(labels, count, exclude, step)
    return np.asarray(keep[labels], dtype=bool)


_ENCLOSED_SHARE = 0.5
"""A patch whose surrounding ring is mostly excluded pixels (skin) is dropped."""


def _not_enclosed(
    labels: NDArray[np.int_], count: int, exclude: NDArray[np.bool_], ring_px: int
) -> NDArray[np.bool_]:
    """Per label, whether its patch is not mostly surrounded by ``exclude``.

    Ruddy skin the colour skin mask misses (a cheek, a temple) forms patches
    enclosed by skin, while hats and clothes only touch skin along part of
    their edge. Index 0 (no patch) is always False.
    """
    result = np.zeros(count + 1, dtype=bool)
    for index, box in enumerate(ndimage.find_objects(labels), start=1):
        if box is None:
            continue
        pad = ring_px + 1
        rows = slice(max(0, box[0].start - pad), box[0].stop + pad)
        cols = slice(max(0, box[1].start - pad), box[1].stop + pad)
        patch = labels[rows, cols] == index
        ring = ndimage.binary_dilation(patch, iterations=ring_px + 1) & ~patch
        share = float(exclude[rows, cols][ring].mean()) if ring.any() else 0.0
        result[index] = share < _ENCLOSED_SHARE
    return result


_OPTION_KEYS = {"hue", "width", "min_chroma", "min_saturation", "min_area", "protect", "mask"}


def parse_colour_pen_spec(spec: str) -> tuple[str, dict[str, object]]:
    """Split a ``PEN[@KEY=VALUE,...]`` colour-pen spec into the pen and its options.

    ``PEN`` is a pen preset or ``WIDTH[,COLOR]``; the options after ``@`` are
    ``hue`` (degrees), ``width``, ``min_chroma``, ``min_saturation``, ``min_area`` (mm2),
    ``protect`` (``skin`` or ``none``) and ``mask`` (a mask file). The returned
    options use the :class:`penpath.core.models.ColourPen` field names.

    Raises
    ------
    ValueError
        If the pen part is empty or an option is unknown or malformed.
    """
    pen_part, _, option_part = spec.partition("@")
    pen_part = pen_part.strip()
    if not pen_part:
        raise ValueError(f"colour pen spec {spec!r} has no pen before '@'")
    options: dict[str, object] = {}
    for item in filter(None, (part.strip() for part in option_part.split(","))):
        key, sep, value = item.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or not value:
            raise ValueError(f"colour pen option {item!r} must be KEY=VALUE")
        if key not in _OPTION_KEYS:
            known = ", ".join(sorted(_OPTION_KEYS))
            raise ValueError(f"unknown colour pen option {key!r} (known: {known})")
        if key == "protect":
            if value not in {"skin", "none"}:
                raise ValueError(f"colour pen protect must be 'skin' or 'none', got {value!r}")
            options["protect_skin"] = value == "skin"
        elif key == "mask":
            options["mask"] = value
        else:
            try:
                options[key] = float(value)
            except ValueError as error:
                raise ValueError(f"colour pen {key} must be a number, got {value!r}") from error
    return pen_part, options


__all__ = [
    "DEFAULT_MIN_AREA_MM2",
    "DEFAULT_MIN_CHROMA",
    "DEFAULT_MIN_SATURATION",
    "DEFAULT_WIDTH",
    "colour_region_mask",
    "parse_colour_pen_spec",
    "pen_hue",
]
