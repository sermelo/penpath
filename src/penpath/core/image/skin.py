"""Find skin in a colour photo, without a model.

Skin of every tone has a narrow range of chroma in YCrCb (ITU-R BT.601) whatever
its brightness, so a fixed chroma box finds faces, hands and arms. Brown or
blond hair and light fur fall in the same box but are greyer than skin; when a
skin patch is clearly two-toned in CIE chroma the greyer part is taken out.

The pen-and-ink PFM uses the mask to keep faces light (only their own shadow
side is hatched) and to look for finer feature lines there. Sizes are fractions
of the image's long side, so the result does not depend on the photo's
resolution.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from scipy import ndimage  # type: ignore[import-untyped]
from skimage import color
from skimage.filters import threshold_otsu

from penpath.core.image.depth_model import cache_dir, file_sha256

SKIN_VERSION = "1"
"""Bumped when the algorithm changes, so cached masks are remade."""

_CR = (137.0, 175.0)
_CB = (85.0, 128.0)
_MIN_LUMA = 40.0


def drop_small(mask: NDArray[np.bool_], min_pixels: float) -> NDArray[np.bool_]:
    """Remove the connected parts of ``mask`` smaller than ``min_pixels``."""
    labels, count = ndimage.label(mask)
    if not count:
        return mask
    sizes = np.bincount(labels.ravel())[1:]
    return np.asarray(np.isin(labels, 1 + np.flatnonzero(sizes >= min_pixels)))


def _disc(radius: float) -> NDArray[np.bool_]:
    size = max(1, round(radius))
    rows, cols = np.mgrid[-size : size + 1, -size : size + 1]
    return np.asarray(rows**2 + cols**2 <= size**2)


def _small_holes(mask: NDArray[np.bool_], max_pixels: float) -> NDArray[np.bool_]:
    """Holes of ``mask`` smaller than ``max_pixels``."""
    holes = np.asarray(ndimage.binary_fill_holes(mask)) & ~mask
    small: NDArray[np.bool_] = holes & ~drop_small(holes, max_pixels)
    return small


def skin_mask(image: Image.Image, *, hair_split: bool = True) -> NDArray[np.bool_]:
    """Return where ``image`` shows skin.

    Parameters
    ----------
    image : PIL.Image.Image
        Colour photo; transparent pixels count as white (never skin).
    hair_split : bool
        Take greyer hair or fur out of a skin patch when it is clearly two-toned.

    Returns
    -------
    numpy.ndarray
        Boolean ``(height, width)`` array, true on skin. Eyes and mouths inside
        a face are included (holes are filled).
    """
    if image.mode in {"RGBA", "LA", "P"}:
        rgba = image.convert("RGBA")
        image = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba)
    rgb = np.asarray(image.convert("RGB"), dtype=np.float64)
    red, green, blue = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    luma = 0.299 * red + 0.587 * green + 0.114 * blue
    cr = 128.0 + 0.713 * (red - luma)
    cb = 128.0 + 0.564 * (blue - luma)
    mask = (cr > _CR[0]) & (cr < _CR[1]) & (cb > _CB[0]) & (cb < _CB[1]) & (luma > _MIN_LUMA)

    unit = max(image.size) / 1200.0  # one prototype pixel (8 px/mm over 150 mm)
    mask = ndimage.binary_opening(mask, _disc(3.2 * unit))
    mask = drop_small(mask, (24.0 * unit) ** 2)
    mask = ndimage.binary_closing(mask, _disc(8.0 * unit))
    mask = np.asarray(ndimage.binary_fill_holes(mask))
    if hair_split and mask.sum() > 3200.0 * unit**2:
        lab = color.rgb2lab(rgb / 255.0)
        chroma = ndimage.gaussian_filter(np.hypot(lab[..., 1], lab[..., 2]), 4.0 * unit)
        cut = float(threshold_otsu(chroma[mask]))  # type: ignore[no-untyped-call]
        grey, vivid = chroma[mask & (chroma < cut)], chroma[mask & (chroma >= cut)]
        if grey.size > 0.05 * mask.sum() and grey.mean() < 0.6 * vivid.mean():
            # Otsu's cut can sit right on a flat hair colour; the midpoint of the
            # two groups keeps it between them.
            cut = max(cut, 0.5 * (float(grey.mean()) + float(vivid.mean())))
            keep = ndimage.binary_opening(mask & (chroma >= 0.9 * cut), _disc(3.2 * unit))
            keep = drop_small(keep, (24.0 * unit) ** 2)
            # Fill eyes and mouths, not the hair: a thin vivid ring where hair meets
            # a coloured background can enclose it.
            mask = keep | _small_holes(keep, (80.0 * unit) ** 2)
    return np.asarray(mask, dtype=bool)


def auto_skin_path(image_path: str | Path, image: Image.Image) -> Path:
    """Skin mask (white = skin) for ``image`` loaded from ``image_path``, made once and cached."""
    key = hashlib.sha256()
    key.update(file_sha256(Path(image_path)).encode())
    key.update(f"{image.size}:{SKIN_VERSION}".encode())
    target = cache_dir() / "skin" / f"{key.hexdigest()[:32]}.png"
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(skin_mask(image).astype(np.uint8) * 255).save(target)
    return target


def load_skin(path: str | Path, size: tuple[int, int]) -> NDArray[np.bool_]:
    """Read a skin mask (white = skin) and resize it to ``size`` ``(width, height)``.

    Raises
    ------
    ValueError
        If ``path`` is ``auto`` (only ``penpath convert`` resolves it) or the
        file cannot be read.
    """
    if str(path) == "auto":
        raise ValueError(
            "skin=auto is resolved by `penpath convert` (or `penpath.api.convert`); "
            "elsewhere pass a mask file (white = skin)"
        )
    try:
        with Image.open(path) as mask:
            grey = mask.convert("L").resize(size, Image.Resampling.BILINEAR)
    except OSError as error:
        raise ValueError(f"cannot read skin mask {path}: {error}") from error
    return np.asarray(grey) >= 128


__all__ = ["auto_skin_path", "drop_small", "load_skin", "skin_mask"]
