"""Tests for channel_mix's automatic weights and the guided filter (#238)."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from penpath.core.drawing import pfm_contour, pfm_pen_and_ink
from penpath.core.image import channel_mix, get_filter, guided
from penpath.core.image.smooth import guided_smooth
from penpath.core.image.tone import LUMINANCE, auto_mix_weights
from penpath.core.resolve import build_filter_pipeline


def _isoluminant() -> Image.Image:
    """Left half red, right half green, the same luminance (both grey ~119)."""
    data = np.zeros((32, 64, 3), dtype=np.uint8)
    data[:, :32] = (255, 72, 0)
    data[:, 32:] = (0, 168, 158)
    return Image.fromarray(data)


def _halves_differ(image: Image.Image) -> float:
    values = np.asarray(image, dtype=np.float64)
    return abs(values[:, :32].mean() - values[:, 32:].mean())


def test_luminance_loses_isoluminant_colours_and_auto_keeps_them() -> None:
    image = _isoluminant()
    assert _halves_differ(channel_mix(image)) < 10
    assert _halves_differ(channel_mix(image, filter="auto")) > 100


def test_auto_weights_are_non_negative_and_add_up_to_one() -> None:
    weights = auto_mix_weights(_isoluminant())
    assert min(weights) >= 0.0
    assert sum(weights) == pytest.approx(1.0)
    assert auto_mix_weights(_isoluminant()) == weights  # fixed seed: repeatable


def test_strength_blends_from_luminance_to_the_chosen_weights() -> None:
    image = _isoluminant()
    plain = channel_mix(image)
    assert np.array_equal(np.asarray(channel_mix(image, filter="auto", strength=0.0)), plain)
    half = _halves_differ(channel_mix(image, filter="auto", strength=0.5))
    full = _halves_differ(channel_mix(image, filter="auto"))
    assert _halves_differ(plain) < half < full


def test_strength_softens_a_named_filter() -> None:
    swatch = Image.new("RGB", (2, 2), (40, 80, 200))
    plain = channel_mix(swatch).getpixel((0, 0))
    red = channel_mix(swatch, filter="red").getpixel((0, 0))
    soft = channel_mix(swatch, filter="red", strength=0.5).getpixel((0, 0))
    assert red < soft < plain  # type: ignore[operator]


def test_auto_on_grey_input_is_unchanged() -> None:
    assert channel_mix(Image.new("L", (8, 8), 90), filter="auto").getpixel((1, 1)) == 90
    assert sum(LUMINANCE) == pytest.approx(1.0)


def _noisy_step() -> np.ndarray:
    """Dark left half, light right half, plus noise."""
    rng = np.random.default_rng(0)
    data = np.where(np.arange(64) < 32, 60.0, 200.0)[None, :].repeat(64, axis=0)
    return np.clip(data + rng.normal(0, 12, data.shape), 0, 255)


def test_guided_smooths_flat_areas_and_keeps_the_edge() -> None:
    noisy = _noisy_step()
    out = np.asarray(guided(Image.fromarray(noisy.astype(np.uint8))), dtype=np.float64)
    assert out[:, 4:26].std() < 0.5 * noisy[:, 4:26].std()
    assert out[:, 38:60].std() < 0.5 * noisy[:, 38:60].std()
    # The step stays sharp: two pixels either side of it still differ by most of the step.
    assert out[:, 33].mean() - out[:, 30].mean() > 100


def test_larger_eps_smooths_stronger_edges() -> None:
    image = Image.fromarray(_noisy_step().astype(np.uint8))
    sharp = np.asarray(guided(image, radius=4, eps=0.01), dtype=np.float64)
    soft = np.asarray(guided(image, radius=4, eps=1.0), dtype=np.float64)
    assert soft[:, 33].mean() - soft[:, 30].mean() < sharp[:, 33].mean() - sharp[:, 30].mean()


def test_guided_keeps_colour_mode_and_alpha() -> None:
    rgba = Image.new("RGBA", (16, 16), (200, 40, 40, 128))
    out = guided(rgba)
    assert out.mode == "RGBA"
    assert out.getpixel((8, 8)) == (200, 40, 40, 128)


def test_drawing_styles_share_one_guided_smooth() -> None:
    assert pfm_pen_and_ink.guided_smooth is guided_smooth
    assert pfm_contour.guided_smooth is guided_smooth
    flat = np.full((10, 10), 0.4)
    assert np.allclose(guided_smooth(flat, 2, 0.01), flat)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [({"radius": 0}, "radius"), ({"radius": 51}, "radius"), ({"eps": 0.0}, "eps")],
)
def test_guided_bad_settings(kwargs: dict[str, float], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        guided(Image.new("L", (8, 8)), **kwargs)  # type: ignore[arg-type]


def test_channel_mix_bad_strength() -> None:
    with pytest.raises(ValueError, match="strength"):
        channel_mix(_isoluminant(), strength=1.5)


def test_new_settings_parse_from_filter_specs() -> None:
    pipeline = build_filter_pipeline(
        ["channel_mix:filter=auto,strength=0.5", "guided:radius=6,eps=0.02"]
    )
    assert pipeline.steps[0].kwargs == {"filter": "auto", "strength": 0.5}
    assert pipeline.steps[1].kwargs == {"radius": 6, "eps": 0.02}
    assert get_filter("guided") is guided
    assert pipeline.apply(_isoluminant()).mode == "L"
