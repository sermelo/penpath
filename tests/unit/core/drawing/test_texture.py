"""Tests for regions automatic texture classification (#296)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from penpath.core.drawing.pfm_regions import RegionsSettings, regions_strokes
from penpath.core.drawing.texture import (
    TEXTURE_CLASSES,
    TextureFeatures,
    classify_part,
    classify_textures,
    style_for_texture,
    texture_map_rgb,
)

PX_PER_MM = 5.0
PEN = 0.3


def _features(**overrides: float) -> TextureFeatures:
    defaults = {
        "coherence": 0.6,
        "broad": 0.5,
        "dispersion": 0.3,
        "fine": 1.0,
        "coarse": 0.05,
        "edge": 0.03,
        "peak": 1.5,
    }
    defaults.update(overrides)
    return TextureFeatures(**defaults)


def test_rule_table_separates_textures() -> None:
    assert classify_part(_features(coherence=0.7, broad=0.5, peak=1.3), "hatch") == "flow"
    assert classify_part(_features(coherence=0.25, broad=0.2, fine=2.0), "hatch") == "grain"
    assert classify_part(_features(coherence=0.55, broad=0.3, fine=1.4), "hatch") == "grain"
    assert classify_part(_features(coherence=0.55, broad=0.3, fine=0.5), "hatch") == "grain"
    assert classify_part(_features(peak=4.0, dispersion=0.8), "hatch") == "regular"
    assert classify_part(_features(edge=0.002), "hatch") == "smooth"
    assert classify_part(_features(), "solid") == "detail"
    assert classify_part(_features(), "scribble") == "flow"
    assert classify_part(_features(coherence=0.2, fine=2.0), "scribble") == "grain"


def test_horizontal_large_part_stays_regular_courses() -> None:
    assert (
        classify_part(_features(coherence=0.5, peak=1.6), "hatch", angle=5.0, area=700) == "regular"
    )


def test_style_mapping_only_overrides_flow_and_grain() -> None:
    assert style_for_texture("flow") == "flow_hatch"
    assert style_for_texture("grain") == "stipple"
    assert style_for_texture("regular") is None
    assert style_for_texture("smooth") == "stipple"
    assert style_for_texture("detail") is None
    assert set(TEXTURE_CLASSES) == {"flow", "grain", "regular", "smooth", "detail"}


def _patterns() -> Image.Image:
    image = Image.new("L", (120, 120), 200)
    draw = ImageDraw.Draw(image)
    # Top-left: brick-like regular block, horizontal courses and vertical joints.
    draw.rectangle((0, 0, 59, 59), fill=190)
    for y in range(0, 60, 8):
        draw.line((0, y, 59, y), fill=40, width=2)
    for x in range(0, 60, 12):
        draw.line((x, 0, x, 59), fill=40, width=2)
    # Top-right: fine isotropic grain.
    rng = np.random.default_rng(1)
    grain = rng.integers(0, 255, (60, 60), dtype=np.uint8)
    image.paste(Image.fromarray(grain), (60, 0))
    # Bottom-left: smooth gradient.
    gradient = np.tile(np.linspace(80, 200, 60, dtype=np.uint8), (60, 1))
    image.paste(Image.fromarray(gradient), (0, 60))
    # Bottom-right: curved concentric arcs (locally coherent, bending direction).
    draw.rectangle((60, 60, 119, 119), fill=200)
    for radius in range(6, 55, 5):
        draw.arc(
            (60 - radius, 60 - radius, 60 + radius, 60 + radius),
            start=0,
            end=90,
            fill=30,
            width=1,
        )
    return image


def test_classify_textures_on_synthetic_patterns() -> None:
    image = _patterns()
    grey = np.asarray(image, dtype=np.float64) / 255.0
    parts = np.zeros(grey.shape, dtype=np.intp)
    parts[:, 60:] = 1
    parts[60:, :60] = 2
    parts[60:, 60:] = 3
    classes, features = classify_textures(
        grey, parts, ["hatch", "hatch", "hatch", "scribble"], angles=[None] * 4, areas=[0.0] * 4
    )
    assert len(classes) == 4
    assert len(features) == 4
    assert classes[0] == "regular"
    assert classes[1] == "grain"
    assert classes[2] == "smooth"
    assert classes[3] == "flow"


def _draw(image: Image.Image, **values: object) -> list:
    return regions_strokes(image, RegionsSettings(**values), PX_PER_MM, PEN)  # type: ignore[arg-type]


def test_auto_style_off_is_byte_identical() -> None:
    image = _patterns()
    base = _draw(image, colour="", seed=3)
    off = _draw(image, colour="", seed=3, auto_style=False)
    assert [line.wkt for line in base] == [line.wkt for line in off]


def test_auto_style_changes_textured_parts_and_explicit_treatments_win() -> None:
    image = _patterns()
    base = _draw(image, colour="", seed=3)
    auto = _draw(image, colour="", seed=3, auto_style=True)
    assert [line.wkt for line in base] != [line.wkt for line in auto]
    explicit = _draw(image, colour="", seed=3, auto_style=True, treatments={"hatch": "stipple"})
    assert [line.wkt for line in explicit] != [line.wkt for line in auto]


def test_debug_texture_map_writes_coloured_png(tmp_path: Path) -> None:
    image = _patterns()
    debug = tmp_path / "textures.png"
    _draw(image, colour="", seed=3, debug_map=str(debug))
    assert debug.is_file()
    with Image.open(debug) as opened:
        array = np.asarray(opened.convert("RGB"))
    assert array.shape[:2] == (120, 120)
    assert len({tuple(colour) for colour in array.reshape(-1, 3).tolist()}) >= 2
    csv_path = debug.with_suffix(".csv")
    assert csv_path.is_file()
    text = csv_path.read_text(encoding="utf-8")
    assert "broad_coherence" in text.splitlines()[0]
    assert "texture" in text.splitlines()[0]
    assert len(text.splitlines()) > 1


def test_texture_map_rgb_uses_class_colours() -> None:
    parts = np.array([[0, 1], [1, 0]])
    rgb = texture_map_rgb(parts, ["flow", "grain"])
    assert tuple(rgb[0, 0]) != tuple(rgb[0, 1])


def test_smooth_skin_parts_are_not_given_stipple() -> None:
    from penpath.core.drawing.pfm_regions import _assign_auto_styles, _Part
    from penpath.core.image.skin import skin_mask

    image = Image.new("RGB", (200, 200), (40, 90, 50))
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 40, 99, 160), fill=(224, 172, 140))
    rgb = np.asarray(image, dtype=np.float64) / 255.0
    parts = np.zeros((200, 200), dtype=np.intp)
    parts[40:161, 40:100] = 1
    assert skin_mask(image)[100, 70]
    described = [
        _Part((slice(0, 200), slice(0, 200)), 500.0, 0.2, 0, None, "hatch"),
        _Part((slice(40, 161), slice(40, 100)), 500.0, 0.3, 0, None, "hatch"),
        _Part((slice(0, 200), slice(0, 200)), 500.0, 0.6, 0, None, "hatch"),
        _Part((slice(0, 200), slice(0, 200)), 500.0, 0.7, 0, None, "hatch"),
    ]
    _assign_auto_styles(
        RegionsSettings(auto_style=True),
        described,
        ["smooth", "smooth", "smooth", "smooth"],
        rgb,
        parts,
    )
    assert described[0].style == "stipple"
    assert described[1].style is None
    assert described[2].style is None
    assert described[3].style is None


def test_dark_smooth_patch_keeps_plain_regions_ink() -> None:
    image = Image.new("L", (160, 120), 110)
    draw = ImageDraw.Draw(image)
    for y in range(5, 115, 8):
        draw.line((5, y, 154, y), fill=100, width=2)
    base = _draw(image, colour="", seed=3)
    auto = _draw(image, colour="", seed=3, auto_style=True)
    assert [line.wkt for line in base] == [line.wkt for line in auto]
