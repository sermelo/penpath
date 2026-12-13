"""Tests for the semantic-segmentation experiment (#248)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

import penpath.core.image.semantic_segment as seg
from penpath.core.image.depth_model import ModelError
from penpath.core.image.semantic_segment import VOC_CLASSES, semantic_labels


class _FakeInput:
    name = "input"


class _FakeSession:
    """Returns logits favouring class 8 (cat) on the left half, 0 elsewhere."""

    def get_inputs(self) -> list[_FakeInput]:
        return [_FakeInput()]

    def run(self, _names: Any, feeds: dict[str, Any]) -> list[np.ndarray]:
        batch = np.asarray(feeds["input"])
        _batch, _channels, height, width = batch.shape
        logits = np.zeros((1, 21, height, width), dtype=np.float32)
        logits[0, 8, :, : width // 2] = 5.0
        return [logits]


class TestSemanticLabels:
    """Labels come back at photo size with the right classes."""

    def test_voc_classes_shape(self) -> None:
        assert len(VOC_CLASSES) == 21
        assert VOC_CLASSES[0] == "__background__"
        assert VOC_CLASSES[15] == "person"

    def test_unknown_model_rejected(self) -> None:
        with pytest.raises(ValueError, match="unknown semantic model"):
            semantic_labels(Image.new("RGB", (8, 8)), "fcn")

    def test_missing_cache_file_is_model_error(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(seg, "cache_dir", lambda: tmp_path)
        with pytest.raises(ModelError, match="not in the cache"):
            semantic_labels(Image.new("RGB", (8, 8)))

    def test_labels_at_photo_size(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        models = tmp_path / "models"
        models.mkdir()
        (models / "lraspp.onnx").write_bytes(b"fake")
        monkeypatch.setattr(seg, "cache_dir", lambda: tmp_path)
        monkeypatch.setattr(seg, "file_sha256", lambda _p: seg.SEMANTIC_MODELS["lraspp"])
        monkeypatch.setattr(seg, "onnx_session", lambda path, purpose="": _FakeSession())
        labels = semantic_labels(Image.new("RGB", (40, 20)))
        assert labels.shape == (20, 40)
        assert int(labels.max()) == 8
        assert labels[0, 0] == 8
        assert labels[0, -1] == 0
