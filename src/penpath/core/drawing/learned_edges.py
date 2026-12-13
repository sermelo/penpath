"""Learned edge responses for feature lines (optional, ``penpath[ml]``).

Experiment for #244: TEED (248 KB) and DexiNed (47 MB) ONNX exports run on
the CPU with onnxruntime, downloaded once into the cache and SHA-256 pinned,
exactly like the depth and cut-out models. The response (edge probability,
0 - 1) replaces the XDoG response in :mod:`penpath.core.drawing.feature_lines`;
thinning, tracing and joining downstream are unchanged.

Licences: TEED code and the released BIPED checkpoints are MIT (the BIPED
training dataset itself is CC BY-NC; the checkpoint authors state the MIT
licence covers the checkpoints). DexiNed's OpenCV-zoo ONNX export is MIT.
See the #244 comment for the full provenance notes before shipping either
file from the penpath project itself.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from penpath.core.image.depth_model import ModelError, ModelFile, model_path, onnx_session

if TYPE_CHECKING:
    from collections.abc import Callable

TEED_MODEL = ModelFile(
    name="teed.onnx",
    url=(
        "https://huggingface.co/Shaboomi/teed-onnx/resolve/"
        "21b62020eba372c54ef1d9c07f9a3eb8adc364ab/teed.onnx"
    ),
    sha256="b81f5787d21a6021a3608f9db2e0bbb5d8c1df0ed0938abd9522128f3dba1f98",
    size_bytes=248_429,
    licence="MIT (code and BIPED checkpoints; training data CC BY-NC)",
)
"""TEED epoch-5 checkpoint exported to ONNX (unofficial export, pinned)."""

DEXINED_MODEL = ModelFile(
    name="dexined.onnx",
    url=(
        "https://huggingface.co/opencv/edge_detection_dexined/resolve/"
        "01a752eb4006688376e576dc24941c54608f6dd0/edge_detection_dexined_2024sep.onnx"
    ),
    sha256="a50d01dc8481549c7dedb9eb3e0123b810a016520df75e4669a504609982cdd0",
    size_bytes=47_235_563,
    licence="MIT",
)
"""DexiNed ONNX export from the OpenCV model zoo (fixed 640x480 input)."""

EDGE_MODELS: dict[str, ModelFile] = {"teed": TEED_MODEL, "dexined": DEXINED_MODEL}
"""Learned edge models usable as ``edge_model`` settings, by name."""

_TEED_MEAN = np.array([104.007, 116.669, 122.679], dtype=np.float32)
_DEXINED_MEAN = np.array([103.5, 116.2, 123.6], dtype=np.float32)
_DEXINED_INPUT_WH = (640, 480)
"""Fixed (width, height) input of the zoo DexiNed export."""
_TEED_FLOOR = 1.0 / (1.0 + float(np.exp(0.25)))
"""TEED's background floor: sigmoid(-0.25); the raw response never goes below it."""


def _sigmoid(values: NDArray[np.float32]) -> NDArray[np.float64]:
    return np.asarray(1.0 / (1.0 + np.exp(-values)), dtype=np.float64)


def _teed_response(session: object, image: Image.Image) -> NDArray[np.float64]:
    """TEED edge probability at the image's own size (padded to a multiple of 8)."""
    width, height = image.size
    pad_w = -width % 8
    pad_h = -height % 8
    array = np.asarray(image.convert("RGB"), dtype=np.float32)[:, :, ::-1].copy()
    array -= _TEED_MEAN
    if pad_w or pad_h:
        array = np.pad(array, ((0, pad_h), (0, pad_w), (0, 0)), mode="edge")
    batch = np.ascontiguousarray(array.transpose(2, 0, 1)[None])
    name = session.get_inputs()[0].name  # type: ignore[attr-defined]
    output = session.run(None, {name: batch})[0]  # type: ignore[attr-defined]
    response = np.asarray(output, dtype=np.float64)[0, 0][:height, :width]
    # Rescale so the background floor is 0 (otherwise hysteresis at any
    # threshold below the floor keeps the whole page).
    scaled = (response - _TEED_FLOOR) / (1.0 - _TEED_FLOOR)
    return np.asarray(np.clip(scaled, 0.0, 1.0), dtype=np.float64)


def _dexined_response(session: object, image: Image.Image) -> NDArray[np.float64]:
    """DexiNed fused edge probability, upscaled back to the image's size.

    The zoo export takes a fixed 640x480 BGR input (mean subtracted, no
    scaling), so photos are squashed to that shape for the model and the
    response is stretched back.
    """
    rgb = image.convert("RGB")
    small = rgb.resize(_DEXINED_INPUT_WH, Image.Resampling.BICUBIC)
    array = np.asarray(small, dtype=np.float32)[:, :, ::-1].copy()
    array -= _DEXINED_MEAN
    batch = np.ascontiguousarray(array.transpose(2, 0, 1)[None])
    name = session.get_inputs()[0].name  # type: ignore[attr-defined]
    try:
        outputs = session.run(None, {name: batch})  # type: ignore[attr-defined]
    except Exception as error:  # re-raised as ModelError below
        # The zoo export is block-quantized QDQ, which onnxruntime's CPU
        # provider rejects; surface that instead of a raw runtime error.
        raise ModelError(
            f"dexined zoo ONNX export does not run on onnxruntime ({error}); "
            "a float self-export would be needed (see the #244 experiment)"
        ) from error
    fused = _sigmoid(np.asarray(outputs[-1], dtype=np.float32)[0, 0])
    restored = Image.fromarray(fused.astype(np.float32), mode="F").resize(
        image.size, Image.Resampling.BICUBIC
    )
    return np.asarray(restored, dtype=np.float64)


def learned_edge_response(
    image: Image.Image,
    model: str = "teed",
    *,
    download: bool = True,
    progress: Callable[[int, int], None] | None = None,
) -> NDArray[np.float64]:
    """Edge-probability response (0 - 1) of a learned edge model at ``image``'s size.

    Parameters
    ----------
    image : PIL.Image.Image
        Photo in any mode; converted to RGB.
    model : str
        ``"teed"`` (default) or ``"dexined"``; see :data:`EDGE_MODELS`.
    download : bool
        Download when missing (default). False raises instead.
    progress : Callable[[int, int], None] | None
        Called with ``(bytes_done, bytes_total)`` while downloading.

    Returns
    -------
    numpy.ndarray
        Response with shape ``(height, width)``, values in [0, 1] with the
        background at 0 (TEED's raw floor of about 0.44 is rescaled away).

    Raises
    ------
    ModelError
        If ``model`` is unknown, the ``ml`` extra is missing, or the model
        cannot be obtained.
    """
    if model not in EDGE_MODELS:
        choices = ", ".join(sorted(EDGE_MODELS))
        raise ValueError(f"unknown edge model {model!r}; expected one of: {choices}")
    path = model_path(EDGE_MODELS[model], download=download, progress=progress)
    session = onnx_session(path, purpose="finding learned edges")
    if model == "teed":
        return _teed_response(session, image)
    return _dexined_response(session, image)


__all__ = [
    "DEXINED_MODEL",
    "EDGE_MODELS",
    "TEED_MODEL",
    "learned_edge_response",
]
