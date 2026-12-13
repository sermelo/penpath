"""Tests for the line-art experiment (#245): settings and darkness tracing."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from penpath.core.drawing.pfm_line_art import (
    LineArtSettings,
    line_art_darkness,
    trace_darkness,
)


class TestLineArtSettings:
    """Only the four experiment models are accepted."""

    def test_defaults_to_informative_contour(self) -> None:
        assert LineArtSettings().model == "informative-contour"

    def test_rejects_unknown_model(self) -> None:
        with pytest.raises(ValueError, match="model must be one of"):
            LineArtSettings(model="hed")

    def test_unknown_model_name_raises_before_downloading(self) -> None:
        with pytest.raises(ValueError, match="unknown line-art model"):
            line_art_darkness(Image.new("RGB", (8, 8)), "hed")


class TestTraceDarkness:
    """Thresholded darkness traces to strokes in image coordinates."""

    def test_cross_becomes_strokes(self) -> None:
        darkness = np.zeros((40, 40))
        darkness[20, 4:36] = 0.9
        darkness[4:36, 20] = 0.9
        strokes = trace_darkness(darkness, 0.5, min_length_px=5.0, join_px=2.0, simplify_px=0.5)
        assert strokes
        assert all((0.0 <= s.bounds[0] <= 39.0) for s in strokes)

    def test_blank_darkness_gives_no_strokes(self) -> None:
        strokes = trace_darkness(
            np.zeros((10, 10)), 0.5, min_length_px=1.0, join_px=0.0, simplify_px=0.5
        )
        assert strokes == []

    def test_short_marks_are_dropped(self) -> None:
        darkness = np.zeros((20, 20))
        darkness[10, 10] = 1.0
        strokes = trace_darkness(darkness, 0.5, min_length_px=5.0, join_px=0.0, simplify_px=0.5)
        assert strokes == []
