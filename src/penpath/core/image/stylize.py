"""Simplify a photo with an AnimeGANv2 style model (experiment #251).

The generator repaints the photo in a flat anime style (Shinkai or
Paprika weights), which should leave calmer tone areas for hatching
than the raw photo. The benchmark script compares it against the
existing ``kuwahara``/``bilateral`` filters — the issue's gate is that
a model only wins if it clearly beats those.

Licence warning, measured rather than assumed: the pytorch port's code
is MIT, and the ONNX mirrors used here claim Apache-2.0 on their model
cards, but the upstream AnimeGANv2 weights (trained on film frames)
are released by their author for **non-commercial** use, commercial
use by permission only. Treat these files as quality-measurement-only
until the maintainer clears that; see the #251 comment.

Everything here is optional: penpath works without onnxruntime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from penpath.core.image.depth_model import ModelFile, model_path, onnx_session

if TYPE_CHECKING:
    from collections.abc import Callable

SHINKAI_MODEL = ModelFile(
    name="animeganv2-shinkai.onnx",
    url=(
        "https://huggingface.co/vumichien/AnimeGANv2_Shinkai/resolve/"
        "14924f86716b32dc451808a538d75669eb590660/AnimeGANv2_Shinkai.onnx"
    ),
    sha256="4b57475c2bdc71348a52e6d495abc9e346242619fdb0e519a2957c7c7885c4bb",
    size_bytes=8_649_278,
    licence="Mirror claims Apache-2.0; upstream weights non-commercial (see docstring)",
)
"""AnimeGANv2 Shinkai-style generator, TensorFlow-exported ONNX (NHWC)."""

PAPRIKA_MODEL = ModelFile(
    name="animeganv2-paprika.onnx",
    url=(
        "https://huggingface.co/vumichien/AnimeGANv2_Paprika/resolve/"
        "aff2c6fe956c37d70bf2f80b0e98071997f8b466/AnimeGANv2_Paprika.onnx"
    ),
    sha256="b0a00eb337092b446e6df9d92f7a5de804880b093b229baf2e9e2ba4696b01a2",
    size_bytes=8_649_729,
    licence="Mirror claims Apache-2.0; upstream weights non-commercial (see docstring)",
)
"""AnimeGANv2 Paprika-style generator, TensorFlow-exported ONNX (NHWC)."""

STYLE_MODELS: dict[str, ModelFile] = {"shinkai": SHINKAI_MODEL, "paprika": PAPRIKA_MODEL}
"""Style generators by name."""

_MULTIPLE = 32


def _rounded_size(size: tuple[int, int]) -> tuple[int, int]:
    """Round each side to a multiple of 32 (the generator's stride)."""
    width, height = size
    return (
        max(_MULTIPLE, round(width / _MULTIPLE) * _MULTIPLE),
        max(_MULTIPLE, round(height / _MULTIPLE) * _MULTIPLE),
    )


def stylize(
    image: Image.Image,
    model: str = "shinkai",
    *,
    download: bool = True,
    progress: Callable[[int, int], None] | None = None,
) -> Image.Image:
    """Repaint ``image`` in an AnimeGANv2 style, at the image's own size.

    Parameters
    ----------
    image : PIL.Image.Image
        Photo in any mode; converted to RGB. Sides are rounded to a
        multiple of 32 for the generator and the result stretched back.
    model : str
        ``"shinkai"`` (default) or ``"paprika"``; see :data:`STYLE_MODELS`.
    download : bool
        Download when missing (default). False raises instead.
    progress : Callable[[int, int], None] | None
        Called with ``(bytes_done, bytes_total)`` while downloading.

    Returns
    -------
    PIL.Image.Image
        Stylised RGB image at the input's size.

    Raises
    ------
    ModelError
        If the ``ml`` extra is missing or the model cannot be obtained.
    ValueError
        If ``model`` is unknown.
    """
    if model not in STYLE_MODELS:
        choices = ", ".join(sorted(STYLE_MODELS))
        raise ValueError(f"unknown style model {model!r}; expected one of: {choices}")
    rgb = image.convert("RGB")
    path = model_path(STYLE_MODELS[model], download=download, progress=progress)
    session: Any = onnx_session(path, purpose="simplifying the photo")
    small = rgb.resize(_rounded_size(rgb.size), Image.Resampling.BILINEAR)
    array = np.asarray(small, dtype=np.float32) / 127.5 - 1.0
    output = session.run(None, {session.get_inputs()[0].name: np.ascontiguousarray(array[None])})[0]
    repainted: NDArray[np.float64] = np.asarray(output, dtype=np.float64)[0]
    values = np.clip((repainted + 1.0) / 2.0 * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(values).resize(rgb.size, Image.Resampling.BILINEAR)


__all__ = [
    "PAPRIKA_MODEL",
    "SHINKAI_MODEL",
    "STYLE_MODELS",
    "stylize",
]
