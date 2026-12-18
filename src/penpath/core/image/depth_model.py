"""Depth maps from a photo with a small neural network (optional, ``penpath[ml]``).

The model is Depth Anything V2 Small (Apache-2.0, 24.8 M parameters, ONNX
export by ``onnx-community``), run on the CPU with onnxruntime. It is
downloaded once (99 MB) into the cache, pinned to one revision and checked by
SHA-256. On a 4-core laptop one map takes about 1.2 s and 0.3 GB of memory;
``tiles=True`` adds four overlapping tiles for more detail in small faces
(about 6 s, 0.5 GB).

Everything here is optional: penpath works without onnxruntime, and a depth
map made by any other tool can be used instead (near = white).
"""

from __future__ import annotations

import hashlib
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from penpath.core import paths
from penpath.core.cancel import check_cancelled

if TYPE_CHECKING:
    from collections.abc import Callable


class ModelError(RuntimeError):
    """A local model is unavailable (extra not installed, download failed, bad file)."""


DepthModelError = ModelError
"""Former name of :class:`ModelError`, kept so existing ``except`` clauses still work."""


@dataclass(frozen=True)
class ModelFile:
    """A downloadable model file pinned by revision and checksum."""

    name: str
    url: str
    sha256: str
    size_bytes: int
    licence: str


DEPTH_MODEL = ModelFile(
    name="depth-anything-v2-small.onnx",
    url=(
        "https://huggingface.co/onnx-community/depth-anything-v2-small/resolve/"
        "4472b7362082ad9968fee890ca0f1e5aca36b93d/onnx/model.onnx"
    ),
    sha256="afb6a5c28f3b6bf1618c6e43f02073ef9dfdc70e937502d51603e57b0a1df10c",
    size_bytes=99_060_839,
    licence="Apache-2.0",
)
"""Depth Anything V2 Small, fp32 ONNX. The Base/Large/Giant V2 models are CC-BY-NC-4.0."""

INPUT_LONG_SIDE = 518
"""Model input size on the long side (a multiple of the ViT patch size, 14)."""

_PATCH = 14
_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)
_TILE_GRID = 2
_TILE_OVERLAP = 0.3
_CHUNK = 1 << 20


def cache_dir() -> Path:
    """Directory for downloaded models and generated depth maps.

    ``PENPATH_CACHE_DIR`` if set, else ``$XDG_CACHE_HOME/penpath``, else the
    platform's per-user cache directory (``~/.cache/penpath`` on Linux).
    """
    return paths.cache_dir()


def file_sha256(path: Path) -> str:
    """Return the SHA-256 of a file as hex, read in chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def model_path(
    model: ModelFile = DEPTH_MODEL,
    *,
    download: bool = True,
    progress: Callable[[int, int], None] | None = None,
) -> Path:
    """Path of the model file, downloading and checking it on first use.

    Parameters
    ----------
    model : ModelFile
        Which model (default :data:`DEPTH_MODEL`).
    download : bool
        Download when missing (default). False raises instead.
    progress : Callable[[int, int], None] | None
        Called with ``(bytes_done, bytes_total)`` while downloading.

    Returns
    -------
    pathlib.Path
        Local file whose SHA-256 matches ``model.sha256``.

    Raises
    ------
    ModelError
        If the file is missing and ``download`` is False, the download fails,
        or the checksum does not match (the partial file is deleted).
    """
    target = cache_dir() / "models" / model.name
    if target.exists():
        return target
    if not download:
        raise ModelError(
            f"model {model.name} not downloaded yet ({model.size_bytes / 1e6:.0f} MB); "
            "run without --no-download once"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".part")
    try:
        with urllib.request.urlopen(model.url, timeout=60) as response, partial.open("wb") as out:
            done = 0
            for chunk in iter(lambda: response.read(_CHUNK), b""):
                out.write(chunk)
                done += len(chunk)
                if progress is not None:
                    progress(done, model.size_bytes)
    except OSError as error:
        partial.unlink(missing_ok=True)
        raise ModelError(f"cannot download model {model.name} from {model.url}: {error}") from error
    except BaseException:  # a stop asked by the progress callback (Cancelled), Ctrl-C
        partial.unlink(missing_ok=True)
        raise
    digest = file_sha256(partial)
    if digest != model.sha256:
        partial.unlink(missing_ok=True)
        raise ModelError(
            f"model {model.name} checksum mismatch (got {digest}, expected {model.sha256}); "
            "the download was deleted, try again"
        )
    partial.replace(target)
    return target


def onnx_session(path: Path, purpose: str = "making depth maps") -> Any:
    """CPU onnxruntime session for a model file; ``purpose`` names the feature in the error."""
    try:
        import onnxruntime  # type: ignore[import-untyped,import-not-found,unused-ignore]
    except ImportError as error:
        raise ModelError(
            f"{purpose} needs the optional 'ml' extra: pip install 'penpath[ml]'"
        ) from error
    options = onnxruntime.SessionOptions()
    options.log_severity_level = 3  # errors only: some exports warn about unused initialisers
    return onnxruntime.InferenceSession(
        str(path), sess_options=options, providers=["CPUExecutionProvider"]
    )


_session = onnx_session


def _infer(session: Any, image: Image.Image) -> NDArray[np.float64]:
    """Raw model output (relative inverse depth, larger = nearer) at ``image``'s size."""
    rgb = image.convert("RGB")
    scale = INPUT_LONG_SIDE / max(rgb.size)
    width, height = (max(_PATCH, round(side * scale / _PATCH) * _PATCH) for side in rgb.size)
    pixels = np.asarray(rgb.resize((width, height), Image.Resampling.BICUBIC), dtype=np.float32)
    normalised = (pixels / 255.0 - _MEAN) / _STD
    batch = normalised.transpose(2, 0, 1)[None].astype(np.float32)
    name = session.get_inputs()[0].name
    output = np.asarray(session.run(None, {name: batch})[0], dtype=np.float32).squeeze()
    resized = Image.fromarray(output).resize(rgb.size, Image.Resampling.BICUBIC)
    return np.asarray(resized, dtype=np.float64)


