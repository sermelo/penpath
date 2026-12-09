"""Tests for the helpers shared by the drawing algorithms."""

from __future__ import annotations

import math

import numpy as np
import pytest
from PIL import Image

from penpath.core.drawing.common import check_scale, darkness_map


def test_darkness_map_is_one_minus_luminance_for_any_mode() -> None:
    grey = Image.new("L", (2, 1))
    grey.putpixel((0, 0), 0)
    grey.putpixel((1, 0), 255)
    rgb = grey.convert("RGB")
    for image in (grey, rgb):
        darkness = darkness_map(image)
        assert darkness.dtype == np.float64
        assert darkness.shape == (1, 2)
        assert darkness.tolist() == [[1.0, 0.0]]


@pytest.mark.parametrize("bad", [0.0, -1.0, math.nan, math.inf])
def test_check_scale_rejects_a_bad_pixels_per_mm(bad: float) -> None:
    with pytest.raises(ValueError, match="pixels_per_mm must be a positive number"):
        check_scale(bad, 0.3)


@pytest.mark.parametrize("bad", [0.0, -0.3, math.nan, math.inf])
def test_check_scale_rejects_a_bad_pen_width(bad: float) -> None:
    with pytest.raises(ValueError, match="pen_width_mm must be a positive number"):
        check_scale(10.0, bad)


def test_check_scale_accepts_positive_values() -> None:
    check_scale(10.0, 0.3)
