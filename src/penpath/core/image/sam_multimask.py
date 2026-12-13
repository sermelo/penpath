"""Multi-mask MobileSAM prompts via the standard SAM protocol (experiment #246).

The AnyLabeling export used by :mod:`penpath.core.image.sam_segment` bakes the
decoder to a single mask, which caused the granularity ambiguity (a point on
Santa's face returned head+beard only, with no whole/part/subpart choice).
This module adds the standard SAM protocol, with a self-exported encoder
(1024x1024 normalised input) and the official MobileSAM mask decoder with
``return_single_mask=False`` — the decoder then returns several candidate
masks at different granularities with predicted IoU scores, exactly the
whole/part/subpart choice ``SamPredictor`` gives.

Both files are self-exports (``tests/benchmarks/export246_multimask.py``,
torch export-only), held in the model cache until penpath release assets
exist. Licences: MobileSAM / SAM are Apache-2.0.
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

ENCODER_SHA256 = "21729cf7865f6cf52afa82ef8f79beab773e065e82ef4507bbcfd56ebb8e221f"
DECODER_SHA256 = "9b44060ad13ac1689d58785772f8296e3f0c2707c650582a804e3a0148626851"
"""SHA-256 of the two self-exports (see ``tests/benchmarks/export246_multimask.py``)."""

_INPUT_SIZE = 1024
_MEAN = np.array([123.675, 116.28, 103.53], dtype=np.float32)
_STD = np.array([58.395, 57.12, 57.375], dtype=np.float32)

Point = tuple[float, float]
Box = tuple[float, float, float, float]


def _paths() -> tuple[Path, Path]:
    """Cache paths of the two self-exports, checked by SHA-256."""
    cache = cache_dir() / "models"
    targets = (
        (cache / "mobile-sam-encoder-std.onnx", ENCODER_SHA256, "encoder"),
        (cache / "mobile-sam-decoder-multi.onnx", DECODER_SHA256, "multi-mask decoder"),
    )
    for path, expected, label in targets:
        if not path.exists() or file_sha256(path) != expected:
            raise ModelError(
                f"{label} self-export is missing or corrupt in the cache; "
                "run tests/benchmarks/export246_multimask.py (needs torch)"
            )
    return targets[0][0], targets[1][0]


def _transform_size(size: tuple[int, int]) -> tuple[int, int]:
    """SAM's resize: long side to 1024, aspect kept."""
    width, height = size
    scale = _INPUT_SIZE / max(width, height)
    return int(width * scale + 0.5), int(height * scale + 0.5)


def _encoder_input(image: Image.Image) -> NDArray[np.float32]:
    rgb = image.convert("RGB")
    nw, nh = _transform_size(rgb.size)
    array = np.asarray(rgb.resize((nw, nh), Image.Resampling.BILINEAR), dtype=np.float32)
    canvas = np.zeros((_INPUT_SIZE, _INPUT_SIZE, 3), dtype=np.float32)
    canvas[:nh, :nw] = array
    canvas = (canvas - _MEAN) / _STD
    return np.ascontiguousarray(canvas.transpose(2, 0, 1)[None])


def _prompt_tensors(
    points: list[Point],
    labels: list[int] | None,
    box: Box | None,
    size: tuple[int, int],
) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
    coords: list[Point] = list(points)
    values: list[int] = list(labels) if labels is not None else [1] * len(points)
    if len(values) != len(coords):
        raise ValueError("labels must have the same length as points")
    if box is not None:
        x0, y0, x1, y1 = box
        coords += [(x0, y0), (x1, y1)]
        values += [2, 3]
    if not coords:
        raise ValueError("at least one point or a box is needed")
    width, height = size
    scale = _INPUT_SIZE / max(width, height)
    for x, y in coords:
        if not (0.0 <= x < width and 0.0 <= y < height):
            raise ValueError(f"prompt point ({x:g}, {y:g}) is outside {width}x{height}")
    array = np.asarray(coords, dtype=np.float64) * scale
    return np.ascontiguousarray(array[None], dtype=np.float32), np.asarray(
        values, dtype=np.float32
    )[None]


def prompt_masks(
    image: Image.Image,
    points: list[Point] | None = None,
    labels: list[int] | None = None,
    box: Box | None = None,
    *,
    download: bool = True,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[list[NDArray[np.bool_]], NDArray[np.float64]]:
    """All candidate masks (whole/part/subpart) for one prompt set.

    Parameters
    ----------
    image : PIL.Image.Image
        Photo in any mode; converted to RGB.
    points, labels, box
        Prompts in original-image pixels.
    download, progress
        Unused today (self-exports are cache-based); kept for symmetry.

    Returns
    -------
    tuple[list[numpy.ndarray], numpy.ndarray]
        Boolean masks ``(height, width)``, one per candidate, and their
        predicted IoU scores (ranking hints, not calibrated probabilities).
    """
    del download, progress
    encoder_path, decoder_path = _paths()
    encoder: Any = onnx_session(encoder_path, purpose="encoding the photo for prompts")
    decoder: Any = onnx_session(decoder_path, purpose="answering the prompt")
    embedding = encoder.run(None, {encoder.get_inputs()[0].name: _encoder_input(image)})[0]
    coords, values = _prompt_tensors(points or [], labels, box, image.convert("RGB").size)
    width, height = image.convert("RGB").size
    feeds = {
        "image_embeddings": embedding,
        "point_coords": coords,
        "point_labels": values,
        "mask_input": np.zeros((1, 1, 256, 256), dtype=np.float32),
        "has_mask_input": np.zeros((1,), dtype=np.float32),
        "orig_im_size": np.array([height, width], dtype=np.float32),
    }
    masks_out, scores_out, _low_res = decoder.run(None, feeds)
    masks = np.asarray(masks_out, dtype=np.float64)[0] > 0.0
    scores = np.asarray(scores_out, dtype=np.float64).reshape(-1)
    return [np.asarray(mask, dtype=bool) for mask in masks], scores


__all__ = [
    "DECODER_SHA256",
    "ENCODER_SHA256",
    "Box",
    "Point",
    "prompt_masks",
]
