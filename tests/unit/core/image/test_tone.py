"""Tests for the tone filters: levels, curve, channel_mix, shadows_highlights (#238)."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from penpath.core.image import channel_mix, curve, get_filter, levels, shadows_highlights
from penpath.core.resolve import build_filter_pipeline


def _ramp() -> Image.Image:
    """A horizontal 0-255 ramp, 256 x 8."""
    return Image.fromarray(np.tile(np.arange(256, dtype=np.uint8), (8, 1)))


def _row(image: Image.Image) -> np.ndarray:
    return np.asarray(image, dtype=np.int16)[0]


def test_levels_maps_black_and_white_points_and_clips() -> None:
    row = _row(levels(_ramp(), black=50, white=200))
    assert row[:51].max() == 0
    assert row[200:].min() == 255
    assert row[125] == pytest.approx(128, abs=2)
    assert np.all(np.diff(row) >= 0)


def test_levels_gamma_above_one_lightens_mid_tones() -> None:
    assert _row(levels(_ramp(), gamma=2.0))[128] > 170
    assert _row(levels(_ramp(), gamma=0.5))[128] < 80


def test_levels_defaults_are_identity() -> None:
    assert np.array_equal(_row(levels(_ramp())), np.arange(256))


@pytest.mark.parametrize("strength", [-0.8, -0.3, 0.3, 0.8])
def test_curve_keeps_the_ends_and_the_midpoint(strength: float) -> None:
    row = _row(curve(_ramp(), strength=strength, midpoint=0.5))
    assert row[0] == 0
    assert row[255] == 255
    assert row[128] == pytest.approx(128, abs=2)
    assert np.all(np.diff(row) >= 0)


def test_positive_curve_adds_mid_tone_contrast_negative_removes_it() -> None:
    s_curve = _row(curve(_ramp(), strength=0.6))
    flat = _row(curve(_ramp(), strength=-0.6))
    assert s_curve[100] < 100 and s_curve[156] > 156
    assert flat[100] > 100 and flat[156] < 156


def test_curve_zero_is_identity() -> None:
    assert np.array_equal(_row(curve(_ramp(), strength=0.0)), np.arange(256))


def test_channel_mix_red_filter_darkens_blue_and_lightens_red() -> None:
    swatches = Image.new("RGB", (2, 1))
    swatches.putpixel((0, 0), (40, 80, 200))  # sky blue
    swatches.putpixel((1, 0), (220, 150, 120))  # skin
    plain = np.asarray(channel_mix(swatches), dtype=np.int16)[0]
    red = np.asarray(channel_mix(swatches, filter="red"), dtype=np.int16)[0]
    assert red[0] < plain[0]
    assert red[1] > plain[1]


def test_channel_mix_normalises_weights_and_returns_grey() -> None:
    white = Image.new("RGB", (4, 4), (255, 255, 255))
    out = channel_mix(white, red=2.0, green=2.0, blue=2.0)
    assert out.mode == "L"
    assert np.asarray(out).min() == 255
    assert channel_mix(Image.new("L", (3, 3), 70)).getpixel((1, 1)) == 70


def test_shadows_lift_dark_regions_and_keep_light_ones() -> None:
    data = np.full((40, 80), 230, dtype=np.uint8)
    data[:, :40] = 30
    data[18:22, 10:30] = 10  # detail inside the dark half
    out = np.asarray(shadows_highlights(Image.fromarray(data), shadows=0.6, radius=5), np.int16)
    assert out[5, 5] > 60
    assert out[5, 75] <= 233
    assert out[20, 20] < out[5, 5]  # the detail stays darker than its surround


def test_highlights_pull_light_regions_down() -> None:
    image = Image.new("L", (20, 20), 240)
    out = shadows_highlights(image, shadows=0.0, highlights=0.5)
    assert np.asarray(out).max() < 200


def test_tone_filters_keep_colour_and_alpha() -> None:
    rgba = Image.new("RGBA", (6, 6), (200, 100, 50, 90))
    for out in (levels(rgba, black=10), curve(rgba), shadows_highlights(rgba)):
        assert out.mode == "RGBA"
        assert out.getpixel((3, 3))[3] == 90


@pytest.mark.parametrize(
    ("call", "message"),
    [
        (lambda: levels(_ramp(), black=200, white=100), "black < white"),
        (lambda: levels(_ramp(), gamma=0.0), "gamma"),
        (lambda: curve(_ramp(), strength=2.0), "strength"),
        (lambda: curve(_ramp(), midpoint=1.0), "midpoint"),
        (lambda: channel_mix(_ramp(), filter="purple"), "unknown"),
        (lambda: channel_mix(_ramp(), red=3.0), "weights"),
        (lambda: channel_mix(_ramp(), red=-1.0, green=0.5, blue=0.5), "more than zero"),
        (lambda: shadows_highlights(_ramp(), shadows=2.0), "shadows"),
        (lambda: shadows_highlights(_ramp(), highlights=-0.1), "highlights"),
        (lambda: shadows_highlights(_ramp(), radius=0.5), "radius"),
    ],
)
def test_bad_settings_are_clear_errors(call: object, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        call()  # type: ignore[operator]


def test_tone_filters_parse_from_filter_specs() -> None:
    pipeline = build_filter_pipeline(
        [
            "channel_mix:filter=red",
            "levels:black=20,white=230,gamma=1.2",
            "curve:strength=0.4",
            "shadows_highlights:shadows=0.5,radius=10",
        ]
    )
    assert [step.name for step in pipeline.steps] == [
        "channel_mix",
        "levels",
        "curve",
        "shadows_highlights",
    ]
    assert pipeline.steps[1].kwargs == {"black": 20, "white": 230, "gamma": 1.2}
    assert get_filter("curve") is curve
    out = pipeline.apply(Image.new("RGB", (16, 16), (90, 140, 200)))
    assert out.mode == "L"
