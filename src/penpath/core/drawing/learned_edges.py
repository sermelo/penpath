"""Learned edge responses for feature lines (optional, ``penpath[ml]``).

Experiment for #244: TEED (248 KB) and DexiNed (134 MB fp32) ONNX models run
on the CPU with onnxruntime. TEED is a hosted community export; DexiNed is a
self-export of the official xavysp weights (``tests/benchmarks/export244_dexined.py``,
torch needed only for that export step), held in the model cache until a
penpath release asset exists. The response (edge probability, 0 - 1) replaces
the XDoG response in :mod:`penpath.core.drawing.feature_lines`; thinning,
tracing and joining downstream are unchanged.

Licences: TEED code and the released BIPED checkpoints are MIT (the BIPED
training dataset itself is CC BY-NC; the checkpoint authors state the MIT
licence covers the checkpoints). DexiNed code and checkpoints are MIT, same
BIPED-training-data caveat. See the #244 comment before shipping either file
from the penpath project itself.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from penpath.core.image.depth_model import (
    ModelError,
    ModelFile,
    cache_dir,
    file_sha256,
    model_path,
    onnx_session,
)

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

DEXINED_SHA256 = "067bdac96877aad691ef53b5ba026fb9a189c38869375e7af622821eb7086247"
"""SHA-256 of the DexiNed fp32 self-export (see ``tests/benchmarks/export244_dexined.py``)."""

EDGE_MODELS: dict[str, ModelFile] = {"teed": TEED_MODEL}
"""Learned edge models usable as ``edge_model`` settings, by name.

DexiNed is absent because its fp32 ONNX is a self-export not yet hosted:
:func:`learned_edge_response` checks the cache for it directly.
"""

_TEED_MEAN = np.array([104.007, 116.669, 122.679], dtype=np.float32)
_DEXINED_MEAN = np.array([103.939, 116.779, 123.68], dtype=np.float32)
_DEXINED_STRIDE = 16
"""DexiNed's side outputs are concatenated, so H and W must be multiples of 16."""
_TEED_FLOOR = 1.0 / (1.0 + float(np.exp(0.25)))
"""TEED's background floor: sigmoid(-0.25); the raw response never goes below it."""


def _dexined_path() -> Path:
    """Cache path of the DexiNed self-export, checked by SHA-256."""
    path = cache_dir() / "models" / "dexined.onnx"
    if not path.exists():
        raise ModelError(
            "dexined.onnx is not in the cache; self-export it once with "
            "tests/benchmarks/export244_dexined.py (needs torch in a scratch "
            "venv) — hosting it as a release asset is the follow-up"
        )
    if file_sha256(path) != DEXINED_SHA256:
        raise ModelError(f"cached dexined.onnx checksum mismatch at {path}")
    return path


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
    """DexiNed fused edge probability at the image's own size.

    The self-export takes BGR float input with the BIPED mean subtracted
    (no /255 scaling) and needs H and W to be multiples of 16, so the photo
    is resized to a multiple of 16 and the response stretched back. Output
    is already sigmoid (0 - 1).
    """
    rgb = image.convert("RGB")
    width, height = rgb.size
    size = (width + -width % 16, height + -height % 16)
    array = np.asarray(rgb.resize(size, Image.Resampling.BILINEAR), dtype=np.float32)[
        :, :, ::-1
    ].copy()
    array -= _DEXINED_MEAN
    batch = np.ascontiguousarray(array.transpose(2, 0, 1)[None])
    name = session.get_inputs()[0].name  # type: ignore[attr-defined]
    output = session.run(None, {name: batch})[0]  # type: ignore[attr-defined]
    response = np.asarray(output, dtype=np.float64)[0, 0]
    restored = Image.fromarray(response.astype(np.float32), mode="F").resize(
        (width, height), Image.Resampling.BICUBIC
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
        ``"teed"`` (default) or ``"dexined"`` (a self-export, see
        :func:`_dexined_path`).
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
    if model not in EDGE_MODELS and model != "dexined":
        choices = ", ".join(sorted([*EDGE_MODELS, "dexined"]))
        raise ValueError(f"unknown edge model {model!r}; expected one of: {choices}")
    if model == "dexined":
        session = onnx_session(_dexined_path(), purpose="finding learned edges")
        return _dexined_response(session, image)
    path = model_path(EDGE_MODELS[model], download=download, progress=progress)
    session = onnx_session(path, purpose="finding learned edges")
    return _teed_response(session, image)


__all__ = [
    "DEXINED_SHA256",
    "EDGE_MODELS",
    "TEED_MODEL",
    "learned_edge_response",
]
