"""Tests for the Pillow-version-proof pixel helper and the deprecation guard (#392)."""

from __future__ import annotations

import warnings

import pytest
from PIL import Image

from pil_pixels import pixel_values


def test_pixel_values_one_band_gives_ints_row_by_row() -> None:
    image = Image.new("L", (2, 2))
    image.putpixel((1, 0), 7)
    image.putpixel((0, 1), 9)
    assert pixel_values(image) == [0, 7, 9, 0]


def test_pixel_values_several_bands_give_tuples() -> None:
    image = Image.new("RGBA", (2, 1), (1, 2, 3, 4))
    image.putpixel((1, 0), (5, 6, 7, 8))
    assert pixel_values(image) == [(1, 2, 3, 4), (5, 6, 7, 8)]


def test_pixel_values_emits_no_deprecation_warning() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        pixel_values(Image.new("RGB", (3, 3)))


@pytest.mark.skipif(
    not hasattr(Image.Image, "get_flattened_data"),
    reason="Image.getdata is only deprecated from Pillow 12.1",
)
def test_pillow_deprecations_fail_the_tests() -> None:
    """The filterwarnings entry in pyproject.toml turns a Pillow deprecation into an error."""
    with pytest.raises(DeprecationWarning, match="will be removed in Pillow"):
        Image.new("L", (1, 1)).getdata()
