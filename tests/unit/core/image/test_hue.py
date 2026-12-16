"""Tests for the Lab LCh hue-shift filter (#313)."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from skimage.color import lab2rgb, rgb2lab

from penpath.core.image.hue import (
    auto_hue_from,
    find_palette_pen,
    hue,
    palette_pen_hue,
    pen_hue_list,
    pen_lab_hue,
)
from penpath.core.image.pipeline import FilterPipeline, get_filter, list_filters
from penpath.core.models import Pen


def _lab_color(lightness: float, a: float, b: float) -> tuple[int, int, int]:
    rgb = np.clip(lab2rgb(np.array([[[lightness, a, b]]], dtype=np.float64))[0, 0], 0.0, 1.0)
    red, green, blue = (int(np.rint(float(channel) * 255.0)) for channel in rgb)
    return red, green, blue


OLIVE = _lab_color(45.0, -5.0, 20.0)  # hue ~104 deg, between green (146) and brown (63)
SKIN = (224, 172, 140)
RED = (200, 40, 40)
GREY = (128, 128, 128)
CREAM = _lab_color(90.0, 1.0, 8.0)  # low chroma wall, hue ~83 deg


def _lab(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    lab = rgb2lab(np.array(rgb, dtype=np.float64).reshape(1, 1, 3) / 255.0)[0, 0]
    return float(lab[0]), float(lab[1]), float(lab[2])


def _pens() -> list[Pen]:
    return [
        Pen(name="stabilo_88_red", width_mm=0.4, color="#E4002B"),
        Pen(name="stabilo_88_green", width_mm=0.4, color="#00963E"),
        Pen(name="stabilo_88_light_green", width_mm=0.4, color="#A9D18E"),
        Pen(name="stabilo_88_brown", width_mm=0.4, color="#7A4B23"),
        Pen(name="stabilo_88_black", width_mm=0.4, color="#000000"),
    ]


def _five_pens() -> list[Pen]:
    return [
        Pen(name="red", width_mm=0.4, color="#E4002B"),
        Pen(name="green", width_mm=0.4, color="#00963E"),
        Pen(name="brown", width_mm=0.4, color="#7A4B23"),
        Pen(name="blue", width_mm=0.4, color="#1E3A8A"),
        Pen(name="black", width_mm=0.4, color="#000000"),
    ]


def test_pen_hues_skip_neutral_and_match_name() -> None:
    pens = _pens()
    assert len(pen_hue_list(pens)) == 4  # black is neutral
    assert find_palette_pen(pens, "green").name == "stabilo_88_green"
    assert find_palette_pen(pens, "light_green").name == "stabilo_88_light_green"
    assert 140.0 < palette_pen_hue(pens, "green") < 155.0
    assert 25.0 < pen_lab_hue(pens[0]) < 40.0
    with pytest.raises(ValueError, match="not in the palette"):
        find_palette_pen(pens, "purple")


def test_hue_shifts_olive_toward_green_and_boosts_chroma() -> None:
    image = Image.new("RGB", (80, 80), OLIVE)
    before_l, before_a, before_b = _lab(OLIVE)
    before_hue = math.degrees(math.atan2(before_b, before_a)) % 360.0
    before_chroma = math.hypot(before_a, before_b)
    out = hue(
        image,
        from_hue=105.0,
        to_hue=146.0,
        width=40.0,
        chroma=1.6,
        min_chroma=12.0,
        protect="none",
        smooth_px=0.0,
    )
    pixel = np.asarray(out)[40, 40]
    after_l, after_a, after_b = _lab((int(pixel[0]), int(pixel[1]), int(pixel[2])))
    after_hue = math.degrees(math.atan2(after_b, after_a)) % 360.0
    after_chroma = math.hypot(after_a, after_b)
    assert abs(((after_hue - 146.0 + 180.0) % 360.0) - 180.0) < 8.0
    assert after_hue != pytest.approx(before_hue)
    assert after_chroma > before_chroma * 1.4
    assert after_l == pytest.approx(before_l, abs=1.0)


def test_hue_leaves_neutrals_low_chroma_and_far_colours_unchanged() -> None:
    image = Image.new("RGB", (160, 80), GREY)
    image.paste(Image.new("RGB", (40, 80), OLIVE), (0, 0))
    image.paste(Image.new("RGB", (40, 80), CREAM), (40, 0))
    image.paste(Image.new("RGB", (40, 80), RED), (80, 0))
    image.paste(Image.new("RGB", (40, 80), SKIN), (120, 0))
    out = hue(
        image,
        from_hue=105.0,
        to_hue=146.0,
        width=40.0,
        chroma=1.6,
        min_chroma=12.0,
        protect="none",
        smooth_px=0.0,
    )
    source = np.asarray(image)
    result = np.asarray(out)
    for x in (60, 100, 140):
        assert np.abs(result[40, x].astype(int) - source[40, x].astype(int)).max() <= 1
    assert np.abs(result[40, 10].astype(int) - source[40, 10].astype(int)).max() > 5


def test_hue_protects_skin_mask_and_leaves_outside_alone() -> None:
    image = Image.new("RGB", (160, 160), OLIVE)
    skin = np.zeros((160, 160), dtype=bool)
    skin[70:90, 70:90] = True
    protected = hue(
        image,
        from_hue=105.0,
        to_hue=146.0,
        protect="skin",
        skin_mask=skin,
        protect_px=5,
        smooth_px=0.0,
    )
    unprotected = hue(
        image,
        from_hue=105.0,
        to_hue=146.0,
        protect="none",
        smooth_px=0.0,
    )
    assert np.array_equal(np.asarray(protected)[80, 80], np.asarray(image)[80, 80])
    assert not np.array_equal(np.asarray(unprotected)[80, 80], np.asarray(image)[80, 80])
    assert np.array_equal(np.asarray(protected)[20, 20], np.asarray(unprotected)[20, 20])


def test_hue_mask_limits_the_shift(tmp_path: Path) -> None:
    image = Image.new("RGB", (100, 50), OLIVE)
    mask = tmp_path / "mask.png"
    mask_image = Image.new("L", (100, 50), 0)
    mask_image.paste(255, (0, 0, 50, 50))
    mask_image.save(mask)
    out = hue(
        image,
        from_hue=105.0,
        to_hue=146.0,
        protect="none",
        mask=str(mask),
        smooth_px=0.0,
    )
    source = np.asarray(image)
    result = np.asarray(out)
    # mask white = subject to protect; the shift acts on the rest.
    assert np.array_equal(result[25, 20], source[25, 20])
    assert np.abs(result[25, 80].astype(int) - source[25, 80].astype(int)).max() > 5


def test_auto_hue_from_picks_olive_cluster_far_from_pens() -> None:
    image = Image.new("RGB", (160, 100), (30, 30, 30))
    image.paste(Image.new("RGB", (100, 100), OLIVE), (0, 0))
    image.paste(Image.new("RGB", (30, 100), RED), (120, 0))
    pen_hues = pen_hue_list(_five_pens())
    detected = auto_hue_from(image, pen_hues, min_chroma=12.0)
    assert abs(((detected - 104.0 + 180.0) % 360.0) - 180.0) < 8.0
    with pytest.raises(ValueError, match="from=auto found no"):
        auto_hue_from(Image.new("RGB", (40, 40), GREY), pen_hues, min_chroma=12.0)


def test_hue_alpha_is_preserved_and_bad_settings_raise() -> None:
    rgba = Image.new("RGBA", (20, 20), (*OLIVE, 123))
    out = hue(rgba, from_hue=105.0, to_hue=146.0, protect="none", smooth_px=0.0)
    assert out.mode == "RGBA"
    assert np.all(np.asarray(out)[..., 3] == 123)
    with pytest.raises(ValueError, match="width"):
        hue(rgba, from_hue=105.0, to_hue=146.0, width=0.0)
    with pytest.raises(ValueError, match="protect"):
        hue(rgba, from_hue=105.0, to_hue=146.0, protect="clothes")
    with pytest.raises(ValueError, match="unknown hue setting"):
        hue(rgba, from_hue=105.0, to_hue=146.0, mystery=1)
    with pytest.raises(ValueError, match="hue from="):
        hue(rgba, from_hue="auto", to_hue=146.0)


def test_hue_registered_as_filter_and_pipeline_accepts_from_to() -> None:
    assert get_filter("hue") is hue
    assert "hue" in list_filters()
    pipeline = FilterPipeline()
    pipeline.add_step("hue", **{"from": 105.0, "to": 146.0, "protect": "none", "smooth_px": 0.0})
    out = pipeline.apply(Image.new("RGB", (40, 40), OLIVE))
    result_lab = _lab(tuple(int(c) for c in np.asarray(out)[20, 20]))
    assert abs((math.degrees(math.atan2(result_lab[2], result_lab[1])) % 360.0) - 146.0) < 8.0


def test_hue_mm_margins_scale_with_working_resolution() -> None:
    image = Image.new("RGB", (120, 120), OLIVE)
    skin = np.zeros((120, 120), dtype=bool)
    skin[60, 60] = True
    by_mm = hue(
        image,
        from_hue=105.0,
        to_hue=146.0,
        protect="skin",
        skin_mask=skin,
        protect_mm=1.0,
        smooth_mm=0.2,
        pixels_per_mm=5.0,
    )
    by_px = hue(
        image,
        from_hue=105.0,
        to_hue=146.0,
        protect="skin",
        skin_mask=skin,
        protect_px=5.0,
        smooth_px=1.0,
    )
    assert np.array_equal(np.asarray(by_mm), np.asarray(by_px))
    assert np.array_equal(np.asarray(by_mm)[60, 60], np.asarray(image)[60, 60])


def test_hue_auto_and_pen_aliases_need_convert_resolution() -> None:
    image = Image.new("RGB", (20, 20), OLIVE)
    with pytest.raises(ValueError, match="resolved by penpath convert"):
        hue(image, from_hue="auto", to_hue=146.0)
    with pytest.raises(ValueError, match="resolved by penpath convert"):
        hue(image, from_hue=105.0, to_hue="pen:green")
