"""Mask the object you point at (optional, ``penpath[ml]``).

``penpath cutout`` finds the subject on its own: people, or the main subject
(``--subject any``). When that is not the part you want (only the helmet the
astronaut holds, the whole Santa rather than his face, one person out of a
group), point at it instead: MobileSAM (Zhang et al. 2023, Apache-2.0), a small
version of Segment Anything, turns one or more points or a box into a mask.
It runs on the CPU with onnxruntime: about 1.3 s to read the photo and 0.1 s
per answer on a 4-core laptop.

The model answers with several candidate masks: for one point (ambiguous: a
point on a face could mean the face, the head or the whole person) its three
whole / part / subpart answers. ``part="auto"`` takes the one it is most sure
of, after dropping almost empty and almost whole-photo ones; ``whole``,
``part`` and ``detail`` take the largest, middle and smallest instead (#246).

The two ONNX files (image encoder 28 MB, mask decoder 17 MB) are penpath's own
conversion of the published MobileSAM weights (export script and checksums on
the ``models-v2`` release), downloaded once into the cache and SHA-256 checked
like the other models.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

import numpy as np
from PIL import Image

from penpath.core.image.depth_model import ModelError, ModelFile, model_path, onnx_session

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from numpy.typing import NDArray

_RELEASE = "https://github.com/sermelo/penpath/releases/download/models-v2/"

ENCODER_MODEL = ModelFile(
    name="mobilesam-encoder.onnx",
    url=_RELEASE + "mobilesam-encoder.onnx",
    sha256="5b7d2f94a9347b6e041cfe2e9b5909e5c278149c9bb2c7fb854a05cd5f822b4b",
    size_bytes=28_055_106,
    licence="Apache-2.0",
)
"""MobileSAM TinyViT image encoder (1024 x 1024 RGB, 0-255; normalises inside)."""

DECODER_MODEL = ModelFile(
    name="mobilesam-decoder.onnx",
    url=_RELEASE + "mobilesam-decoder.onnx",
    sha256="3c0cbdccf0c099971fab77865180194726473363cab3f05e9792815e7fe4ed5b",
    size_bytes=16_509_691,
    licence="Apache-2.0",
)
"""SAM mask decoder with MobileSAM weights, all four mask outputs (SAM ONNX protocol)."""

Part = Literal["auto", "whole", "part", "detail"]
PARTS: tuple[Part, ...] = ("auto", "whole", "part", "detail")
"""Which candidate a single point gives, see :func:`prompt_mask`."""

MASK_SIZE = 256
"""Resolution of SAM's masks before upscaling (sets the edge refinement window)."""

Point = tuple[float, float]
Box = tuple[float, float, float, float]

INPUT_SIZE = 1024
"""Encoder input side: the photo's long side is scaled to this."""

_PIXEL_MEAN = np.array([123.675, 116.28, 103.53], dtype=np.float32)
_MIN_SHARE = 0.005
_MAX_SHARE = 0.95


def _scale(size: tuple[int, int]) -> float:
    return INPUT_SIZE / max(size)


def encoder_input(image: Image.Image) -> NDArray[np.float32]:
    """Prepare the photo for the encoder: long side 1024, top-left, ``(1, 3, 1024, 1024)``.

    The exported encoder normalises by itself, so pixels stay 0-255; the
    padding is the mean colour, which the encoder's normalisation turns into
    zeros, as SAM pads.
    """
    rgb = image.convert("RGB")
    scale = _scale(rgb.size)
    width, height = (round(rgb.width * scale), round(rgb.height * scale))
    pixels = np.asarray(rgb.resize((width, height), Image.Resampling.BILINEAR), np.float32)
    canvas = np.broadcast_to(_PIXEL_MEAN, (INPUT_SIZE, INPUT_SIZE, 3)).copy()
    canvas[:height, :width] = pixels
    return np.ascontiguousarray(canvas.transpose(2, 0, 1)[None])


def prompt_tensors(
    size: tuple[int, int],
    points: Sequence[Point] = (),
    exclude: Sequence[Point] = (),
    box: Box | None = None,
) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
    """Turn prompts in photo pixels into the decoder's ``point_coords`` and ``point_labels``.

    Labels follow SAM: 1 keep, 0 leave out, 2 and 3 the box corners, and a
    ``(0, 0)`` point labelled -1 as padding when there is no box.

    Raises
    ------
    ValueError
        If there is no point to keep and no box, or a prompt lies outside the photo.
    """
    width, height = size
    if not points and box is None:
        raise ValueError("give at least one point on the object, or a box round it")
    coords: list[Point] = [*points, *exclude]
    labels = [1.0] * len(points) + [0.0] * len(exclude)
    for x, y in coords:
        if not (0 <= x < width and 0 <= y < height):
            raise ValueError(f"point {x:g},{y:g} is outside the {width}x{height} photo")
    if box is None:
        scaled = [(x * _scale(size), y * _scale(size)) for x, y in coords] + [(0.0, 0.0)]
        labels.append(-1.0)
    else:
        x0, y0, x1, y1 = box
        if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
            raise ValueError(
                f"box {x0:g},{y0:g},{x1:g},{y1:g} must be left,top,right,bottom "
                f"inside the {width}x{height} photo"
            )
        corners = [(x0, y0), (x1, y1)]
        scaled = [(x * _scale(size), y * _scale(size)) for x, y in [*coords, *corners]]
        labels += [2.0, 3.0]
    return (
        np.asarray([scaled], dtype=np.float32),
        np.asarray([labels], dtype=np.float32),
    )


