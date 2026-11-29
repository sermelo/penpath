"""Tests for the anisotropic Kuwahara filter."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageFilter

from penpath.core.image.filters import kuwahara
from penpath.core.image.pipeline import get_filter


def _noisy_step(mode: str = "L") -> Image.Image:
    rng = np.random.default_rng(0)
    values = np.where(np.arange(64)[None, :] < 32, 60.0, 190.0) + rng.normal(0, 12, (64, 64))
    image = Image.fromarray(np.clip(values, 0, 255).astype(np.uint8))
    return image.convert(mode) if mode != "L" else image


def test_kuwahara_flattens_noise_and_keeps_the_edge_sharp() -> None:
    before = np.asarray(_noisy_step(), dtype=float)
    after = np.asarray(kuwahara(_noisy_step()), dtype=float)
    assert after[:, 4:26].std() < 0.5 * before[:, 4:26].std()
    # A blur of similar strength smears the edge over several pixels; Kuwahara
    # keeps it within two.
    blurred = np.asarray(_noisy_step().filter(ImageFilter.GaussianBlur(3)), dtype=float)
    step_after = after[:, 33].mean() - after[:, 30].mean()
    step_blur = blurred[:, 33].mean() - blurred[:, 30].mean()
    assert step_after > 0.9 * 130
    assert step_after > step_blur + 20


def test_kuwahara_keeps_stripes_along_their_direction() -> None:
    # Diagonal stripes 6 px apart: an isotropic smoother would wash them out.
    rows, cols = np.mgrid[0:64, 0:64]
    stripes = np.where(((rows + cols) // 3) % 2 == 0, 70.0, 180.0)
    image = Image.fromarray(stripes.astype(np.uint8))
    after = np.asarray(kuwahara(image, radius=3.0), dtype=float)
    assert after[8:56, 8:56].std() > 0.7 * stripes[8:56, 8:56].std()


def test_kuwahara_leaves_a_flat_image_flat() -> None:
    image = Image.new("L", (32, 32), 120)
    assert np.array_equal(np.asarray(kuwahara(image)), np.asarray(image))


def test_kuwahara_keeps_mode_and_alpha() -> None:
    result = kuwahara(_noisy_step("RGBA"))
    assert result.mode == "RGBA"
    assert result.getchannel("A").getextrema() == (255, 255)


@pytest.mark.parametrize(
    ("radius", "sharpness"), [(0.5, 8.0), (13.0, 8.0), (4.0, 0.5), (4.0, 21.0)]
)
def test_kuwahara_rejects_bad_settings(radius: float, sharpness: float) -> None:
    with pytest.raises(ValueError):
        kuwahara(_noisy_step(), radius=radius, sharpness=sharpness)


def test_kuwahara_is_registered() -> None:
    assert get_filter("kuwahara") is kuwahara
