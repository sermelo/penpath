"""Tests for the AnimeGANv2 simplify experiment (#251)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

import penpath.core.image.stylize as stylize_mod
from penpath.core.image.stylize import _rounded_size, stylize


class _FakeSession:
    """Echoes the input back (NHWC in [-1, 1])."""

    def get_inputs(self) -> list[Any]:
        class _Input:
            name = "generator_input"

        return [_Input()]

    def run(self, _names: Any, feeds: dict[str, Any]) -> list[np.ndarray]:
        array = np.asarray(feeds["generator_input"])
        assert array.ndim == 4 and array.shape[-1] == 3
        assert array.shape[1] % 32 == 0 and array.shape[2] % 32 == 0
        return [array]


class TestRoundedSize:
    """Generator sides round to multiples of 32."""

    def test_rounds_each_side(self) -> None:
        assert _rounded_size((100, 50)) == (96, 64)

    def test_tiny_images_stay_valid(self) -> None:
        assert _rounded_size((10, 10)) == (32, 32)


class TestStylize:
    """Unknown models fail early; the fake session round-trips."""

    def test_unknown_model_rejected(self) -> None:
        with pytest.raises(ValueError, match="unknown style model"):
            stylize(Image.new("RGB", (8, 8)), "hayao")

    def test_roundtrip_with_fake_session(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(stylize_mod, "onnx_session", lambda *_a, **_k: _FakeSession())
        monkeypatch.setattr(stylize_mod, "model_path", lambda *_a, **_k: Path("x.onnx"))
        out = stylize(Image.new("RGB", (100, 50), (255, 0, 0)), "shinkai")
        assert out.size == (100, 50)
        assert out.mode == "RGB"
        assert np.asarray(out)[25, 50].tolist()[0] > 200
