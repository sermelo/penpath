"""Learned line art traced to pen strokes (experiment for #245, part of #239).

A small image-to-image model redraws the photo as a line drawing; the
result is thresholded and traced with the same skeleton/join machinery as
the feature lines, so the output is ordinary pen strokes. This module is
deliberately **not registered** as a PFM: #245 asks whether it should
become one (or a ``lines=`` option elsewhere), and the benchmark script
``tests/benchmarks/exp245_line_art.py`` holds the evidence.

Models run on the CPU with onnxruntime (optional ``ml`` extra), downloaded
once and SHA-256 pinned like the depth/cut-out models. All four exports
take square inputs: Informative Drawings at 768x768 (the photo is
edge-padded to a square, never squashed), Anime2Sketch and U2Net-portrait
at 512x512 (squashed, then stretched back — positions map back, shapes do
not exactly).

Licence caveats are recorded on each model file below; in short: the
Informative Drawings export is MIT, Anime2Sketch's is an unofficial export
of the MIT repo's Google-Drive weights, and U2Net-portrait's weights are
distributed as Apache-2.0 but were trained on the APDrawingDB drawings
whose terms the #239 licence check already flagged — treat that one as
blocked for shipping until the maintainer clears it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from pydantic import BaseModel, Field, model_validator
from shapely import LineString

from penpath.core.drawing.common import check_scale
from penpath.core.drawing.feature_lines import join_lines, path_length, skeleton_paths, smooth_path
from penpath.core.image.depth_model import ModelFile, model_path, onnx_session

if TYPE_CHECKING:
    from collections.abc import Callable

INFORMATIVE_CONTOUR_MODEL = ModelFile(
    name="informative-contour-768.onnx",
    url=(
        "https://huggingface.co/x-Liola-x/informative-drawings-onnx/resolve/"
        "f6030b3ad1e84c5ebcf1e508a67b8d4ae697ccda/informative-drawings_contour_768x768.onnx"
    ),
    sha256="d33368228ab747b4661eab7a2dbcbf274265237d349cdab2d864af2256ae57b1",
    size_bytes=17_217_788,
    licence="MIT",
)
"""Informative Drawings, contour style, 768x768 ONNX export."""

INFORMATIVE_ANIME_MODEL = ModelFile(
    name="informative-anime-768.onnx",
    url=(
        "https://huggingface.co/x-Liola-x/informative-drawings-onnx/resolve/"
        "f6030b3ad1e84c5ebcf1e508a67b8d4ae697ccda/informative-drawings_anime_768x768.onnx"
    ),
    sha256="35c25b092ea9835311c22d566ba535cb6776f54a2ced683602bfd84a34224c25",
    size_bytes=17_217_788,
    licence="MIT",
)
"""Informative Drawings, anime style, 768x768 ONNX export."""

ANIME2SKETCH_MODEL = ModelFile(
    name="anime2sketch.onnx",
    url=(
        "https://huggingface.co/analoguelab/plotter-studio-models/resolve/"
        "5cec4dcdf171c43c04918d72a91f207f07aa7471/anime2sketch.onnx"
    ),
    sha256="5eb969874c347f705da21f6f60b4d0fadd32d4ff105ac3fafb5a2ac0071d9188",
    size_bytes=217_690_468,
    licence="MIT code; weights are the upstream Google-Drive release (terms unstated)",
)
"""Anime2Sketch generator, unofficial ONNX export verified against PyTorch."""

U2NET_PORTRAIT_MODEL = ModelFile(
    name="u2net-portrait.onnx",
    url=(
        "https://huggingface.co/mlboydaisuke/U2Net-Portrait-Sketch-OpenVINO/resolve/"
        "7ce77a23cec25d110578610dcfa69f1a11fac3e1/portrait.onnx"
    ),
    sha256="21583a62c262134c1e975b79f2d13eaa24f7e81b945847feb59cd2fc0d678057",
    size_bytes=176_264_390,
    licence="Apache-2.0 as distributed; trained on APDrawingDB (see module docstring)",
)
"""U2Net portrait (photo to pencil portrait) ONNX export."""

LINE_ART_MODELS: dict[str, ModelFile] = {
    "informative-contour": INFORMATIVE_CONTOUR_MODEL,
    "informative-anime": INFORMATIVE_ANIME_MODEL,
    "anime2sketch": ANIME2SKETCH_MODEL,
    "u2net-portrait": U2NET_PORTRAIT_MODEL,
}
"""Line-art models by setting name."""

_INFORMATIVE_SIZE = 768
_SQUARE_SIZE = 512
_IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


class LineArtSettings(BaseModel):
    """Settings for tracing a learned line drawing into pen strokes (#245).

    Parameters
    ----------
    model : str
        Which line-art model: ``informative-contour``, ``informative-anime``,
        ``anime2sketch`` or ``u2net-portrait``. Default
        ``informative-contour``.
    threshold : float
        Darkness (0 - 1) a pixel of the model's drawing needs to become ink.
        Default 0.5.
    min_length : float
        Shortest traced stroke kept, in millimetres (>= 0). Default 2.
    join : float
        Join stroke ends closer than this, in millimetres (>= 0, 0 = off),
        when they point at each other. Default 1.
    simplify : float
        Ramer-Douglas-Peucker tolerance for traced strokes, in millimetres
        (>= 0). Default 0.2.
    """

    model: str = "informative-contour"
    threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    min_length: float = Field(default=2.0, ge=0.0)
    join: float = Field(default=1.0, ge=0.0)
    simplify: float = Field(default=0.2, ge=0.0)

    @model_validator(mode="after")
    def _check_model(self) -> LineArtSettings:
        if self.model not in LINE_ART_MODELS:
            choices = ", ".join(sorted(LINE_ART_MODELS))
            raise ValueError(f"model must be one of: {choices}")
        return self


def _run(session: object, batch: NDArray[np.float32]) -> NDArray[np.float64]:
    name = session.get_inputs()[0].name  # type: ignore[attr-defined]
    output = session.run(None, {name: batch})[0]  # type: ignore[attr-defined]
    array = cast(NDArray[np.float64], np.asarray(output, dtype=np.float64))
    return np.asarray(array[0, 0], dtype=np.float64)


def _restore(darkness: NDArray[np.float64], size: tuple[int, int]) -> NDArray[np.float64]:
    """Resize a float darkness map back to ``size`` (width, height)."""
    image = Image.fromarray(darkness.astype(np.float32), mode="F")
    return np.asarray(image.resize(size, Image.Resampling.BICUBIC), dtype=np.float64)


def _informative_darkness(session: object, image: Image.Image) -> NDArray[np.float64]:
    rgb = image.convert("RGB")
    width, height = rgb.size
    scale = _INFORMATIVE_SIZE / max(width, height)
    nw, nh = max(1, round(width * scale)), max(1, round(height * scale))
    small = np.asarray(rgb.resize((nw, nh), Image.Resampling.BICUBIC), dtype=np.float32)
    top, left = (_INFORMATIVE_SIZE - nh) // 2, (_INFORMATIVE_SIZE - nw) // 2
    padded = np.pad(
        small,
        ((top, _INFORMATIVE_SIZE - nh - top), (left, _INFORMATIVE_SIZE - nw - left), (0, 0)),
        mode="edge",
    )
    batch = np.ascontiguousarray((padded / 255.0).transpose(2, 0, 1)[None])
    output = _run(session, batch)
    cropped = output[top : top + nh, left : left + nw]
    return _restore(np.clip(1.0 - cropped, 0.0, 1.0), (width, height))


def _anime2sketch_darkness(session: object, image: Image.Image) -> NDArray[np.float64]:
    rgb = image.convert("RGB")
    small = rgb.resize((_SQUARE_SIZE, _SQUARE_SIZE), Image.Resampling.BICUBIC)
    array = np.asarray(small, dtype=np.float32) / 127.5 - 1.0
    batch = np.ascontiguousarray(array.transpose(2, 0, 1)[None])
    output = _run(session, batch)  # sketch lightness in [-1, 1]
    darkness = np.clip(1.0 - (output + 1.0) / 2.0, 0.0, 1.0)
    return _restore(darkness, image.size)


def _u2net_darkness(session: object, image: Image.Image) -> NDArray[np.float64]:
    rgb = image.convert("RGB")
    small = rgb.resize((_SQUARE_SIZE, _SQUARE_SIZE), Image.Resampling.BICUBIC)
    array = np.asarray(small, dtype=np.float32) / 255.0
    array = (array - _IMAGENET_MEAN) / _IMAGENET_STD
    batch = np.ascontiguousarray(array.transpose(2, 0, 1)[None])
    output = _run(session, batch)
    low, high = np.percentile(output, [0.5, 99.5])
    normalised = np.clip((output - low) / max(high - low, 1e-6), 0.0, 1.0)
    return _restore(1.0 - normalised, image.size)


def line_art_darkness(
    image: Image.Image,
    model: str = "informative-contour",
    *,
    download: bool = True,
    progress: Callable[[int, int], None] | None = None,
) -> NDArray[np.float64]:
    """Darkness map (0 - 1, 1 = ink) of a model's line drawing of ``image``.

    Parameters
    ----------
    image : PIL.Image.Image
        Photo in any mode; converted to RGB.
    model : str
        One of :data:`LINE_ART_MODELS`.
    download : bool
        Download when missing (default). False raises instead.
    progress : Callable[[int, int], None] | None
        Called with ``(bytes_done, bytes_total)`` while downloading.

    Returns
    -------
    numpy.ndarray
        Darkness with shape ``(height, width)`` of the input image.

    Raises
    ------
    ModelError
        If ``model`` is unknown, the ``ml`` extra is missing, or the model
        cannot be obtained.
    """
    if model not in LINE_ART_MODELS:
        choices = ", ".join(sorted(LINE_ART_MODELS))
        raise ValueError(f"unknown line-art model {model!r}; expected one of: {choices}")
    path = model_path(LINE_ART_MODELS[model], download=download, progress=progress)
    session = onnx_session(path, purpose="drawing learned line art")
    if model.startswith("informative"):
        return _informative_darkness(session, image)
    if model == "anime2sketch":
        return _anime2sketch_darkness(session, image)
    return _u2net_darkness(session, image)


def trace_darkness(
    darkness: NDArray[np.float64],
    threshold: float,
    min_length_px: float,
    join_px: float,
    simplify_px: float,
) -> list[LineString]:
    """Trace the ink of a darkness map into pen strokes in image pixels.

    Thresholds, thins to one-pixel skeletons, traces, joins near-meeting
    ends, simplifies and drops strokes shorter than ``min_length_px``.
    """
    ink = darkness > threshold
    if not ink.any():
        return []
    paths = skeleton_paths(ink)
    if join_px > 0.0:
        paths = join_lines(paths, join_px)
    strokes: list[LineString] = []
    for path in paths:
        if path_length(path) < min_length_px:
            continue
        smoothed = smooth_path(path)
        traced = LineString(smoothed[:, ::-1])
        candidate = traced.simplify(simplify_px) if simplify_px > 0.0 else traced
        if isinstance(candidate, LineString) and not candidate.is_empty and candidate.length > 0.0:
            strokes.append(candidate)
    return strokes


def line_art_strokes(
    image: Image.Image,
    settings: LineArtSettings,
    pixels_per_mm: float,
    pen_width_mm: float,
) -> list[LineString]:
    """Draw a photo as traced learned line art.

    Parameters
    ----------
    image : PIL.Image.Image
        Input photo (any mode).
    settings : LineArtSettings
        Model and tracing settings; lengths in millimetres.
    pixels_per_mm : float
        Working-image pixels per paper millimetre. Must be positive.
    pen_width_mm : float
        Pen tip width in millimetres. Must be positive.

    Returns
    -------
    list[LineString]
        Strokes in working-image pixel coordinates (origin top-left).
    """
    check_scale(pixels_per_mm, pen_width_mm)
    darkness = line_art_darkness(image.convert("RGB"), settings.model)
    return trace_darkness(
        darkness,
        settings.threshold,
        settings.min_length * pixels_per_mm,
        settings.join * pixels_per_mm,
        settings.simplify * pixels_per_mm,
    )


__all__ = [
    "ANIME2SKETCH_MODEL",
    "INFORMATIVE_ANIME_MODEL",
    "INFORMATIVE_CONTOUR_MODEL",
    "LINE_ART_MODELS",
    "U2NET_PORTRAIT_MODEL",
    "LineArtSettings",
    "line_art_darkness",
    "line_art_strokes",
    "trace_darkness",
]