def _tiled(session: Any, image: Image.Image) -> NDArray[np.float64]:
    """Whole-image pass for the shape, overlapping tiles for the detail.

    Each tile is fitted (``a * tile + b``) to the whole-image map where they
    overlap and feather-blended; then the low frequencies come from the
    whole-image pass and only the detail from the tiles, so tiles leave no seams.
    """
    from skimage.filters import gaussian

    whole = _infer(session, image)
    width, height = image.size
    grid = _TILE_GRID
    tile_w = width / (grid - (grid - 1) * _TILE_OVERLAP)
    tile_h = height / (grid - (grid - 1) * _TILE_OVERLAP)
    total = np.zeros((height, width))
    weights = np.zeros((height, width))
    for row in range(grid):
        for col in range(grid):
            check_cancelled()
            x0 = round(col * tile_w * (1 - _TILE_OVERLAP))
            y0 = round(row * tile_h * (1 - _TILE_OVERLAP))
            x1, y1 = min(width, round(x0 + tile_w)), min(height, round(y0 + tile_h))
            tile = _infer(session, image.crop((x0, y0, x1, y1)))
            reference = whole[y0:y1, x0:x1]
            design = np.column_stack((tile.ravel(), np.ones(tile.size)))
            gain, offset = np.linalg.lstsq(design, reference.ravel(), rcond=None)[0]
            ramp_y = np.minimum(np.arange(1, y1 - y0 + 1), np.arange(y1 - y0, 0, -1))[:, None]
            ramp_x = np.minimum(np.arange(1, x1 - x0 + 1), np.arange(x1 - x0, 0, -1))[None, :]
            weight = np.minimum(ramp_y, ramp_x).astype(np.float64) ** 2
            total[y0:y1, x0:x1] += (gain * tile + offset) * weight
            weights[y0:y1, x0:x1] += weight
    fused = total / np.maximum(weights, 1e-12)
    sigma = min(tile_w, tile_h) / 6.0
    low_whole = gaussian(whole, sigma=sigma, preserve_range=True)  # type: ignore[no-untyped-call]
    low_fused = gaussian(fused, sigma=sigma, preserve_range=True)  # type: ignore[no-untyped-call]
    return np.asarray(low_whole + fused - low_fused, dtype=np.float64)


def estimate_depth(
    image: Image.Image,
    *,
    tiles: bool = False,
    download: bool = True,
    progress: Callable[[int, int], None] | None = None,
) -> NDArray[np.float64]:
    """Depth map of a photo, 0 (far) - 1 (near), at the image's size.

    The model's relative depth is stretched between its 1st and 99th
    percentile.

    Parameters
    ----------
    image : PIL.Image.Image
        The photo (any mode).
    tiles : bool
        Add four overlapping tiles for more detail in small subjects
        (about 5x slower). Default False.
    download : bool
        Download the model if it is not cached yet. Default True.
    progress : Callable[[int, int], None] | None
        Download progress callback, see :func:`model_path`.

    Returns
    -------
    numpy.ndarray
        ``(height, width)`` array in ``[0, 1]``.

    Raises
    ------
    ModelError
        If onnxruntime is missing or the model cannot be obtained.
    """
    session = _session(model_path(download=download, progress=progress))
    raw = _tiled(session, image) if tiles else _infer(session, image)
    low, high = np.percentile(raw, [1.0, 99.0])
    if high - low <= 0.0:
        return np.zeros(raw.shape, dtype=np.float64)
    return np.asarray(np.clip((raw - low) / (high - low), 0.0, 1.0), dtype=np.float64)


def save_depth(depth: NDArray[np.float64], path: str | Path) -> Path:
    """Write a depth map as a 16-bit greyscale PNG (near = white)."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    values = np.rint(np.clip(depth, 0.0, 1.0) * 65535.0).astype(np.uint16)
    Image.fromarray(values).save(target)
    return target


def auto_depth_path(image_path: str | Path, image: Image.Image, *, tiles: bool = False) -> Path:
    """Depth map for ``image`` (loaded from ``image_path``), made once and cached.

    The cache key is the file's SHA-256 plus the image size (which reflects
    EXIF orientation) and the tile mode, so a changed photo gets a new map.
    """
    key = hashlib.sha256()
    key.update(file_sha256(Path(image_path)).encode())
    key.update(f"{image.size}:{tiles}:{DEPTH_MODEL.sha256[:12]}".encode())
    target = cache_dir() / "depth" / f"{key.hexdigest()[:32]}.png"
    if not target.exists():
        save_depth(estimate_depth(image, tiles=tiles), target)
    return target


__all__ = [
    "DEPTH_MODEL",
    "INPUT_LONG_SIDE",
    "DepthModelError",
    "ModelError",
    "ModelFile",
    "auto_depth_path",
    "cache_dir",
    "estimate_depth",
    "file_sha256",
    "model_path",
    "onnx_session",
    "save_depth",
]
