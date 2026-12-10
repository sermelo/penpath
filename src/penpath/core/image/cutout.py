"""Remove a photo's background with a small local model (optional, ``penpath[ml]``).

Two salient-object segmentation models, both Apache-2.0, run on the CPU with
onnxruntime and downloaded once into the cache (pinned file, SHA-256 checked),
like the depth model:

- ``people`` (default): U²-Net human segmentation, 320 px input, about 1.2 s and
  1.1 GB of memory per photo on a 4-core laptop. Keeps every person, also people
  further back in a group.
- ``any``: IS-Net (DIS) general use, 1024 px input, about 3 s and 1.7 GB. For
  subjects that are not people (toys, animals, objects).

The models see the photo at 320 or 1024 px, so their mask is blurry and can sit a
few pixels off the real edge once scaled back up. :func:`refine_edges` snaps it to
the photo's own edges with a colour guided filter (no model).

Both files come from the rembg project's model releases. Nothing here is needed
to use penpath; a cut-out made by any other tool works the same way.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from scipy import ndimage  # type: ignore[import-untyped]

from penpath.core.image.depth_model import (
    ModelFile,
    cache_dir,
    file_sha256,
    model_path,
    onnx_session,
)

if TYPE_CHECKING:
    from collections.abc import Callable

Subject = Literal["people", "any"]
"""Which segmentation model to use: ``people`` (U²-Net human) or ``any`` (IS-Net)."""

_RELEASES = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/"
_IMAGENET = ((0.485, 0.456, 0.406), (0.229, 0.224, 0.225))
_MIN_BLOB_SHARE = 0.15
_REFINE_MAX_SIDE = 2048
"""Longest side the edge refinement works at (memory: ~0.5 GB at 2048 px)."""
MASK_VERSION = 1
"""Bump when :func:`subject_mask` changes, so cached masks are made again."""


@dataclass(frozen=True)
class SegmentationModel:
    """A segmentation model file and how to feed it."""

    file: ModelFile
    input_size: int
    mean: tuple[float, float, float]
    std: tuple[float, float, float]
    scale_to_max: bool
    """Divide the input by its brightest value first (as U²-Net was trained)."""


MODELS: dict[Subject, SegmentationModel] = {
    "people": SegmentationModel(
        file=ModelFile(
            name="u2net_human_seg.onnx",
            url=_RELEASES + "u2net_human_seg.onnx",
            sha256="01eb6a29a5c4d8edb30b56adad9bb3a2a0535338e480724a213e0acfd2d1c73c",
            size_bytes=175_997_641,
            licence="Apache-2.0",
        ),
        input_size=320,
        mean=_IMAGENET[0],
        std=_IMAGENET[1],
        scale_to_max=True,
    ),
    "any": SegmentationModel(
        file=ModelFile(
            name="isnet-general-use.onnx",
            url=_RELEASES + "isnet-general-use.onnx",
            sha256="60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a",
            size_bytes=178_648_008,
            licence="Apache-2.0",
        ),
        input_size=1024,
        mean=(0.5, 0.5, 0.5),
        std=(1.0, 1.0, 1.0),
        scale_to_max=False,
    ),
}
"""Models by subject. U²-Net: Qin et al. 2020; IS-Net: Qin et al. 2022 (DIS)."""


def _infer(session: Any, image: Image.Image, model: SegmentationModel) -> NDArray[np.float64]:
    """Soft mask 0 (background) - 1 (subject) at ``image``'s size."""
    rgb = image.convert("RGB")
    size = (model.input_size, model.input_size)
    pixels = np.asarray(rgb.resize(size, Image.Resampling.BICUBIC), dtype=np.float32) / 255.0
    if model.scale_to_max:
        pixels = pixels / max(float(pixels.max()), 1e-6)
    normalised = (pixels - np.array(model.mean, np.float32)) / np.array(model.std, np.float32)
    batch = normalised.transpose(2, 0, 1)[None].astype(np.float32)
    name = session.get_inputs()[0].name
    raw = np.asarray(session.run(None, {name: batch})[0], dtype=np.float32).squeeze()
    if raw.ndim == 3:
        raw = raw[0]
    low, high = float(raw.min()), float(raw.max())
    scaled = (raw - low) / max(high - low, 1e-6)
    resized = Image.fromarray(scaled).resize(rgb.size, Image.Resampling.BICUBIC)
    return np.clip(np.asarray(resized, dtype=np.float64), 0.0, 1.0)


