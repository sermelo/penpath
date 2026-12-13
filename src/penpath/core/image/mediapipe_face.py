"""Face landmarks and selfie regions with MediaPipe (experiment #247).

Two small Google task models run locally through the MediaPipe Tasks
API: FaceLandmarker (478 landmarks) and the selfie multiclass
segmenter (background, hair, body-skin, face-skin, clothes, others).
Intended uses from the issue: exact eye/lip contours for feature
lines, and a skin mask to replace the colour heuristic in
``penpath.core.image.skin``.

Dependency warning, measured: ``mediapipe`` is **not** in the ``ml``
extra yet, and it is heavy — the wheel plus its opencv/matplotlib
companions install roughly 550 MB next to penpath's current
onnxruntime-only ``ml`` extra (~20 MB). This module lazy-imports it and
raises a `ModelError` saying so; whether that cost is acceptable is the
#247 decision, recorded in the issue comment. The model files
themselves are small (3.8 MB + 16.4 MB), downloaded once and
SHA-256 pinned like the other models. Licences: MediaPipe Apache-2.0;
the task files are Google's official ``mediapipe-models`` artifacts.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from penpath.core.image.depth_model import ModelError, ModelFile, model_path

if TYPE_CHECKING:
    from collections.abc import Callable

FACE_LANDMARKER_MODEL = ModelFile(
    name="face-landmarker.task",
    url=(
        "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
        "face_landmarker/float16/1/face_landmarker.task"
    ),
    sha256="64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff",
    size_bytes=3_758_596,
    licence="Apache-2.0 (MediaPipe)",
)
"""FaceLandmarker task bundle (detector + 478-landmark embedder)."""

SELFIE_MULTICLASS_MODEL = ModelFile(
    name="selfie-multiclass.tflite",
    url=(
        "https://storage.googleapis.com/mediapipe-models/image_segmenter/"
        "selfie_multiclass_256x256/float32/1/selfie_multiclass_256x256.tflite"
    ),
    sha256="c6748b1253a99067ef71f7e26ca71096cd449baefa8f101900ea23016507e0e0",
    size_bytes=16_371_837,
    licence="Apache-2.0 (MediaPipe)",
)
"""Selfie multiclass segmenter (6 categories)."""

SELFIE_CATEGORIES: tuple[str, ...] = (
    "background",
    "hair",
    "body-skin",
    "face-skin",
    "clothes",
    "others",
)
"""Selfie multiclass labels by index."""

_LEFT_EYE = [33, 246, 161, 160, 159, 158, 157, 173, 133, 155, 154, 153, 145, 144, 163, 7]
_RIGHT_EYE = [263, 249, 390, 373, 374, 380, 381, 382, 362, 398, 384, 385, 386, 387, 388, 466]
_LEFT_BROW = [46, 53, 52, 65, 55, 107, 66, 105, 63, 70]
_RIGHT_BROW = [276, 283, 282, 295, 285, 336, 296, 334, 293, 300]
_LIPS = [61, 185, 40, 39, 37, 0, 267, 269, 270, 409, 291, 375, 321, 405, 314, 17, 84, 181, 91, 146]
_CONTOUR_SETS: tuple[tuple[list[int], bool], ...] = (
    (_LEFT_EYE, True),
    (_RIGHT_EYE, True),
    (_LIPS, True),
    (_LEFT_BROW, False),
    (_RIGHT_BROW, False),
)


def _tasks() -> Any:
    """Return the imported ``mediapipe.tasks`` modules, or raise `ModelError`."""
    try:
        mediapipe = importlib.import_module("mediapipe")
        tasks = importlib.import_module("mediapipe.tasks")
        python_tasks = importlib.import_module("mediapipe.tasks.python")
        vision = importlib.import_module("mediapipe.tasks.python.vision")
    except ImportError as error:
        raise ModelError(
            "face landmarks need the mediapipe package, which is not in "
            "penpath's ml extra yet: pip install mediapipe (several "
            "hundred MB with its companions; see the #247 experiment)"
        ) from error
    return mediapipe, tasks, python_tasks, vision


def _mp_image(mediapipe: Any, image: Image.Image) -> Any:
    array = np.asarray(image.convert("RGB"))
    return mediapipe.Image(
        image_format=mediapipe.ImageFormat.SRGB, data=np.ascontiguousarray(array)
    )


def face_landmarks(
    image: Image.Image,
    *,
    download: bool = True,
    progress: Callable[[int, int], None] | None = None,
) -> list[NDArray[np.float64]]:
    """Face landmarks per detected face, in original-image pixels.

    Parameters
    ----------
    image : PIL.Image.Image
        Photo in any mode; converted to RGB.
    download : bool
        Download the task file when missing (default). False raises instead.
    progress : Callable[[int, int], None] | None
        Called with ``(bytes_done, bytes_total)`` while downloading.

    Returns
    -------
    list[numpy.ndarray]
        One ``(478, 2)`` float array of ``(x, y)`` pixel coordinates per
        face (empty when no face is found), sorted as MediaPipe returns
        them (most prominent first).

    Raises
    ------
    ModelError
        If mediapipe is not installed or the task file cannot be obtained.
    """
    mediapipe, _tasks_mod, python_tasks, vision = _tasks()
    path = model_path(FACE_LANDMARKER_MODEL, download=download, progress=progress)
    rgb = image.convert("RGB")
    width, height = rgb.size
    options = vision.FaceLandmarkerOptions(
        base_options=python_tasks.BaseOptions(model_asset_path=str(path)),
        running_mode=vision.RunningMode.IMAGE,
        num_faces=4,
        output_face_blendshapes=False,
        output_facial_transformation_matrixes=False,
    )
    faces: list[NDArray[np.float64]] = []
    with vision.FaceLandmarker.create_from_options(options) as landmarker:
        result = landmarker.detect(_mp_image(mediapipe, rgb))
    for face in result.face_landmarks:
        points = np.asarray(
            [(point.x * width, point.y * height) for point in face], dtype=np.float64
        )
        faces.append(points)
    return faces


def selfie_labels(
    image: Image.Image,
    *,
    download: bool = True,
    progress: Callable[[int, int], None] | None = None,
) -> NDArray[np.int64]:
    """Selfie multiclass label per pixel (see :data:`SELFIE_CATEGORIES`).

    Parameters are as in :func:`face_landmarks`; the label array is at
    the image's own size with values 0-5 indexing
    :data:`SELFIE_CATEGORIES`.
    """
    mediapipe, _tasks_mod, python_tasks, vision = _tasks()
    path = model_path(SELFIE_MULTICLASS_MODEL, download=download, progress=progress)
    rgb = image.convert("RGB")
    options = vision.ImageSegmenterOptions(
        base_options=python_tasks.BaseOptions(model_asset_path=str(path)),
        running_mode=vision.RunningMode.IMAGE,
        output_category_mask=True,
        output_confidence_masks=False,
    )
    with vision.ImageSegmenter.create_from_options(options) as segmenter:
        result = segmenter.segment(_mp_image(mediapipe, rgb))
    mask = result.category_mask
    array = np.asarray(mask.numpy_view()) if hasattr(mask, "numpy_view") else np.asarray(mask)
    return np.asarray(array, dtype=np.int64).reshape(rgb.size[1], rgb.size[0])


def skin_from_selfie(labels: NDArray[Any]) -> NDArray[np.bool_]:
    """Boolean skin mask (body-skin + face-skin) from selfie labels."""
    values = np.asarray(labels)
    return np.asarray(np.isin(values, [2, 3]), dtype=bool)


def feature_contours(landmarks: NDArray[Any]) -> list[NDArray[np.float64]]:
    """Eye, lip and brow contour polylines from 478 FaceMesh landmarks.

    Parameters
    ----------
    landmarks : numpy.ndarray
        ``(478, 2)`` ``(x, y)`` pixel landmarks as returned by
        :func:`face_landmarks`.

    Returns
    -------
    list[numpy.ndarray]
        Five polylines (left eye, right eye, lips, left brow, right
        brow). Closed loops repeat their first point at the end.
    """
    points = np.asarray(landmarks, dtype=np.float64)
    if points.ndim != 2 or points.shape[0] < 478 or points.shape[1] < 2:
        raise ValueError(f"expected at least 478 (x, y) landmarks, got shape {points.shape}")
    contours: list[NDArray[np.float64]] = []
    for indices, closed in _CONTOUR_SETS:
        loop = points[indices, :2]
        if closed:
            loop = np.vstack([loop, loop[:1]])
        contours.append(loop)
    return contours


__all__ = [
    "FACE_LANDMARKER_MODEL",
    "SELFIE_CATEGORIES",
    "SELFIE_MULTICLASS_MODEL",
    "face_landmarks",
    "feature_contours",
    "selfie_labels",
    "skin_from_selfie",
]
