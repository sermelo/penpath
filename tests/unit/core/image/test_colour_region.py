"""Colour regions for ``colour_pens``: mask, pen hue and spec parsing."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from penpath.core.image.colour_region import (
    colour_region_mask,
    parse_colour_pen_spec,
    pen_hue,
)
from penpath.core.models import Pen

RED = (220, 20, 40)
SKIN = (225, 175, 145)
BLUE = (30, 60, 140)


def _scene() -> Image.Image:
    """A blue field with a red patch (left), a skin patch (right) and a red speck."""
    pixels = np.zeros((60, 100, 3), dtype=np.uint8)
    pixels[:] = BLUE
    pixels[10:40, 10:40] = RED
    pixels[10:40, 60:90] = SKIN
    pixels[50:52, 50:52] = RED
    return Image.fromarray(pixels)


def test_mask_covers_the_saturated_red_patch_only() -> None:
    red_hue = pen_hue(Pen(name="red", width_mm=0.4, color="#E4002B"))
    mask = colour_region_mask(_scene(), red_hue, min_area_mm2=10.0)
    assert mask[15:35, 15:35].all()
    assert not mask[10:40, 60:90].any()  # skin is not saturated enough
    assert not mask[:, :].sum() > 30 * 30 + 4 * 30  # no spread into the blue
    assert not mask[50:52, 50:52].any()  # speck smaller than min_area dropped


def test_exclude_keeps_pixels_out_of_the_region() -> None:
    red_hue = pen_hue(Pen(name="red", width_mm=0.4, color="#E4002B"))
    exclude = np.zeros((60, 100), dtype=bool)
    exclude[10:40, 10:25] = True
    mask = colour_region_mask(_scene(), red_hue, exclude=exclude, min_area_mm2=10.0)
    assert not mask[exclude].any()
    assert mask[15:35, 28:38].all()


def test_patch_enclosed_by_the_excluded_area_is_dropped() -> None:
    pixels = np.zeros((60, 100, 3), dtype=np.uint8)
    pixels[:] = (230, 230, 230)
    pixels[20:40, 20:40] = RED  # a red cheek inside the skin mask's hole
    pixels[20:40, 60:90] = RED  # a red hat next to the face
    exclude = np.zeros((60, 100), dtype=bool)
    exclude[10:50, 10:50] = True
    exclude[20:40, 20:40] = False
    exclude[20:40, 50:60] = True
    mask = colour_region_mask(Image.fromarray(pixels), 31.0, exclude=exclude, min_area_mm2=10.0)
    assert not mask[20:40, 20:40].any()
    assert mask[25:35, 65:85].all()


def test_low_thresholds_and_a_wide_window_take_skin_too() -> None:
    mask = colour_region_mask(_scene(), 50.0, width=40.0, min_chroma=10.0, min_saturation=0.2)
    assert mask[15:35, 65:85].all()


def test_dark_red_counts_but_dark_brown_does_not() -> None:
    pixels = np.zeros((40, 80, 3), dtype=np.uint8)
    pixels[:] = (230, 230, 230)
    pixels[5:35, 5:35] = (90, 10, 15)  # dark red suit: low lightness, deep colour
    pixels[5:35, 45:75] = (70, 50, 35)  # dark brown hair: low chroma
    mask = colour_region_mask(Image.fromarray(pixels), 31.0, min_area_mm2=10.0)
    assert mask[10:30, 10:30].all()
    assert not mask[5:35, 45:75].any()


def test_grey_pen_has_no_hue() -> None:
    with pytest.raises(ValueError, match="hue=DEGREES"):
        pen_hue(Pen(name="black", width_mm=0.4, color="#000000"))


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"width": 0.0}, "width"),
        ({"min_chroma": -1.0}, "min_chroma"),
        ({"min_saturation": 1.5}, "min_saturation"),
        ({"pixels_per_mm": 0.0}, "pixels_per_mm"),
        ({"min_area_mm2": -1.0}, "min_area"),
        ({"exclude": np.zeros((5, 5), dtype=bool)}, "exclude"),
    ],
)
def test_mask_rejects_bad_settings(kwargs: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        colour_region_mask(_scene(), 30.0, **kwargs)  # type: ignore[arg-type]


def test_exclude_shape_error_reports_the_mask_shape() -> None:
    with pytest.raises(ValueError, match=r"exclude mask shape is \(5, 5\), expected \(60, 100\)"):
        colour_region_mask(_scene(), 30.0, exclude=np.zeros((5, 5), dtype=bool))


def test_spec_without_options_is_just_the_pen() -> None:
    assert parse_colour_pen_spec("0.4,#E4002B") == ("0.4,#E4002B", {})


def test_spec_options_map_to_model_fields() -> None:
    pen, options = parse_colour_pen_spec(
        "red @ hue=35, width=20,min_chroma=50,min_saturation=0.6,"
        "min_area=5,protect=none,mask=hats.png"
    )
    assert pen == "red"
    assert options == {
        "hue": 35.0,
        "width": 20.0,
        "min_chroma": 50.0,
        "min_saturation": 0.6,
        "min_area": 5.0,
        "protect_skin": False,
        "mask": "hats.png",
    }


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ("@hue=30", "no pen"),
        ("red@hue", "KEY=VALUE"),
        ("red@colour=30", "unknown colour pen option"),
        ("red@width=wide", "must be a number"),
        ("red@protect=faces", "protect"),
    ],
)
def test_bad_specs_say_what_to_fix(spec: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_colour_pen_spec(spec)
