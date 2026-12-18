"""Enlarge a small photo 4x with a small local model (optional, ``penpath[ml]``).

Small or JPEG-damaged photos (phone thumbnails, pictures saved from a chat)
draw badly: penpath works at up to 1024 px and ``pen_and_ink`` at 8 px/mm, so
a 300 px photo gets blurred up, its JPEG blocks become stray marks, and faces
lose their outlines. Real-ESRGAN's ``realesr-general-x4v3`` (BSD-3-Clause) makes
the photo 4x larger with sharp edges and the JPEG artifacts cleaned. It is a
5 MB network that runs on the CPU with onnxruntime in about 2 s for a 300 px
photo on a 4-core laptop (#249: flow_hatch likeness from a 300 px thumbnail
went from 0.52 to 0.58, the original photo's being 0.59).

The ONNX file is penpath's own conversion of the published weights (same
weights; script and checksum on the ``models-v1`` release), downloaded once
into the cache and SHA-256 checked like the other models.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np
from PIL import Image

from penpath.core.cancel import check_cancelled
from penpath.core.image.depth_model import ModelError, ModelFile, model_path, onnx_session

if TYPE_CHECKING:
    from collections.abc import Callable

UPSCALE_MODEL = ModelFile(
    name="realesr-general-x4v3.onnx",
    url=(
        "https://github.com/sermelo/penpath/releases/download/models-v1/realesr-general-x4v3.onnx"
    ),
    sha256="03b4330dd80f9ecb39c9ff9c784e43349851cb8e011f883c645c0b0a8b31e284",
    size_bytes=4_866_394,
    licence="BSD-3-Clause",
)
"""Real-ESRGAN general x4 v3 (Wang et al. 2021), converted to ONNX for penpath."""

SCALE = 4
"""How many times larger the model makes each side."""

MAX_INPUT_PIXELS = 2_000_000
"""Largest photo upscaled (2 MP, 32 MP out): bigger ones gain nothing and need GBs."""

_TILE = 256
_OVERLAP = 16


def _run_tiled(session: Any, rgb: Image.Image) -> Image.Image:
    """Run the model tile by tile, each tile with an overlap that is cut off again."""
    pixels = np.asarray(rgb, dtype=np.float32).transpose(2, 0, 1)[None] / 255.0
    _, _, height, width = pixels.shape
    out = np.zeros((3, height * SCALE, width * SCALE), dtype=np.float32)
    step = _TILE - 2 * _OVERLAP
    name = session.get_inputs()[0].name
    for top in range(0, height, step):
        for left in range(0, width, step):
            check_cancelled()
            y0, x0 = max(top - _OVERLAP, 0), max(left - _OVERLAP, 0)
            y1, x1 = min(top + step + _OVERLAP, height), min(left + step + _OVERLAP, width)
            result = np.asarray(session.run(None, {name: pixels[:, :, y0:y1, x0:x1]})[0])[0]
            bottom, right = min(top + step, height), min(left + step, width)
            out[:, top * SCALE : bottom * SCALE, left * SCALE : right * SCALE] = result[
                :,
                (top - y0) * SCALE : (bottom - y0) * SCALE,
                (left - x0) * SCALE : (right - x0) * SCALE,
            ]
    rgb_out = (np.clip(out.transpose(1, 2, 0), 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
    return Image.fromarray(rgb_out)


def upscale(
    image: Image.Image,
    *,
    download: bool = True,
    progress: Callable[[int, int], None] | None = None,
) -> Image.Image:
    """Return ``image`` 4x larger, made with the Real-ESRGAN model.

    Colour goes through the model; transparency, if any, is enlarged with
    bicubic interpolation. A greyscale photo stays greyscale.

    Parameters
    ----------
    image : PIL.Image.Image
        The photo (any mode), at most :data:`MAX_INPUT_PIXELS` pixels.
    download : bool
        Download the model (5 MB) when it is not cached yet (default).
    progress : Callable[[int, int], None] | None
        Called with ``(bytes_done, bytes_total)`` while downloading.

    Returns
    -------
    PIL.Image.Image
        The enlarged photo, ``SCALE`` times each side, in the input's mode
        family (``L``, ``LA``, ``RGB`` or ``RGBA``).

    Raises
    ------
    ModelError
        If the ``ml`` extra is missing or the model cannot be downloaded.
    ValueError
        If the photo is larger than :data:`MAX_INPUT_PIXELS`.
    """
    width, height = image.size
    if width * height > MAX_INPUT_PIXELS:
        raise ValueError(
            f"the photo is {width}x{height} px; upscaling is for small photos "
            f"(at most {MAX_INPUT_PIXELS / 1e6:.0f} MP)"
        )
    session = onnx_session(
        model_path(UPSCALE_MODEL, download=download, progress=progress), "upscaling"
    )
    has_alpha = image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info
    grey = image.mode in ("L", "LA", "1", "I", "I;16", "F")
    result = _run_tiled(session, image.convert("RGB"))
    if grey:
        result = result.convert("L")
    if has_alpha:
        alpha = image.convert("RGBA").getchannel("A").resize(result.size, Image.Resampling.BICUBIC)
        result = result.convert("LA" if grey else "RGBA")
        result.putalpha(alpha)
    return result


__all__ = ["MAX_INPUT_PIXELS", "SCALE", "UPSCALE_MODEL", "ModelError", "upscale"]