def choose(
    logits: NDArray[np.float32],
    scores: NDArray[np.float32],
    *,
    ambiguous: bool,
    part: Part = "auto",
) -> int:
    """Index of the candidate mask to use.

    ``logits`` are the decoder's four masks ``(4, height, width)`` and
    ``scores`` their predicted quality. One point (``ambiguous``) chooses
    among masks 1-3, SAM's whole / part / subpart answers; other prompts
    among all four. Masks covering less than 0.5 % or more than 95 % of the
    photo are dropped (a badge under the point, the whole frame) unless
    nothing else is left. ``auto`` then takes the best-scored, ``whole`` /
    ``part`` / ``detail`` the largest / middle / smallest.
    """
    candidates = (1, 2, 3) if ambiguous else (0, 1, 2, 3)
    shares = {index: float((logits[index] > 0).mean()) for index in candidates}
    kept = [i for i in candidates if _MIN_SHARE <= shares[i] <= _MAX_SHARE] or list(candidates)
    if part == "auto":
        return max(kept, key=lambda i: float(scores[i]))
    by_size = sorted(kept, key=lambda i: shares[i], reverse=True)
    position = {"whole": 0, "part": len(by_size) // 2, "detail": len(by_size) - 1}[part]
    return by_size[position]


def prompt_mask(
    image: Image.Image,
    points: Sequence[Point] = (),
    *,
    exclude: Sequence[Point] = (),
    box: Box | None = None,
    part: Part = "auto",
    download: bool = True,
    progress: Callable[[int, int], None] | None = None,
) -> NDArray[np.float64]:
    """Mask of the object at the given points or in the given box, 0 - 1, at the photo's size.

    Parameters
    ----------
    image : PIL.Image.Image
        The photo (any mode).
    points : sequence of (x, y)
        Points on the object, in photo pixels (0,0 top left).
    exclude : sequence of (x, y)
        Points on things to leave out.
    box : (left, top, right, bottom) | None
        A box round the object, in photo pixels.
    part : {"auto", "whole", "part", "detail"}
        Which candidate mask (see :func:`choose`); ``auto`` by default.
    download : bool
        Download the models (45 MB) when they are not cached yet (default).
    progress : Callable[[int, int], None] | None
        Download progress callback, see :func:`penpath.core.image.depth_model.model_path`.

    Returns
    -------
    numpy.ndarray
        ``(height, width)`` mask, 1 on the object. It is hard-edged (0 or 1);
        :func:`penpath.core.image.cutout.refine_edges` softens it onto the photo's edges.

    Raises
    ------
    ModelError
        If the ``ml`` extra is missing or the models cannot be obtained.
    ValueError
        If there is no prompt, a prompt is outside the photo, or ``part`` is unknown.
    """
    if part not in PARTS:
        raise ValueError(f"part must be one of {list(PARTS)}, got {part!r}")
    rgb = image.convert("RGB")
    coords, labels = prompt_tensors(rgb.size, points, exclude, box)
    encoder: Any = onnx_session(
        model_path(ENCODER_MODEL, download=download, progress=progress), "reading the photo"
    )
    decoder: Any = onnx_session(
        model_path(DECODER_MODEL, download=download, progress=progress), "masking the object"
    )
    embedding = encoder.run(None, {"image": encoder_input(rgb)})[0]
    feeds = {
        "image_embeddings": embedding,
        "point_coords": coords,
        "point_labels": labels,
        "mask_input": np.zeros((1, 1, 256, 256), dtype=np.float32),
        "has_mask_input": np.zeros((1,), dtype=np.float32),
        "orig_im_size": np.array([rgb.height, rgb.width], dtype=np.float32),
    }
    masks, scores, _low = decoder.run(None, feeds)
    logits = np.asarray(masks, dtype=np.float32)[0]
    ambiguous = len(points) == 1 and not exclude and box is None
    index = choose(logits, np.asarray(scores, np.float32)[0], ambiguous=ambiguous, part=part)
    return np.asarray(logits[index] > 0, dtype=np.float64)


__all__ = [
    "DECODER_MODEL",
    "ENCODER_MODEL",
    "INPUT_SIZE",
    "MASK_SIZE",
    "PARTS",
    "Box",
    "ModelError",
    "Part",
    "Point",
    "choose",
    "encoder_input",
    "prompt_mask",
    "prompt_tensors",
]
