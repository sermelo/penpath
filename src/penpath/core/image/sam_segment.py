"""Promptable subject masks with MobileSAM (optional, ``penpath[ml]``).

Experiment for #246 (part of #239): instead of the automatic cut-out
subject (``subject_mask``), the user points at what they mean. MobileSAM
replaces SAM's heavyweight ViT-H image encoder with a TinyViT (5 M
parameters); the mask decoder is SAM's own. The encoder runs once per
photo and its embedding is reused for every prompt.

The encoder/decoder pair is the community ONNX export consumed by
AnyLabeling (``vietanhdev/segment-anything-onnx-models``), redistributing
the upstream MobileSAM weights unchanged under Apache-2.0. That export
pair speaks AnyLabeling's canvas protocol, not SAM ``SamPredictor``'s:
the encoder takes raw 0-255 pixels letterboxed into a fixed 1024x684
canvas (normalisation happens inside the graph), prompts are scaled
into canvas coordinates with a padding point appended, ``orig_im_size``
is the canvas size, and masks come back in canvas space to be cropped
and stretched to the photo. This module implements exactly that
protocol; feeding the export SAM's 1024x1024 normalised input produces
garbage (measured during the experiment).

Everything here is optional: penpath works without onnxruntime, and the
automatic ``cutout`` subject remains the default path.
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from penpath.core.image.depth_model import (
    ModelError,
    ModelFile,
    file_sha256,
    model_path,
    onnx_session,
)

if TYPE_CHECKING:
    from collections.abc import Callable

SAM_ZIP_MODEL = ModelFile(
    name="mobile_sam_20230629.zip",
    url=(
        "https://huggingface.co/vietanhdev/segment-anything-onnx-models/resolve/"
        "9effc01a9e135621d710d49159f1ffb0b6f724dc/mobile_sam_20230629.zip"
    ),
    sha256="41aff2660b7531becfee21fb257c49933ddc892c554507bdb775bf504d443942",
    size_bytes=36_655_105,
    licence="Apache-2.0",
)
"""Bundle with the MobileSAM encoder and SAM decoder ONNX files (one download)."""

_ENCODER_MEMBER = "mobile_sam.encoder.onnx"
_ENCODER_SHA256 = "20deef402855b31222b528f52b04807e41ebe47216ac0e39a0729f43491a0209"
_DECODER_MEMBER = "sam_vit_h_4b8939.decoder.onnx"
_DECODER_SHA256 = "22cf85e35d14182f4b4712364264c06b22edbef63f065189586f080ef4e2f325"


def _sam_paths(
    download: bool = True,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[Path, Path]:
    """Return encoder and decoder paths, extracting the bundle on first use.

    The bundle and both extracted files are SHA-256 checked; a mismatch
    raises :class:`ModelError` and the bad extraction is deleted.
    """
    zip_path = model_path(SAM_ZIP_MODEL, download=download, progress=progress)
    targets = (
        (zip_path.parent / "mobile-sam-encoder.onnx", _ENCODER_MEMBER, _ENCODER_SHA256),
        (zip_path.parent / "mobile-sam-decoder.onnx", _DECODER_MEMBER, _DECODER_SHA256),
    )
    for target, member, expected in targets:
        if target.exists():
            continue
        with zipfile.ZipFile(zip_path) as bundle:
            if member not in bundle.namelist():
                raise ModelError(f"model bundle {zip_path.name} has no {member}")
            target.write_bytes(bundle.read(member))
        digest = file_sha256(target)
        if digest != expected:
            target.unlink()
            raise ModelError(
                f"extracted {member} checksum mismatch (got {digest}, "
                f"expected {expected}); the file was deleted, try again"
            )
    return targets[0][0], targets[1][0]


_CANVAS_W, _CANVAS_H = 1024, 684
_LONG_SIDE = 1024

Point = tuple[float, float]
"""An ``(x, y)`` prompt point in original-image pixels."""
Box = tuple[float, float, float, float]
"""A box prompt ``(x0, y0, x1, y1)`` in original-image pixels."""


def _canvas_geometry(size: tuple[int, int]) -> tuple[float, tuple[int, int]]:
    """Canvas scale and content size for a ``(width, height)`` photo.

    The photo is scaled by ``min(1024/w, 684/h)`` and pasted top-left into
    the 1024x684 canvas; content size rounds like the reference
    implementation's (``int(x + 0.5)`` per axis).
    """
    width, height = size
    scale = min(_CANVAS_W / width, _CANVAS_H / height)
    return scale, (int(width * scale + 0.5), int(height * scale + 0.5))


def _encoder_input(image: Image.Image) -> NDArray[np.float32]:
    """Raw-pixel letterboxed encoder input, ``(684, 1024, 3)`` float32."""
    rgb = image.convert("RGB")
    _scale, (nw, nh) = _canvas_geometry(rgb.size)
    small = rgb.resize((nw, nh), Image.Resampling.BILINEAR)
    canvas = np.zeros((_CANVAS_H, _CANVAS_W, 3), dtype=np.float32)
    canvas[:nh, :nw] = np.asarray(small, dtype=np.float32)
    return canvas


def _prompt_tensors(
    points: list[Point],
    labels: list[int] | None,
    box: Box | None,
    size: tuple[int, int],
    canvas_scale: float,
) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
    """Prompts in canvas coordinates, padding point appended.

    Coordinates follow the reference consumer: first scaled as if the
    long side were resized to 1024 (per-axis ratios), then by the canvas
    scale. A ``(0, 0)`` point with label -1 is appended, as the export's
    decoder expects it.
    """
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
    for x, y in coords:
        if not (0.0 <= x < width and 0.0 <= y < height):
            raise ValueError(f"prompt point ({x:g}, {y:g}) is outside {width}x{height}")
    long_scale = _LONG_SIDE / max(width, height)
    ratio_x = int(width * long_scale + 0.5) / width * canvas_scale
    ratio_y = int(height * long_scale + 0.5) / height * canvas_scale
    array = np.asarray(coords, dtype=np.float64)
    transformed = np.empty_like(array)
    transformed[:, 0] = array[:, 0] * ratio_x
    transformed[:, 1] = array[:, 1] * ratio_y
    padded = np.vstack([transformed, [[0.0, 0.0]]])
    label_array = np.asarray([*values, -1], dtype=np.float32)
    return np.ascontiguousarray(padded[None], dtype=np.float32), label_array[None]


class PromptSegmenter:
    """MobileSAM with the image encoded once and prompts answered per click.

    Parameters
    ----------
    download : bool
        Download the model bundle when missing (default). False raises
        instead, through :func:`penpath.core.image.depth_model.model_path`.
    progress : Callable[[int, int], None] | None
        Called with ``(bytes_done, bytes_total)`` while downloading.
    """

    def __init__(
        self,
        *,
        download: bool = True,
        progress: Callable[[int, int], None] | None = None,
    ) -> None:
        encoder_path, decoder_path = _sam_paths(download=download, progress=progress)
        self._encoder: Any = onnx_session(encoder_path, purpose="choosing the subject by prompt")
        self._decoder: Any = onnx_session(decoder_path, purpose="choosing the subject by prompt")
        self._embedding: NDArray[np.float32] | None = None
        self._size: tuple[int, int] = (0, 0)
        self._scale: float = 1.0
        self._content: tuple[int, int] = (0, 0)

    def encode(self, image: Image.Image) -> None:
        """Encode ``image`` so :meth:`masks` can answer prompts for it."""
        rgb = image.convert("RGB")
        self._size = rgb.size
        self._scale, self._content = _canvas_geometry(rgb.size)
        batch = _encoder_input(rgb)
        name = self._encoder.get_inputs()[0].name
        output = self._encoder.run(None, {name: batch})[0]
        self._embedding = np.asarray(output, dtype=np.float32)

    def masks(
        self,
        points: list[Point] | None = None,
        labels: list[int] | None = None,
        box: Box | None = None,
    ) -> tuple[NDArray[np.bool_], NDArray[np.float64]]:
        """Return the decoder's candidate mask(s) and predicted IoU score(s).

        This export's decoder is baked single-mask, so both arrays have
        length 1.

        Parameters
        ----------
        points : list[tuple[float, float]] | None
            ``(x, y)`` points in original-image pixels.
        labels : list[int] | None
            1 for foreground, 0 for background, per point. Default: all 1.
        box : tuple[float, float, float, float] | None
            ``(x0, y0, x1, y1)`` box prompt in original-image pixels.

        Returns
        -------
        tuple[numpy.ndarray, numpy.ndarray]
            Boolean masks ``(n, height, width)`` at the encoded image's
            size and the predicted IoU score of each.
        """
        if self._embedding is None:
            raise ValueError("call encode(image) before masks()")
        coords, values = _prompt_tensors(points or [], labels, box, self._size, self._scale)
        feeds = {
            "image_embeddings": self._embedding,
            "point_coords": coords,
            "point_labels": values,
            "mask_input": np.zeros((1, 1, 256, 256), dtype=np.float32),
            "has_mask_input": np.zeros((1,), dtype=np.float32),
            "orig_im_size": np.array([_CANVAS_H, _CANVAS_W], dtype=np.float32),
        }
        masks_out, scores_out, _low_res = self._decoder.run(None, feeds)
        canvas = np.asarray(masks_out, dtype=np.float64)[0]  # (n, 684, 1024) logits
        content_w, content_h = self._content
        restored = []
        for mask in canvas:
            cropped = Image.fromarray(mask[:content_h, :content_w].astype(np.float32), mode="F")
            back = cropped.resize(self._size, Image.Resampling.BILINEAR)
            restored.append(np.asarray(back, dtype=np.float64) > 0.0)
        scores = np.asarray(scores_out, dtype=np.float64).reshape(-1)
        return np.asarray(restored, dtype=bool), scores

    def mask(
        self,
        points: list[Point] | None = None,
        labels: list[int] | None = None,
        box: Box | None = None,
    ) -> NDArray[np.bool_]:
        """Return the highest-scoring candidate mask for the given prompts.

        Parameters and returns are as in :meth:`masks`; the result is the
        single boolean mask ``(height, width)`` with the best predicted IoU.
        """
        candidates, scores = self.masks(points, labels, box)
        return np.asarray(candidates[int(np.argmax(scores))], dtype=bool)


def prompt_mask(
    image: Image.Image,
    points: list[Point] | None = None,
    labels: list[int] | None = None,
    box: Box | None = None,
    *,
    download: bool = True,
    progress: Callable[[int, int], None] | None = None,
) -> NDArray[np.float64]:
    """Subject mask for one prompt set, encoding the image first.

    Convenience wrapper around :class:`PromptSegmenter` for a single
    prompt; use the class when several prompts share one photo.

    Parameters
    ----------
    image : PIL.Image.Image
        The photo (any mode).
    points, labels, box
        Prompts in original-image pixels; see :meth:`PromptSegmenter.masks`.
    download, progress
        As in :class:`PromptSegmenter`.

    Returns
    -------
    numpy.ndarray
        Soft mask ``(height, width)`` in [0, 1] (1 = selected subject),
        shaped like the masks :func:`penpath.core.image.cutout.subject_mask`
        returns, so :func:`penpath.core.image.cutout.apply_mask` accepts it.
    """
    segmenter = PromptSegmenter(download=download, progress=progress)
    segmenter.encode(image)
    return segmenter.mask(points, labels, box).astype(np.float64)


__all__ = [
    "SAM_ZIP_MODEL",
    "Box",
    "Point",
    "PromptSegmenter",
    "prompt_mask",
]
