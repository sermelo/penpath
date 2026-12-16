"""Hue shift for colour photos before palette separation (#313).

Some colours fall between two palette pens in hue (for example an olive,
warm-lit Christmas tree between a green and a brown pen), so no automatic
separation rule can call them green. The ``hue`` filter rotates a soft window
around a source hue toward a target hue in CIE Lab LCh, optionally boosting
chroma, while leaving low-chroma colours (walls, paper) and protected skin
untouched.

``from=auto`` picks the largest chromatic hue cluster far from every pen;
``to=pen:NAME`` takes the target hue from a palette pen. ``penpath convert``
resolves those two forms because they need the palette and the source photo.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from scipy import ndimage  # type: ignore[import-untyped]
from skimage.color import lab2rgb, rgb2lab

from penpath.core.image.skin import skin_mask as detect_skin_mask

if TYPE_CHECKING:
    from collections.abc import Sequence

    from penpath.core.models import Pen

_DEFAULT_MIN_CHROMA = 12.0
_DEFAULT_WIDTH = 40.0
_DEFAULT_CHROMA = 1.6
_AUTO_FAR_DEG = 30.0
_AUTO_BINS = 72


def _wrap(angle: NDArray[np.float64] | float) -> NDArray[np.float64]:
    """Wrap angles in degrees to [-180, 180)."""
    return (np.asarray(angle, dtype=np.float64) + 180.0) % 360.0 - 180.0


def _parse_angle(value: object, name: str) -> float:
    if isinstance(value, (int, float)):
        return float(value) % 360.0
    text = str(value).strip()
    lowered = text.lower()
    if lowered == "auto":
        raise ValueError(
            f"hue {name}=auto is resolved by penpath convert; "
            f"pass {name}=DEGREES or resolve it first"
        )
    if lowered.startswith("pen:"):
        raise ValueError(
            f"hue {name}=pen:NAME is resolved by penpath convert; "
            f"pass {name}=DEGREES or resolve it first"
        )
    try:
        return float(text) % 360.0
    except ValueError as error:
        raise ValueError(
            f"hue {name}= must be degrees or a resolved form; got {value!r}"
        ) from error


def _lab_hue(lab: NDArray[np.float64]) -> NDArray[np.float64]:
    return np.degrees(np.arctan2(lab[..., 2], lab[..., 1])) % 360.0


def pen_lab_hue(pen: Pen) -> float:
    """CIE Lab hue of a pen colour in degrees [0, 360)."""
    from PIL import ImageColor

    try:
        rgb = ImageColor.getrgb(pen.color)[:3]
    except ValueError as error:
        raise ValueError(f"pen {pen.name!r} has an invalid colour {pen.color!r}") from error
    lab = rgb2lab(np.asarray(rgb, dtype=np.float64).reshape(1, 1, 3) / 255.0)[0, 0]
    return float(math.degrees(math.atan2(float(lab[2]), float(lab[1]))) % 360.0)


def pen_hue_list(pens: Sequence[Pen]) -> list[float]:
    """Hues of the chromatic pens in a palette (neutral pens are skipped)."""
    from PIL import ImageColor

    hues: list[float] = []
    for pen in pens:
        try:
            rgb = np.asarray(ImageColor.getrgb(pen.color)[:3], dtype=np.float64) / 255.0
        except ValueError:
            continue
        lab = rgb2lab(rgb.reshape(1, 1, 3))[0, 0]
        chroma = float(np.hypot(lab[1], lab[2]))
        if chroma >= 8.0:
            hues.append(float(math.degrees(math.atan2(float(lab[2]), float(lab[1]))) % 360.0))
    return hues


def find_palette_pen(pens: Sequence[Pen], name: str) -> Pen:
    """Find a pen by full name or final colour name (``green`` -> ``..._green``)."""
    wanted = name.strip().lower()
    for pen in pens:
        if pen.name.lower() == wanted:
            return pen
    matches = [
        pen
        for pen in pens
        if pen.name.lower().endswith(f"_{wanted}") or pen.name.lower().split("_")[-1] == wanted
    ]
    if matches:
        return min(matches, key=lambda pen: len(pen.name))
    available = ", ".join(pen.name for pen in pens)
    raise ValueError(f"hue target pen '{name}' is not in the palette ({available})")


def palette_pen_hue(pens: Sequence[Pen], name: str) -> float:
    """Hue in degrees of the named palette pen."""
    pen = find_palette_pen(pens, name)
    return pen_lab_hue(pen)


def auto_hue_from(
    image: Image.Image,
    pen_hues: Sequence[float] = (),
    *,
    min_chroma: float = _DEFAULT_MIN_CHROMA,
    far_deg: float = _AUTO_FAR_DEG,
) -> float:
    """Hue of the largest chromatic cluster far from every palette pen.

    The image is reduced to a small copy; pixels with chroma below
    ``min_chroma`` and pixels closer than ``far_deg`` to any pen hue are left
    out; a smoothed circular hue histogram weighted by chroma picks the dominant
    cluster. Raises ValueError when no such pixel exists.
    """
    if min_chroma < 0.0:
        raise ValueError(f"min_chroma must be non-negative, got {min_chroma}")
    small = image.convert("RGB")
    small.thumbnail((256, 256), Image.Resampling.BILINEAR)
    lab = rgb2lab(np.asarray(small, dtype=np.float64) / 255.0)
    chroma = np.hypot(lab[..., 1], lab[..., 2])
    hues = _lab_hue(lab)
    valid = chroma >= min_chroma
    for pen_hue in pen_hues:
        valid &= np.abs(_wrap(hues - pen_hue)) > far_deg
    if not valid.any():
        raise ValueError(
            "hue from=auto found no chromatic colour far from the palette pens; "
            "pass from=DEGREES instead"
        )
    chosen_hues = hues[valid]
    weights = chroma[valid]
    bins = ((chosen_hues % 360.0) * _AUTO_BINS / 360.0).astype(np.intp) % _AUTO_BINS
    histogram = np.bincount(bins, weights=weights, minlength=_AUTO_BINS)
    histogram = ndimage.gaussian_filter1d(histogram, 1.0, mode="wrap")
    peak = (int(histogram.argmax()) + 0.5) * 360.0 / _AUTO_BINS
    near = np.abs(_wrap(chosen_hues - peak)) <= 12.0
    if not near.any():
        return float(peak)
    angles = np.radians(chosen_hues[near])
    sin_sum = float(np.sum(weights[near] * np.sin(angles)))
    cos_sum = float(np.sum(weights[near] * np.cos(angles)))
    return float(math.degrees(math.atan2(sin_sum, cos_sum)) % 360.0)


def _resolve_hue_settings(
    aliases: dict[str, object],
    from_hue: object,
    to_hue: object,
    *,
    width: float,
    chroma: float,
    min_chroma: float,
    protect: str,
    protect_mm: float,
    smooth_mm: float,
    protect_px: float | None,
    smooth_px: float | None,
    pixels_per_mm: float | None,
) -> tuple[float, float, bool, float, float]:
    if "from" in aliases:
        from_hue = aliases.pop("from")
    if "to" in aliases:
        to_hue = aliases.pop("to")
    if aliases:
        unknown = ", ".join(sorted(aliases))
        raise ValueError(f"unknown hue setting(s): {unknown}")
    from_deg = _parse_angle(from_hue, "from")
    to_deg = _parse_angle(to_hue, "to")
    if width <= 0.0 or width > 180.0:
        raise ValueError(f"hue width must be in (0, 180], got {width}")
    if chroma <= 0.0:
        raise ValueError(f"hue chroma must be positive, got {chroma}")
    if min_chroma < 0.0:
        raise ValueError(f"hue min_chroma must be non-negative, got {min_chroma}")
    if protect_mm < 0.0 or smooth_mm < 0.0:
        raise ValueError("hue protect_mm and smooth_mm must be non-negative")
    if protect_px is not None and protect_px < 0.0:
        raise ValueError("hue protect_px must be non-negative")
    if smooth_px is not None and smooth_px < 0.0:
        raise ValueError("hue smooth_px must be non-negative")
    if pixels_per_mm is not None and pixels_per_mm <= 0.0:
        raise ValueError(f"hue pixels_per_mm must be positive, got {pixels_per_mm}")
    scale = 1.0 if pixels_per_mm is None else pixels_per_mm
    resolved_protect = (
        float(max(0, math.ceil(protect_mm * scale))) if protect_px is None else protect_px
    )
    resolved_smooth = smooth_mm * scale if smooth_px is None else smooth_px
    protect_value = str(protect).strip().lower()
    if protect_value in {"none", "off", "false", "0", ""}:
        protect_skin = False
    elif protect_value == "skin":
        protect_skin = True
    else:
        raise ValueError(f"hue protect must be 'skin' or 'none', got {protect!r}")
    return from_deg, to_deg, protect_skin, resolved_protect, resolved_smooth


def hue(
    image: Image.Image,
    *,
    from_hue: object = "auto",
    to_hue: object = "auto",
    width: float = _DEFAULT_WIDTH,
    chroma: float = _DEFAULT_CHROMA,
    min_chroma: float = _DEFAULT_MIN_CHROMA,
    protect: str = "skin",
    mask: str = "",
    protect_mm: float = 1.0,
    smooth_mm: float = 0.2,
    protect_px: float | None = None,
    smooth_px: float | None = None,
    pixels_per_mm: float | None = None,
    skin_mask: NDArray[np.bool_] | None = None,
    **aliases: object,
) -> Image.Image:
    """Rotate a hue window toward a target hue in Lab LCh.

    Parameters
    ----------
    image : PIL.Image.Image
        Colour image (converted to RGB; alpha is preserved).
    from_hue, to_hue : float | str
        Source and target hue in degrees [0, 360). ``penpath convert`` also
        resolves ``from=auto`` and ``to=pen:NAME`` before calling this function.
        ``from=`` and ``to=`` keyword aliases are accepted.
    width : float
        Half-width of the smooth hue window in degrees (> 0). Default 40.
    chroma : float
        Chroma multiplier at the centre of the window (> 0). Default 1.6.
    min_chroma : float
        Pixels below this Lab chroma are left alone (>= 0). Default 12.
    protect : {'skin', 'none'}
        Keep skin (and a margin around it) unchanged. Default ``skin``.
    mask : str
        Optional subject mask: a path (white = subject) or ``people``/``any``
        resolved by ``penpath convert``. The subject is protected and the
        shift acts on the rest, as with ``soft_background``; empty means the
        whole image.
    protect_mm : float
        Dilation of the skin protection mask in millimetres (>= 0). Default 1.
    smooth_mm : float
        Gaussian sigma smoothing the shift weight in millimetres (>= 0).
        Default 0.2.
    protect_px, smooth_px : float | None
        Explicit pixel overrides for the two margins above (for callers that
        do not have a physical scale). Default None.
    pixels_per_mm : float | None
        Working-image pixels per paper millimetre, used to turn ``protect_mm``
        and ``smooth_mm`` into pixels. ``penpath convert`` supplies the working
        scale; direct callers without it get 1 px/mm unless they pass explicit
        pixel margins.
    skin_mask : numpy.ndarray | None
        Optional precomputed skin mask, passed by ``penpath convert`` so the
        protection uses the un-masked photo.

    Returns
    -------
    PIL.Image.Image
        Shifted colour image in RGB (or RGBA when the input had alpha).

    Raises
    ------
    ValueError
        If a parameter is out of range, ``from=auto``/``to=pen:`` was not
        resolved, or the mask cannot be read.
    """
    from_deg, to_deg, protect_skin, protect_px, smooth_px = _resolve_hue_settings(
        aliases,
        from_hue,
        to_hue,
        width=width,
        chroma=chroma,
        min_chroma=min_chroma,
        protect=protect,
        protect_mm=protect_mm,
        smooth_mm=smooth_mm,
        protect_px=protect_px,
        smooth_px=smooth_px,
        pixels_per_mm=pixels_per_mm,
    )

    has_alpha = image.mode in {"RGBA", "LA"}
    alpha = image.getchannel("A") if has_alpha else None
    rgb_image = image.convert("RGB")
    rgb = np.asarray(rgb_image, dtype=np.float64) / 255.0
    lab = rgb2lab(rgb)
    lightness = lab[..., 0]
    a_channel = lab[..., 1]
    b_channel = lab[..., 2]
    current_chroma = np.hypot(a_channel, b_channel)
    current_hue = _lab_hue(lab)

    distance = np.abs(_wrap(current_hue - from_deg))
    weight = np.clip(1.0 - distance / width, 0.0, 1.0) ** 0.5
    weight *= np.clip((current_chroma - min_chroma) / 10.0, 0.0, 1.0)

    if protect_skin:
        skin = skin_mask if skin_mask is not None else detect_skin_mask(rgb_image)
        if skin.shape != weight.shape:
            skin = (
                np.asarray(
                    Image.fromarray(skin.astype(np.uint8) * 255).resize(
                        (weight.shape[1], weight.shape[0]), Image.Resampling.NEAREST
                    )
                )
                > 127
            )
        if skin.any() and protect_px > 0:
            skin = ndimage.binary_dilation(skin, iterations=max(1, round(protect_px)))
        weight = np.where(skin, 0.0, weight)
    if mask:
        from penpath.core.image.cutout import load_mask

        weight *= 1.0 - load_mask(mask, image.size)
    if smooth_px > 0.0:
        weight = ndimage.gaussian_filter(weight, sigma=smooth_px)

    shift = _wrap(to_deg - from_deg)
    new_hue = current_hue + weight * shift
    new_chroma = current_chroma * (1.0 + weight * (chroma - 1.0))
    radians = np.radians(new_hue)
    new_a = new_chroma * np.cos(radians)
    new_b = new_chroma * np.sin(radians)
    out_lab = np.stack([lightness, new_a, new_b], axis=-1)
    out_rgb = np.clip(lab2rgb(out_lab), 0.0, 1.0)
    result = Image.fromarray(np.clip(np.rint(out_rgb * 255.0), 0, 255).astype(np.uint8))
    if alpha is not None:
        result = result.convert("RGBA")
        result.putalpha(alpha)
    return result


__all__ = [
    "auto_hue_from",
    "find_palette_pen",
    "hue",
    "palette_pen_hue",
    "pen_hue_list",
    "pen_lab_hue",
]
