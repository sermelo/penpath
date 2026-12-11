"""Tests for the Regions PFM (each part with its own line direction and treatment)."""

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
from penpath.core.drawing.pfm_regions import (
    RegionsSettings,
    _Part,
    assign_angles,
    hatch_in_mask,
    load_colour,
    peak_direction,
    regions_strokes,
    scribble_in_mask,
)
from penpath.core.drawing.registry import get_pfm, list_pfms

PX_PER_MM = 5.0
PEN = 0.3


def _draw(image: Image.Image, **overrides: object) -> list[LineString]:
    values: dict[str, object] = {"colour": "", "seed": 3, "lines": False}
    values.update(overrides)
    return regions_strokes(image, RegionsSettings(**values), PX_PER_MM, PEN)  # type: ignore[arg-type]


def _angle(stroke: LineString) -> float:
    (x0, y0), (x1, y1) = stroke.coords[0], stroke.coords[-1]
    return math.degrees(math.atan2(y1 - y0, x1 - x0)) % 180.0


def _gap(first: float, second: float) -> float:
    gap = abs(first - second) % 180.0
    return min(gap, 180.0 - gap)


def _striped_halves() -> Image.Image:
    """Mid-grey left half striped horizontally, right half striped vertically."""
    image = Image.new("L", (400, 200), 255)
    draw = ImageDraw.Draw(image)
    for y in range(0, 200, 8):
        draw.rectangle((0, y, 199, y + 3), fill=70)
        draw.rectangle((0, y + 4, 199, y + 7), fill=130)
    for x in range(200, 400, 8):
        draw.rectangle((x, 0, x + 3, 199), fill=70)
        draw.rectangle((x + 4, 0, x + 7, 199), fill=130)
    return image


def test_registered_with_its_settings() -> None:
    assert "regions" in list_pfms()
    fn, settings_model = get_pfm("regions")
    assert fn is regions_strokes
    assert settings_model is RegionsSettings


@pytest.mark.parametrize("levels", [(0.2, 0.4, 0.6), (0.4, 0.2, 0.6, 0.8), (0.1, 0.4, 0.6, 1.2)])
def test_levels_must_be_four_increasing_values_in_range(levels: tuple[float, ...]) -> None:
    with pytest.raises(ValidationError):
        RegionsSettings(levels=levels)


def test_direction_below_one_is_rejected() -> None:
    with pytest.raises(ValidationError):
        RegionsSettings(direction=0.5)


def test_blank_image_draws_nothing() -> None:
    assert _draw(Image.new("L", (100, 100), 255)) == []


def test_colour_auto_needs_convert() -> None:
    with pytest.raises(ValueError, match="colour=auto"):
        regions_strokes(Image.new("L", (50, 50), 0), RegionsSettings(), PX_PER_MM, PEN)


def test_load_colour_puts_transparent_pixels_on_white(tmp_path: Path) -> None:
    path = tmp_path / "cut.png"
    Image.new("RGBA", (10, 10), (0, 0, 0, 0)).save(path)
    rgb = load_colour(str(path), (20, 20))
    assert rgb.shape == (20, 20, 3)
    assert np.allclose(rgb, 1.0)


def test_each_half_is_hatched_along_its_own_edges() -> None:
    """Horizontal stripes get horizontal lines, vertical stripes vertical ones."""
    strokes = [s for s in _draw(_striped_halves(), scribble=False) if s.length > 10.0]
    left = [_angle(s) for s in strokes if s.centroid.x < 180]
    right = [_angle(s) for s in strokes if s.centroid.x > 220]
    assert left and right
    assert np.mean([_gap(a, 0.0) < 10.0 for a in left]) > 0.5
    assert np.mean([_gap(a, 90.0) < 10.0 for a in right]) > 0.5


def test_strokes_stay_inside_the_image() -> None:
    image = _striped_halves()
    for stroke in _draw(image, lines=True):
        xs, ys = np.asarray(stroke.coords).T
        assert xs.min() >= 0.0 and xs.max() <= image.width - 1
        assert ys.min() >= 0.0 and ys.max() <= image.height - 1


def test_small_dark_part_is_filled_solid() -> None:
    """A 6 mm black square on white is filled at about the pen width."""
    image = Image.new("L", (150, 150), 255)
    ImageDraw.Draw(image).rectangle((60, 60, 89, 89), fill=0)
    inside = [s for s in _draw(image) if 58 <= s.centroid.x <= 91 and 58 <= s.centroid.y <= 91]
    side_mm = 30 / PX_PER_MM
    assert len(inside) >= 0.8 * side_mm / PEN


