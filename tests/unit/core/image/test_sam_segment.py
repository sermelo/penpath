"""Tests for the MobileSAM prompt experiment (#246): geometry and prompts."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

import penpath.core.image.sam_segment as sam
from penpath.core.image.sam_segment import PromptSegmenter, _canvas_geometry, _prompt_tensors


class TestCanvasGeometry:
    """Letterboxing into the export's fixed 1024x684 canvas."""

    def test_landscape_fills_width(self) -> None:
        scale, content = _canvas_geometry((2000, 1000))
        assert scale == pytest.approx(1024 / 2000)
        assert content == (1024, 512)

    def test_portrait_fits_height(self) -> None:
        scale, content = _canvas_geometry((1000, 2000))
        assert scale == pytest.approx(684 / 2000)
        assert content == (342, 684)


class TestPromptTensors:
    """Canvas-space prompt coordinates with the padding point appended."""

    def test_padding_point_appended(self) -> None:
        coords, labels = _prompt_tensors([(100.0, 50.0)], None, None, (200, 100), 0.5)
        assert coords.shape == (1, 2, 2)
        assert labels.tolist() == [[1.0, -1.0]]
        assert coords[0, 1].tolist() == [0.0, 0.0]

    def test_box_becomes_labels_2_3(self) -> None:
        _coords, labels = _prompt_tensors([], None, (0.0, 0.0, 10.0, 10.0), (200, 100), 1.0)
        assert labels.tolist() == [[2.0, 3.0, -1.0]]

    def test_out_of_bounds_point_rejected(self) -> None:
        with pytest.raises(ValueError, match="outside"):
            _prompt_tensors([(300.0, 0.0)], None, None, (200, 100), 1.0)

    def test_label_count_mismatch_rejected(self) -> None:
        with pytest.raises(ValueError, match="same length"):
            _prompt_tensors([(1.0, 1.0)], [1, 0], None, (200, 100), 1.0)

    def test_no_prompt_rejected(self) -> None:
        with pytest.raises(ValueError, match="at least one"):
            _prompt_tensors([], None, None, (200, 100), 1.0)


class _FakeInput:
    name = "input_image"


class _FakeEncoder:
    def get_inputs(self) -> list[_FakeInput]:
        return [_FakeInput()]

    def run(self, _names: Any, feeds: dict[str, Any]) -> list[np.ndarray]:
        array = np.asarray(feeds["input_image"])
        assert array.shape == (684, 1024, 3)
        return [np.zeros((1, 256, 64, 64), dtype=np.float32)]


class _FakeDecoder:
    def run(self, _names: Any, feeds: dict[str, Any]) -> list[np.ndarray]:
        assert np.asarray(feeds["orig_im_size"]).tolist() == [684.0, 1024.0]
        masks = np.full((1, 1, 684, 1024), -5.0, dtype=np.float32)
        masks[0, 0, :512, :] = 5.0
        return [masks, np.array([[0.9]], dtype=np.float32), np.zeros((1, 1, 256, 256))]


class TestPromptSegmenterWithFakes:
    """Encode-once flow against stub sessions (no model download)."""

    def test_mask_restores_to_photo_size(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sam, "_sam_paths", lambda **_kw: (Path("enc.onnx"), Path("dec.onnx")))

        def fake_session(path: Path, purpose: str = "") -> Any:
            return _FakeEncoder() if "enc" in str(path) else _FakeDecoder()

        monkeypatch.setattr(sam, "onnx_session", fake_session)
        segmenter = PromptSegmenter()
        segmenter.encode(Image.new("RGB", (100, 50)))
        mask = segmenter.mask([(50.0, 25.0)])
        assert mask.shape == (50, 100)
        assert mask.all()

    def test_masks_before_encode_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sam, "_sam_paths", lambda **_kw: (Path("enc.onnx"), Path("dec.onnx")))
        monkeypatch.setattr(sam, "onnx_session", lambda path, purpose="": _FakeEncoder())
        segmenter = PromptSegmenter()
        with pytest.raises(ValueError, match="encode"):
            segmenter.masks([(1.0, 1.0)])
