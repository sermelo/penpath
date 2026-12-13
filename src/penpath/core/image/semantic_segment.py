"""Semantic segmentation labels with a small torchvision model (#248).

LR-ASPP MobileNetV3-Large (and the larger DeepLabV3-MobileNetV3) ONNX
exports run on the CPU with onnxruntime: VOC-21 class labels per pixel
(person, cat, car, background, ...). Intended use is per-region drawing
styles: each region gets its own PFM or stays paper.

The ONNX files used for the experiment are self-exports of the official
torchvision weights (``tests/benchmarks/export248_onnx.py``, torch needed
only for that export step). They are **not yet hosted** as a penpath
release asset, so this module looks only in the model cache and says so
when the file is missing — hosting them like the upscale model
(``models-v1``) is the follow-up if #248 is kept.

Licences: torchvision code and weights are BSD-3-Clause as distributed by
PyTorch; the weights were trained on COCO 2017 (annotations CC BY 4.0,
images under mixed Flickr terms — see the #248 comment). VOC-21 has no
sky/building/tree classes: landscapes and architecture come back almost
entirely as ``background``.

Everything here is optional: penpath works without onnxruntime.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from penpath.core.image.depth_model import ModelError, cache_dir, file_sha256, onnx_session

if TYPE_CHECKING:
    from collections.abc import Callable

VOC_CLASSES: tuple[str, ...] = (
    "__background__",
    "aeroplane",
    "bicycle",
    "bird",
    "boat",
    "bottle",
    "bus",
    "car",
    "cat",
    "chair",
    "cow",
    "diningtable",
    "dog",
    "horse",
    "motorbike",
    "person",
    "pottedplant",
    "sheep",
    "sofa",
    "train",
    "tvmonitor",
)
"""VOC-21 label names by index, as in torchvision's weight metadata."""

SEMANTIC_MODELS: dict[str, str] = {
    "lraspp": "02e17fcc0b4ee58a0a78443b7c758cd3b7041f9bcbdaf0ed72c392c0c8accdf4",
    "deeplabv3mv3": "aa86e25bb2721b1dca1a67f40a09976ec8f8bdc64baeed415c52b720122e8a88",
}
"""Self-exported ONNX models by name, with their SHA-256 checksums."""

_SHORT_SIDE = 520
_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def _model_path(model: str) -> Path:
    """Cache path of a semantic model's ONNX export, checked by SHA-256.

    Raises
    ------
    ModelError
        If the export is not in the cache yet (run the export script in
        ``tests/benchmarks/export248_onnx.py``), or its checksum differs.
    """
    path = cache_dir() / "models" / f"{model}.onnx"
    if not path.exists():
        raise ModelError(
            f"semantic model {model!r} is not in the cache ({path}); "
            "export it once with tests/benchmarks/export248_onnx.py "
            "(needs torch in a scratch venv) — a hosted release asset "
            "is the follow-up if this experiment is kept"
        )
    digest = file_sha256(path)
    if digest != SEMANTIC_MODELS[model]:
        raise ModelError(f"cached semantic model {path.name} checksum mismatch (got {digest})")
    return path


def _preprocess(image: Image.Image) -> NDArray[np.float32]:
    """Short side 520, ImageNet normalisation — torchvision's v1 transform."""
    rgb = image.convert("RGB")
    width, height = rgb.size
    scale = _SHORT_SIDE / min(width, height)
    size = (int(width * scale + 0.5), int(height * scale + 0.5))
    array = np.asarray(rgb.resize(size, Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
    array = (array - _MEAN) / _STD
    return np.ascontiguousarray(array.transpose(2, 0, 1)[None])


def semantic_labels(
    image: Image.Image,
    model: str = "lraspp",
    *,
    progress: Callable[[int, int], None] | None = None,
) -> NDArray[np.int64]:
    """VOC-21 class label per pixel of ``image``.

    Parameters
    ----------
    image : PIL.Image.Image
        Photo in any mode; converted to RGB.
    model : str
        ``"lraspp"`` (default, 13 MB, ~0.1 s) or ``"deeplabv3mv3"``
        (43 MB, ~0.25 s); see :data:`SEMANTIC_MODELS`.
    progress : Callable[[int, int], None] | None
        Unused today (no download happens); kept for symmetry with the
        other model loaders.

    Returns
    -------
    numpy.ndarray
        Integer labels with shape ``(height, width)`` at the image's own
        size; values index :data:`VOC_CLASSES`.

    Raises
    ------
    ModelError
        If the ``ml`` extra is missing or the cached export is absent or
        corrupt.
    ValueError
        If ``model`` is unknown.
    """
    del progress
    if model not in SEMANTIC_MODELS:
        choices = ", ".join(sorted(SEMANTIC_MODELS))
        raise ValueError(f"unknown semantic model {model!r}; expected one of: {choices}")
    session: Any = onnx_session(_model_path(model), purpose="labelling photo regions")
    logits = session.run(None, {session.get_inputs()[0].name: _preprocess(image)})[0]
    labels = np.asarray(logits, dtype=np.float64)[0].argmax(axis=0).astype(np.int64)
    restored = Image.fromarray(labels.astype(np.uint8), mode="L").resize(
        image.convert("RGB").size, Image.Resampling.NEAREST
    )
    return np.asarray(restored, dtype=np.int64)


__all__ = [
    "SEMANTIC_MODELS",
    "VOC_CLASSES",
    "semantic_labels",
]
