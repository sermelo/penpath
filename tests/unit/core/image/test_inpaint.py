"""Tests for the LaMa erase experiment (#250)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

import penpath.core.image.inpaint as inpaint
from penpath.core.image.inpaint import erase_objects


class _FakeSession:
    """Returns a constant mid-grey fill at the fixed 512x512 size."""

    def run(self, _names: Any, feeds: dict[str, Any]) -> list[np.ndarray]:
        assert np.asarray(feeds["image"]).shape == (1, 3, 512, 512)
        assert np.asarray(feeds["mask"]).shape == (1, 1, 512, 512)
        return [np.full((1, 3, 512, 512), 128.0, dtype=np.float32)]


class TestEraseObjects:
    """Mask handling and compositing, without the real model."""

    def test_empty_mask_returns_copy_without_model(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def explode(*_args: Any, **_kwargs: Any) -> Any:
            raise AssertionError("session must not be created for an empty mask")

        monkeypatch.setattr(inpaint, "onnx_session", explode)
        image = Image.new("RGB", (8, 8), (10, 20, 30))
        result = erase_objects(image, np.zeros((8, 8), dtype=bool))
        assert result.size == (8, 8)
        assert np.asarray(result)[0, 0].tolist() == [10, 20, 30]

    def test_shape_mismatch_rejected(self) -> None:
        with pytest.raises(ValueError, match="does not match"):
            erase_objects(Image.new("RGB", (8, 8)), np.zeros((4, 4), dtype=bool))

    def test_only_masked_pixels_change(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        cached = tmp_path / "lama.onnx"
        cached.write_bytes(b"fake")
        monkeypatch.setattr(inpaint, "model_path", lambda *_a, **_k: cached)
        monkeypatch.setattr(inpaint, "onnx_session", lambda *_a, **_k: _FakeSession())
        image = Image.new("RGB", (16, 16), (10, 20, 30))
        mask = np.zeros((16, 16), dtype=bool)
        mask[4:8, 4:8] = True
        result = np.asarray(erase_objects(image, mask))
        assert result[6, 6].tolist() == [128, 128, 128]
        assert result[0, 0].tolist() == [10, 20, 30]
        assert result[15, 15].tolist() == [10, 20, 30]
