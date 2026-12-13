"""Erase objects from a photo with LaMa inpainting (optional ``penpath[ml]``).

Experiment for #250 (part of #239): fill a user mask (a distracting
object, a lamp post behind a head) with plausible background before
drawing, so the plotter never sees it. The model is the OpenCV model
zoo's ONNX export of the original big-LaMa weights (Apache-2.0),
SHA-256 pinned and downloaded once like the depth/cut-out models.

Contract notes from measuring the export: fixed 512x512 input,
``image``/``mask`` float tensors in [0, 1] (mask binarised), output in
[0, 255]. Channel order is plain RGB in and out — the zoo demo's BGR
convention swaps red/blue through onnxruntime (verified during the
experiment). The photo is squashed to 512x512 for the model and the
fill stretched back; only masked pixels of the result are composited
into the original, so the squash never softens the rest of the photo.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from penpath.core.image.depth_model import ModelFile, model_path, onnx_session

if TYPE_CHECKING:
    from collections.abc import Callable

LAMA_MODEL = ModelFile(
    name="lama.onnx",
    url=(
        "https://huggingface.co/opencv/inpainting_lama/resolve/"
        "aee6d22f0a13e5e35af1c9a1c3afd62841fc6f3f/inpainting_lama_2025jan.onnx"
    ),
    sha256="7df918ac3921d3daf0aae1d219776cf0dc4e4935f035af81841b40adcf74fdf2",
    size_bytes=92_591_623,
    licence="Apache-2.0 (OpenCV model zoo LICENSE; upstream advimman/lama)",
)
"""LaMa inpainting ONNX (fixed 512x512 input/output)."""

_INPUT_SIZE = 512


def _as_mask_array(mask: Image.Image | NDArray[Any], size: tuple[int, int]) -> NDArray[np.bool_]:
    """Normalise a PIL or array mask to a boolean ``(height, width)`` array."""
    if isinstance(mask, Image.Image):
        array = np.asarray(mask.convert("L")) > 0
    else:
        array = np.asarray(mask) > 0
    if array.shape != (size[1], size[0]):
        raise ValueError(
            f"mask shape {array.shape} does not match image size "
            f"{size[0]}x{size[1]} (width x height)"
        )
    return array


def erase_objects(
    image: Image.Image,
    mask: Image.Image | NDArray[Any],
    *,
    download: bool = True,
    progress: Callable[[int, int], None] | None = None,
) -> Image.Image:
    """Return ``image`` with the masked region filled as plausible background.

    Parameters
    ----------
    image : PIL.Image.Image
        Photo in any mode; returned as RGB.
    mask : PIL.Image.Image or numpy.ndarray
        Region to erase: white/positive = erase, at the image's own size.
    download : bool
        Download the model when missing (default). False raises instead.
    progress : Callable[[int, int], None] | None
        Called with ``(bytes_done, bytes_total)`` while downloading.

    Returns
    -------
    PIL.Image.Image
        RGB image at the original size. Pixels outside the mask are the
        original photo; inside, LaMa's fill.

    Raises
    ------
    ModelError
        If the ``ml`` extra is missing or the model cannot be obtained.
    ValueError
        If the mask size does not match the image.
    """
    rgb = image.convert("RGB")
    selected = _as_mask_array(mask, rgb.size)
    if not selected.any():
        return rgb.copy()
    path = model_path(LAMA_MODEL, download=download, progress=progress)
    session: Any = onnx_session(path, purpose="erasing masked objects")
    small_image = rgb.resize((_INPUT_SIZE, _INPUT_SIZE), Image.Resampling.BILINEAR)
    image_array = np.asarray(small_image, dtype=np.float32) / 255.0
    mask_image = Image.fromarray((selected * 255).astype(np.uint8), mode="L").resize(
        (_INPUT_SIZE, _INPUT_SIZE), Image.Resampling.NEAREST
    )
    mask_array = (np.asarray(mask_image, dtype=np.float32) > 0).astype(np.float32)
    feeds = {
        "image": np.ascontiguousarray(image_array.transpose(2, 0, 1)[None]),
        "mask": np.ascontiguousarray(mask_array[None, None]),
    }
    output = session.run(None, feeds)[0]
    filled = np.asarray(output, dtype=np.float64)[0].transpose(1, 2, 0)
    restored = Image.fromarray(np.clip(filled, 0, 255).astype(np.uint8)).resize(
        rgb.size, Image.Resampling.BILINEAR
    )
    result = np.asarray(rgb).copy()
    result[selected] = np.asarray(restored)[selected]
    return Image.fromarray(result)


__all__ = [
    "LAMA_MODEL",
    "erase_objects",
]