def clean_mask(mask: NDArray[np.float64]) -> NDArray[np.float64]:
    """Keep the main subjects of a soft mask: drop specks, fill holes.

    Connected parts (at 0.5) smaller than 15 % of the largest are removed, and
    holes inside a subject become subject. Soft edges are kept.
    """
    solid = mask > 0.5
    labels, count = ndimage.label(solid)
    if count == 0:
        return np.zeros_like(mask)
    sizes = np.bincount(labels.ravel())[1:]
    keep = np.isin(labels, 1 + np.flatnonzero(sizes >= _MIN_BLOB_SHARE * sizes.max()))
    filled = ndimage.binary_fill_holes(keep)
    near = ndimage.binary_dilation(keep, iterations=2)
    return np.where(filled & ~keep, 1.0, np.where(near, mask, 0.0))


def _box(values: NDArray[np.float32], radius: int) -> NDArray[np.float32]:
    """Mean over a square window, per channel."""
    size = (2 * radius + 1, 2 * radius + 1) + (1,) * (values.ndim - 2)
    return np.asarray(ndimage.uniform_filter(values, size=size, mode="reflect"))


def _guided(
    guide: NDArray[np.float32], mask: NDArray[np.float32], radius: int, eps: float
) -> NDArray[np.float32]:
    """Guided filter (He et al. 2010) of ``mask`` with a colour ``guide``."""
    mean_guide = _box(guide, radius)
    mean_mask = _box(mask, radius)
    covariance = _box(guide * mask[..., None], radius) - mean_guide * mean_mask[..., None]
    outer = (guide[..., :, None] * guide[..., None, :]).reshape(*mask.shape, 9)
    variance = _box(outer, radius).reshape(*mask.shape, 3, 3)
    variance -= mean_guide[..., :, None] * mean_guide[..., None, :]
    variance += eps * np.eye(3, dtype=np.float32)
    gain = np.linalg.solve(variance, covariance[..., None])[..., 0].astype(np.float32)
    offset = (mean_mask - (gain * mean_guide).sum(-1)).astype(np.float32)
    return np.asarray((_box(gain, radius) * guide).sum(-1) + _box(offset, radius))


def refine_edges(
    mask: NDArray[np.float64], image: Image.Image, *, model_size: int = 320
) -> NDArray[np.float64]:
    """Snap a soft mask's edges to the photo's own edges.

    A colour guided filter with the photo as guide, over a window of about two
    model pixels, moves the mask's transition onto the nearest colour edge; the
    result is then steepened (transition about a quarter as wide), so a drawing
    of the cut-out has one outline, at the real edge.

    Parameters
    ----------
    mask : numpy.ndarray
        ``(height, width)`` mask in ``[0, 1]`` at the photo's size.
    image : PIL.Image.Image
        The photo.
    model_size : int
        Input size of the model that made the mask (sets the window).

    Returns
    -------
    numpy.ndarray
        Refined mask, same shape, in ``[0, 1]``.
    """
    height, width = mask.shape
    scale = min(1.0, _REFINE_MAX_SIDE / max(height, width))
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    guide = np.asarray(image.convert("RGB").resize(size, Image.Resampling.BILINEAR), np.float32)
    small = Image.fromarray(mask.astype(np.float32)).resize(size, Image.Resampling.BILINEAR)
    radius = max(2, round(2 * max(size) / model_size))
    refined = _guided(guide / 255.0, np.asarray(small, np.float32), radius, 1e-3)
    steep = np.clip((refined - 0.5) * 4.0 + 0.5, 0.0, 1.0)
    full = Image.fromarray(steep.astype(np.float32)).resize(
        (width, height), Image.Resampling.BILINEAR
    )
    return np.clip(np.asarray(full, np.float64), 0.0, 1.0)


