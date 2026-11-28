"""Tests for the bilateral and tone_range filters."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from penpath.core.image.filters import bilateral, tone_range
from penpath.core.image.pipeline import get_filter


def _noisy_step(mode: str = "L") -> Image.Image:
    rng = np.random.default_rng(0)
    values = np.where(np.arange(64)[None, :] < 32, 60.0, 190.0) + rng.normal(0, 12, (64, 64))
    image = Image.fromarray(np.clip(values, 0, 255).astype(np.uint8))
    return image.convert(mode) if mode != "L" else image


def test_bilateral_smooths_flat_areas_and_keeps_the_edge() -> None:
    before = np.asarray(_noisy_step(), dtype=float)
    after = np.asarray(bilateral(_noisy_step(), sigma_color=0.15, sigma_space=2.0), dtype=float)
    assert after[:, 4:28].std() < 0.6 * before[:, 4:28].std()
    # The step between the halves keeps most of its height.
    edge_before = before[:, 36:40].mean() - before[:, 24:28].mean()
    edge_after = after[:, 36:40].mean() - after[:, 24:28].mean()
    assert edge_after > 0.9 * edge_before


def test_bilateral_keeps_mode_and_alpha() -> None:
    result = bilateral(_noisy_step("RGBA"))
    assert result.mode == "RGBA"
    assert result.getchannel("A").getextrema() == (255, 255)


@pytest.mark.parametrize(("colour", "space"), [(0.0, 2.0), (1.5, 2.0), (0.1, 0.0), (0.1, 25.0)])
def test_bilateral_rejects_bad_settings(colour: float, space: float) -> None:
    with pytest.raises(ValueError):
        bilateral(_noisy_step(), sigma_color=colour, sigma_space=space)


def test_tone_range_defaults_change_nothing() -> None:
    ramp = Image.fromarray(np.tile(np.arange(256, dtype=np.uint8), (4, 1)))
    assert np.array_equal(np.asarray(tone_range(ramp)), np.asarray(ramp))


def test_tone_range_cuts_whites_and_lifts_blacks() -> None:
    ramp = Image.fromarray(np.tile(np.arange(256, dtype=np.uint8), (4, 1)))
    out = np.asarray(tone_range(ramp, white_cut=0.2, black_lift=0.25), dtype=float)[0]
    darkness = 1.0 - out / 255.0
    source = 1.0 - np.arange(256) / 255.0
    assert np.all(darkness[source <= 0.2] == 0.0)  # near-whites become paper
    assert darkness.max() == pytest.approx(0.75, abs=0.005)  # black lifted
    assert np.all(np.diff(darkness[::-1]) >= 0)  # still monotonic


@pytest.mark.parametrize(("cut", "lift"), [(-0.1, 0.0), (0.6, 0.0), (0.0, 0.7)])
def test_tone_range_rejects_bad_settings(cut: float, lift: float) -> None:
    with pytest.raises(ValueError):
        tone_range(_noisy_step(), white_cut=cut, black_lift=lift)


def test_filters_registered() -> None:
    assert get_filter("bilateral") is bilateral
    assert get_filter("tone_range") is tone_range
