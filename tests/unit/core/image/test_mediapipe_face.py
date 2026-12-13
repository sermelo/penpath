"""Tests for the MediaPipe face experiment (#247) — pure helpers + guards.

The mediapipe-dependent paths need the optional package (not in the
test environment); those branches are covered by the missing-package
error and left to the benchmark script.
"""

from __future__ import annotations

import importlib

import numpy as np
import pytest
from PIL import Image

import penpath.core.image.mediapipe_face as mpface
from penpath.core.image.depth_model import ModelError
from penpath.core.image.mediapipe_face import (
    SELFIE_CATEGORIES,
    face_landmarks,
    feature_contours,
    skin_from_selfie,
)


class TestPureHelpers:
    """Contour extraction and selfie-skin selection need no mediapipe."""

    def test_categories(self) -> None:
        assert SELFIE_CATEGORIES[2] == "body-skin"
        assert SELFIE_CATEGORIES[3] == "face-skin"

    def test_skin_from_selfie(self) -> None:
        labels = np.array([[0, 1, 2], [3, 4, 5]])
        assert skin_from_selfie(labels).tolist() == [[False, False, True], [True, False, False]]

    def test_feature_contours_shapes(self) -> None:
        landmarks = np.arange(478 * 2, dtype=float).reshape(478, 2)
        contours = feature_contours(landmarks)
        assert len(contours) == 5
        # Closed loops (eyes, lips) repeat the first point at the end.
        for loop in contours[:3]:
            assert np.array_equal(loop[0], loop[-1])
        # Brow chains stay open.
        assert not np.array_equal(contours[3][0], contours[3][-1])

    def test_feature_contours_rejects_short_landmarks(self) -> None:
        with pytest.raises(ValueError, match="478"):
            feature_contours(np.zeros((10, 2)))


class TestMissingMediapipe:
    """Without the optional package, calls fail with a clear ModelError."""

    def test_face_landmarks_without_mediapipe(self, monkeypatch: pytest.MonkeyPatch) -> None:
        real_import = importlib.import_module

        def fake_import(name: str, *args: object, **kwargs: object) -> object:
            if name.startswith("mediapipe"):
                raise ImportError("No module named 'mediapipe'")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(mpface.importlib, "import_module", fake_import)
        with pytest.raises(ModelError, match="mediapipe package"):
            face_landmarks(Image.new("RGB", (8, 8)))