def subject_mask(
    image: Image.Image,
    subject: Subject = "people",
    *,
    clean: bool = True,
    refine: bool = True,
    download: bool = True,
    progress: Callable[[int, int], None] | None = None,
) -> NDArray[np.float64]:
    """Soft subject mask of a photo, 0 (background) - 1 (subject), at its size.

    Parameters
    ----------
    image : PIL.Image.Image
        The photo (any mode).
    subject : {"people", "any"}
        ``people`` (U²-Net human, default) or ``any`` (IS-Net) for other subjects.
    clean : bool
        Drop small stray parts and fill holes (default True), see :func:`clean_mask`.
    refine : bool
        Snap the edges to the photo's own edges (default True), see :func:`refine_edges`.
    download : bool
        Download the model if it is not cached yet. Default True.
    progress : Callable[[int, int], None] | None
        Download progress callback, see :func:`penpath.core.image.depth_model.model_path`.

    Returns
    -------
    numpy.ndarray
        ``(height, width)`` array in ``[0, 1]``.

    Raises
    ------
    ModelError
        If onnxruntime is missing or the model cannot be obtained.
    ValueError
        If ``subject`` is not ``people`` or ``any``.
    """
    if subject not in MODELS:
        raise ValueError(f"subject must be one of {sorted(MODELS)}, got {subject!r}")
    model = MODELS[subject]
    path = model_path(model.file, download=download, progress=progress)
    mask = _infer(onnx_session(path, "removing the background"), image, model)
    if clean:
        mask = clean_mask(mask)
    return refine_edges(mask, image, model_size=model.input_size) if refine else mask


def apply_mask(
    image: Image.Image, mask: NDArray[np.float64], *, background: str | None = None
) -> Image.Image:
    """Cut a photo out with a soft mask.

    Parameters
    ----------
    image : PIL.Image.Image
        The photo.
    mask : numpy.ndarray
        ``(height, width)`` mask in ``[0, 1]`` (1 = keep), e.g. from :func:`subject_mask`.
    background : str | None
        None (default) returns an RGBA image with the mask as alpha; a colour
        (``"white"``, ``"#ffffff"``) returns RGB composited onto it.

    Returns
    -------
    PIL.Image.Image
        RGBA, or RGB when ``background`` is given.

    Raises
    ------
    ValueError
        If the mask's shape does not match the image.
    """
    rgb = image.convert("RGB")
    if mask.shape != (rgb.height, rgb.width):
        raise ValueError(f"mask shape {mask.shape} does not match image size {rgb.size}")
    alpha = Image.fromarray(np.rint(np.clip(mask, 0.0, 1.0) * 255.0).astype(np.uint8))
    if background is None:
        cut = rgb.copy()
        cut.putalpha(alpha)
        return cut
    out = Image.new("RGB", rgb.size, background)
    out.paste(rgb, mask=alpha)
    return out


def auto_mask_path(image_path: str | Path, image: Image.Image, subject: Subject) -> Path:
    """Subject mask (white = subject) of ``image`` from ``image_path``, made once and cached.

    The cache key is the file's SHA-256, the image size (which reflects EXIF
    orientation), the subject's model and :data:`MASK_VERSION`.
    """
    if subject not in MODELS:
        raise ValueError(f"subject must be one of {sorted(MODELS)}, got {subject!r}")
    key = hashlib.sha256()
    key.update(file_sha256(Path(image_path)).encode())
    key.update(f"{image.size}:{MODELS[subject].file.sha256[:12]}:{MASK_VERSION}".encode())
    target = cache_dir() / "mask" / f"{key.hexdigest()[:32]}.png"
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        mask = subject_mask(image, subject)
        Image.fromarray(np.rint(mask * 255.0).astype(np.uint8)).save(target)
    return target


def load_mask(path: str | Path, size: tuple[int, int]) -> NDArray[np.float64]:
    """Read a subject mask resized to ``size`` ``(width, height)``, as 0 - 1.

    An image with transparency (a cut-out, e.g. from ``penpath cutout``) gives
    its alpha: opaque = subject. Any other image is read as grey: white =
    subject, black = background.

    Raises
    ------
    ValueError
        If ``path`` is ``people`` or ``any`` (only ``penpath convert`` resolves
        those) or the file cannot be read.
    """
    if str(path) in MODELS:
        raise ValueError(
            f"mask={path} is resolved by `penpath convert` (or `penpath.api.convert`); "
            "elsewhere pass a mask file (white = subject)"
        )
    try:
        with Image.open(path) as opened:
            if opened.mode in ("RGBA", "LA", "PA") or "transparency" in opened.info:
                grey = opened.convert("RGBA").getchannel("A")
            else:
                grey = opened.convert("L")
            grey = grey.resize(size, Image.Resampling.BILINEAR)
    except OSError as error:
        raise ValueError(f"cannot read mask {path}: {error}") from error
    return np.asarray(grey, dtype=np.float64) / 255.0


__all__ = [
    "MASK_VERSION",
    "MODELS",
    "SegmentationModel",
    "Subject",
    "apply_mask",
    "auto_mask_path",
    "clean_mask",
    "load_mask",
    "refine_edges",
    "subject_mask",
]