def test_light_part_stays_paper() -> None:
    image = Image.new("L", (150, 150), 245)
    ImageDraw.Draw(image).rectangle((0, 0, 74, 149), fill=60)
    strokes = _draw(image)
    assert strokes
    assert all(s.centroid.x < 80 for s in strokes)


def test_same_seed_gives_same_strokes() -> None:
    image = _striped_halves()
    first = [s.wkt for s in _draw(image, seed=5)]
    assert first == [s.wkt for s in _draw(image, seed=5)]


def test_feature_lines_add_thin_dark_lines() -> None:
    image = Image.new("L", (200, 200), 255)
    ImageDraw.Draw(image).line((20, 100, 180, 100), fill=0, width=2)
    assert len(_draw(image, lines=True)) > len(_draw(image, lines=False))


def test_peak_direction_finds_the_edge_and_its_strength() -> None:
    bins = np.zeros((10, 10), dtype=np.intp) + 18  # gradients point along y: 90 degrees
    weight = np.ones((10, 10))
    angle, strength = peak_direction(bins, weight, np.ones((10, 10), dtype=bool))
    assert _gap(angle, 0.0) < 6.0  # edges run across the gradient
    assert strength > 5.0
    flat = peak_direction(bins, np.zeros((10, 10)), np.ones((10, 10), dtype=bool))
    assert flat == (0.0, 1.0)


def test_look_alike_neighbours_are_turned_apart() -> None:
    box = (slice(0, 1), slice(0, 1))
    big = _Part(box, 100.0, 0.5, 0, 30.0, "hatch")
    small = _Part(box, 10.0, 0.52, 1, 35.0, "hatch")
    assign_angles([big, small], [{1}, {0}])
    assert big.angle == 30.0
    assert small.angle == pytest.approx(80.0)


def test_part_without_direction_avoids_its_neighbours_angle() -> None:
    box = (slice(0, 1), slice(0, 1))
    wall = _Part(box, 100.0, 0.5, 0, 45.0, "hatch")
    glass = _Part(box, 10.0, 0.5, 1, None, "hatch")
    assign_angles([wall, glass], [{1}, {0}])
    assert glass.angle is not None
    assert _gap(glass.angle, 45.0) == pytest.approx(90.0)


def test_hatch_in_mask_respects_mask_and_threshold() -> None:
    mask = np.zeros((40, 40), dtype=bool)
    mask[10:30, 10:30] = True
    darkness = np.full((40, 40), 0.5)
    lines = hatch_in_mask(mask, darkness, 0.4, 0.0, 4.0)
    assert lines
    for line in lines:
        assert line[:, 0].min() >= 9.5 and line[:, 0].max() <= 30.5
        assert abs(line[0, 1] - line[1, 1]) < 1e-9  # horizontal
    assert hatch_in_mask(mask, darkness, 0.6, 0.0, 4.0) == []


def test_scribble_stays_in_its_mask_with_about_the_asked_ink() -> None:
    mask = np.zeros((100, 100), dtype=bool)
    mask[20:80, 20:80] = True
    darkness = np.full((100, 100), 0.6)
    ink = 600.0
    strokes = scribble_in_mask(mask, darkness, ink, np.random.default_rng(1))
    assert strokes
    total = sum(float(np.hypot(*np.diff(s, axis=0).T).sum()) for s in strokes)
    assert 0.7 * ink <= total <= 1.05 * ink
    for stroke in strokes:
        assert stroke[:, 0].min() >= 18 and stroke[:, 0].max() <= 82
        assert stroke[:, 1].min() >= 18 and stroke[:, 1].max() <= 82


def test_convert_resolves_colour_auto_from_the_source_photo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PENPATH_CACHE_DIR", str(tmp_path / "cache"))
    photo = tmp_path / "two.png"
    image = Image.new("RGB", (200, 150), (200, 60, 60))
    ImageDraw.Draw(image).rectangle((100, 0, 199, 149), fill=(60, 60, 200))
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
            "regions",
            "-s",
            "seed=1",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Colour photo for segmentation:" in result.output
    assert list((tmp_path / "cache" / "colour").glob("*.png"))
    assert output.exists()
