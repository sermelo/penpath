"""Erase objects from a photo before drawing (optional, ``penpath[ml]``).

A lamp post behind a head, a bin in a landscape, the helmet an astronaut
holds: whatever is erased never reaches the plotter. LaMa (Suvorov et al.
2022, big-LaMa weights, Apache-2.0) fills the region with plausible
background; it runs on the CPU with onnxruntime in about 8 s on a 4-core
laptop. The model is the OpenCV model zoo's ONNX export (93 MB), downloaded
once into the cache and SHA-256 checked like the other models.

The model works on a fixed 512 x 512 square. Rather than squash the whole
photo into it, :func:`erase` cuts a square round the region (twice its size,
at least 512 px, clipped to the photo), fills that, and copies only the
erased pixels back, so the rest of the photo is untouched and small regions
in big photos are filled at full detail. The region is grown by a few pixels
first: a mask that stops exactly at an object's edge leaves its rim, which
LaMa then continues as a ghost of the object (#250).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np
from PIL import Image
from scipy import ndimage  # type: ignore[import-untyped]

from penpath.core.image.depth_model import ModelError, ModelFile, model_path, onnx_session

if TYPE_CHECKING:
    from collections.abc import Callable

    from numpy.typing import NDArray

LAMA_MODEL = ModelFile(
    name="lama.onnx",
    url=(
        "https://huggingface.co/opencv/inpainting_lama/resolve/"
        "aee6d22f0a13e5e35af1c9a1c3afd62841fc6f3f/inpainting_lama_2025jan.onnx"
    ),
    sha256="7df918ac3921d3daf0aae1d219776cf0dc4e4935f035af81841b40adcf74fdf2",
    size_bytes=92_591_623,
    licence="Apache-2.0",
)
"""LaMa (big-LaMa weights) from the OpenCV model zoo; fixed 512 x 512 RGB input."""

INPUT_SIZE = 512
"""Side of the model's square input."""

DEFAULT_GROW = 0.008
"""Default growth of the region, as a share of the photo's long side (8 px at 1000 px)."""

_CONTEXT = 2.0


def grow_mask(mask: NDArray[np.bool_], pixels: int) -> NDArray[np.bool_]:
    """Grow a boolean region by ``pixels`` in every direction (none for 0)."""
    if pixels <= 0 or not mask.any():
        return mask
    disc = np.hypot(*np.mgrid[-pixels : pixels + 1, -pixels : pixels + 1]) <= pixels
    return np.asarray(ndimage.binary_dilation(mask, structure=disc), dtype=bool)


def crop_box(mask: NDArray[np.bool_], size: tuple[int, int]) -> tuple[int, int, int, int]:
    """Square ``(left, top, right, bottom)`` round the region, with context.

    The square is :data:`_CONTEXT` times the region's larger side, at least
    :data:`INPUT_SIZE`, at most the photo's shorter side, centred on the region
    and moved inside the photo. A region wider than the shorter side gets a
    rectangle covering the photo's full height or width instead.
    """
    width, height = size
    rows, cols = np.nonzero(mask)
    top, bottom = int(rows.min()), int(rows.max()) + 1
    left, right = int(cols.min()), int(cols.max()) + 1
    side = max(round(_CONTEXT * max(bottom - top, right - left)), INPUT_SIZE)
    box_w = min(max(side, right - left), width)
    box_h = min(max(side, bottom - top), height)
    x0 = int(np.clip((left + right - box_w) // 2, 0, width - box_w))
    y0 = int(np.clip((top + bottom - box_h) // 2, 0, height - box_h))
    return x0, y0, x0 + box_w, y0 + box_h


def erase_region(
    mask: NDArray[Any], size: tuple[int, int], grow: int | None = None
) -> NDArray[np.bool_]:
    """Return the region :func:`erase` fills: ``mask`` above 0.5, grown.

    ``grow`` is in pixels; None uses :data:`DEFAULT_GROW` of the long side of
    ``size`` ``(width, height)``, at least 3 px.

    Raises
    ------
    ValueError
        If the mask does not match ``size`` or ``grow`` is negative.
    """
    region = np.asarray(mask) > 0.5
    if region.shape != (size[1], size[0]):
        raise ValueError(f"mask shape {region.shape} does not match image size {size}")
    if grow is not None and grow < 0:
        raise ValueError(f"grow must be 0 or more pixels, got {grow}")
    pixels = grow if grow is not None else max(3, round(DEFAULT_GROW * max(size)))
    return grow_mask(region, pixels)


def _fill(session: Any, crop: Image.Image, region: NDArray[np.bool_]) -> NDArray[np.uint8]:
    """LaMa's fill of ``crop`` (RGB) where ``region`` is set, at the crop's size."""
    pixels = np.asarray(crop.resize((INPUT_SIZE, INPUT_SIZE), Image.Resampling.BILINEAR))
    hole = Image.fromarray(region.astype(np.uint8) * 255).resize(
        (INPUT_SIZE, INPUT_SIZE), Image.Resampling.BILINEAR
    )
    feeds = {
        "image": np.ascontiguousarray(pixels.transpose(2, 0, 1)[None], dtype=np.float32) / 255.0,
        "mask": (np.asarray(hole)[None, None] > 0).astype(np.float32),
    }
    out = np.asarray(session.run(None, feeds)[0], dtype=np.float32)[0].transpose(1, 2, 0)
    filled = Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8))
    return np.asarray(filled.resize(crop.size, Image.Resampling.BICUBIC))


def erase(
    image: Image.Image,
    mask: NDArray[Any],
    *,
    grow: int | None = None,
    download: bool = True,
    progress: Callable[[int, int], None] | None = None,
) -> Image.Image:
    """Return the photo with the masked region replaced by plausible background.

    Parameters
    ----------
    image : PIL.Image.Image
        The photo (any mode; transparency is dropped).
    mask : numpy.ndarray
        ``(height, width)``, the region to erase where above 0.5 (or True).
    grow : int | None
        Grow the region by this many pixels first; None (default) uses
        :data:`DEFAULT_GROW` of the photo's long side, at least 3 px.
    download : bool
        Download the model (93 MB) when it is not cached yet (default).
    progress : Callable[[int, int], None] | None
        Called with ``(bytes_done, bytes_total)`` while downloading.

    Returns
    -------
    PIL.Image.Image
        RGB photo at the same size; pixels outside the (grown) region are unchanged.

    Raises
    ------
    ModelError
        If the ``ml`` extra is missing or the model cannot be obtained.
    ValueError
        If the mask does not match the photo's size or ``grow`` is negative.
    """
    rgb = image.convert("RGB")
    region = erase_region(mask, rgb.size, grow)
    if not region.any():
        return rgb.copy()
    session = onnx_session(
        model_path(LAMA_MODEL, download=download, progress=progress), "erasing objects"
    )
    left, top, right, bottom = crop_box(region, rgb.size)
    inside = region[top:bottom, left:right]
    filled = _fill(session, rgb.crop((left, top, right, bottom)), inside)
    result = np.asarray(rgb).copy()
    result[top:bottom, left:right][inside] = filled[inside]
    return Image.fromarray(result)


__all__ = [
    "DEFAULT_GROW",
    "INPUT_SIZE",
    "LAMA_MODEL",
    "ModelError",
    "crop_box",
    "erase",
    "erase_region",
    "grow_mask",
]
