"""Tests for the Pen-and-ink PFM (engraving-style cross-hatching)."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image, ImageDraw
from pydantic import ValidationError
from shapely import LineString

from penpath.cli.main import main
from penpath.core.drawing.pfm_pen_and_ink import PenAndInkSettings, pen_and_ink_strokes
from penpath.core.drawing.registry import get_pfm
from penpath.presets.pfms import PEN_AND_INK_PRESETS

PX_PER_MM = 4.0
PEN = 0.4


def _disc(size: int = 160, grey: int = 90) -> Image.Image:
    """A grey disc on white paper, darker towards the right."""
    image = Image.new("L", (size, size), 255)
    draw = ImageDraw.Draw(image)
    for x in range(30, 130):
        shade = grey - (x - 30) * grey // 120
        draw.line([(x, 0), (x, size)], fill=shade)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((30, 30, 130, 130), fill=255)
    return Image.composite(image, Image.new("L", (size, size), 255), mask)


def _draw(image: Image.Image, **settings: object) -> list[LineString]:
    return pen_and_ink_strokes(image, PenAndInkSettings(**settings), PX_PER_MM, PEN)  # type: ignore[arg-type]


def _direction(line: LineString) -> float:
    (x0, y0), (x1, y1) = line.coords[0], line.coords[-1]
    return math.degrees(math.atan2(-(y1 - y0), x1 - x0)) % 180.0


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"shares": (0.2, 0.4), "angles": (0.0, 1.0), "spacing": (1.0, 1.0)}, "must not increase"),
        ({"shares": (0.5,), "angles": (0.0, 45.0)}, "same number"),
        ({"shares": (1.5,), "angles": (0.0,), "spacing": (1.0,)}, r"\(0, 1\]"),
        ({"spacing": (1.0, 0.0, 1.0)}, "positive"),
        ({"shares": (), "angles": (), "spacing": ()}, "1 to 4"),
    ],
)
def test_settings_reject_inconsistent_families(settings: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        PenAndInkSettings(**settings)  # type: ignore[arg-type]


def test_blank_paper_draws_nothing() -> None:
    assert _draw(Image.new("L", (80, 60), 255)) == []


def test_white_background_stays_paper() -> None:
    lines = _draw(_disc(), silhouette=False)
    assert lines
    for line in lines:
        x, y = line.centroid.x, line.centroid.y
        assert math.hypot(x - 80, y - 80) <= 52  # inside the disc (radius 50) plus rounding


def test_silhouette_outlines_the_subject() -> None:
    with_outline = _draw(_disc())
    without = _draw(_disc(), silhouette=False)
    extra = [line for line in with_outline if line not in without]
    assert any(line.length > 250 for line in extra)  # the disc's circumference is ~314 px


def test_darkest_family_only_in_the_darkest_share() -> None:
    ramp = np.tile(np.linspace(230, 20, 120), (80, 1))  # lighter left, darker right
    image = Image.new("L", (160, 120), 255)
    image.paste(Image.fromarray(ramp.astype(np.uint8)), (20, 20))
    lines = _draw(
        image, shares=(0.5, 0.2), angles=(90.0, 0.0), spacing=(1.0, 1.0), jitter=0.0,
        silhouette=False,
    )  # fmt: skip
    across = [line for line in lines if _direction(line) < 10 or _direction(line) > 170]
    assert across  # the second (0 degree) family exists
    assert all(line.centroid.x > 20 + 120 * 0.7 for line in across)  # only in the darkest fifth


def test_more_families_where_darker() -> None:
    lines = _draw(_disc(), silhouette=False)
    left = [line for line in lines if line.centroid.x < 80]
    right = [line for line in lines if line.centroid.x >= 80]
    assert sum(line.length for line in right) > 2 * sum(line.length for line in left)


def test_equal_seeds_give_equal_strokes() -> None:
    first = _draw(_disc(), seed=3)
    assert [line.wkt for line in first] == [line.wkt for line in _draw(_disc(), seed=3)]


def test_jitter_staggers_line_ends() -> None:
    hard = _draw(_disc(), silhouette=False, jitter=0.0, seed=1)
    soft = _draw(_disc(), silhouette=False, jitter=0.3, seed=1)
    assert [line.wkt for line in hard] != [line.wkt for line in soft]


def test_depth_bows_the_lines(tmp_path: Path) -> None:
    rows, cols = np.mgrid[0:160, 0:160]
    dome = np.clip(1.0 - np.hypot(rows - 80, cols - 80) / 60.0, 0.0, 1.0)
    depth = tmp_path / "depth.png"
    Image.fromarray((dome * 255).astype(np.uint8)).save(depth)

    def bend(line: LineString) -> float:
        chord = LineString([line.coords[0], line.coords[-1]])
        return max(chord.distance(LineString([point, point])) for point in line.coords)

    flat = {"silhouette": False, "lines": False, "jitter": 0.0}
    straight = _draw(_disc(), **flat)
    bowed = _draw(_disc(), **flat, depth=str(depth), bulge=6.0)
    assert max(map(bend, straight)) < 1.0
    assert max(map(bend, bowed)) > 2.0


def test_registered_with_soft_and_bold_presets() -> None:
    function, model = get_pfm("pen_and_ink")
    assert function is pen_and_ink_strokes
    assert model is PenAndInkSettings
    assert set(PEN_AND_INK_PRESETS) == {"soft", "bold"}
    assert PEN_AND_INK_PRESETS["bold"].jitter == 0.0


def test_convert_runs_the_pen_and_ink_preset(tmp_path: Path) -> None:
    photo = tmp_path / "disc.png"
    _disc().save(photo)
    output = tmp_path / "out.svg"
    result = CliRunner().invoke(
        main,
        [
            "convert",
            str(photo),
            "-o",
            str(output),
            "--no-vpype",
            "--paper",
            "a5",
            "--pfm",
            "pen_and_ink:bold",
        ],
    )
    assert result.exit_code == 0, result.output
    assert output.read_text().count("<path") > 10


def _portrait(tmp_path: Path) -> tuple[Image.Image, Path]:
    """A grey face with dark eyes and mouth on a light coat, plus its skin mask."""
    image = Image.new("L", (160, 160), 255)
    draw = ImageDraw.Draw(image)
    draw.rectangle((20, 90, 140, 160), fill=215)  # coat
    draw.ellipse((45, 15, 115, 95), fill=140)  # face: the darker part of the subject
    draw.line((62, 45, 74, 45), fill=20, width=2)  # eyes
    draw.line((86, 45, 98, 45), fill=20, width=2)
    draw.arc((65, 55, 95, 80), 20, 160, fill=20, width=2)  # mouth
    mask = Image.new("L", (160, 160), 0)
    ImageDraw.Draw(mask).ellipse((45, 15, 115, 95), fill=255)
    skin = tmp_path / "skin.png"
    mask.save(skin)
    return image, skin


def _on_face(lines: list[LineString]) -> list[LineString]:
    return [line for line in lines if math.hypot(line.centroid.x - 80, line.centroid.y - 55) < 25]


def test_skin_mask_keeps_the_face_light(tmp_path: Path) -> None:
    image, skin = _portrait(tmp_path)
    hatch_only = {"lines": False, "silhouette": False, "jitter": 0.0}
    plain = sum(line.length for line in _on_face(_draw(image, **hatch_only)))
    gentle = sum(line.length for line in _on_face(_draw(image, **hatch_only, skin=str(skin))))
    assert plain > 0
    assert gentle < 0.5 * plain


def test_feature_lines_draw_eyes_and_mouth(tmp_path: Path) -> None:
    image, skin = _portrait(tmp_path)
    no_hatch = {"shares": (0.01,), "angles": (0.0,), "spacing": (5.0,), "silhouette": False}
    with_lines = _on_face(_draw(image, **no_hatch, skin=str(skin)))
    without = _on_face(_draw(image, **no_hatch, skin=str(skin), lines=False))
    assert len(with_lines) >= len(without) + 3  # two eyes and a mouth


def test_convert_resolves_skin_auto_from_the_colour_photo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PENPATH_CACHE_DIR", str(tmp_path / "cache"))
    photo = tmp_path / "face.png"
    image = Image.new("RGB", (200, 200), "white")
    ImageDraw.Draw(image).ellipse((40, 30, 160, 170), fill=(224, 172, 140))
    image.save(photo)
    output = tmp_path / "out.svg"
    result = CliRunner().invoke(
        main,
        [
            "convert",
            str(photo),
            "-o",
            str(output),
            "--no-vpype",
            "--paper",
            "a5",
            "--pfm",
            "pen_and_ink:soft",
            "-s",
            "skin=auto",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Skin mask:" in result.output
    assert list((tmp_path / "cache" / "skin").glob("*.png"))
