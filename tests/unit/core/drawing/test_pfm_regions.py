"""Tests for the Regions PFM (each part with its own line direction and treatment)."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from click.testing import CliRunner
from numpy.typing import NDArray
from PIL import Image, ImageDraw
from pydantic import ValidationError
from shapely import LineString

from penpath.cli.main import main
from penpath.core.drawing.pfm_regions import (
    PALETTE_ANGLE_STEP_DEG,
    RegionsSettings,
    _apply_treatments,
    _course_angle,
    _covered,
    _describe_parts,
    _draw_treatment,
    _hatch_paths,
    _parse_treatment_spec,
    _Part,
    _scribble_to_area,
    _target_area,
    _treatment_kind,
    _treatment_spec,
    _turn_for_pen,
    assign_angles,
    hatch_in_mask,
    load_colour,
    peak_direction,
    regions_strokes,
    scribble_in_mask,
    segment,
    with_angle_offset,
)
from penpath.core.drawing.registry import get_pfm, list_pfms

PX_PER_MM = 5.0
PEN = 0.3
_GRID_FOR_TESTS = 5.0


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


def _course_wall() -> tuple[NDArray[np.float64], NDArray[np.intp]]:
    """Noisy grey with a lower part banded by courses and cut by pilasters (#276).

    The courses every 12 grid pixels and four darker vertical pilasters vote
    in the lower part's orientation histogram; the noise (the same in both
    parts) flattens both histograms, leaving the lower part's horizontal
    peak clear but below ``direction`` (measured 177.5 degrees at 1.67x).
    """
    rng = np.random.default_rng(7)
    grey = 0.85 + rng.uniform(-0.18, 0.18, (400, 500))
    lower = 0.75 + rng.uniform(-0.18, 0.18, (200, 500))
    rows = (np.arange(200) % 12) < 2
    lower[rows] -= 0.12
    for x in np.linspace(60, 460, 4).astype(int):
        lower[:, x : x + 8] -= 0.22
    grey[200:] = lower
    parts = np.zeros((400, 500), dtype=np.intp)
    parts[200:] = 1
    return np.clip(grey, 0.0, 1.0), parts


def test_large_flat_part_keeps_its_horizontal_courses() -> None:
    """A wall-like part keeps its weak horizontal peak instead of falling back (#276)."""
    grey, parts = _course_wall()
    described = _describe_parts(grey, 1.0 - grey, (parts, parts), RegionsSettings(colour=""))
    assert described[1].kind == "hatch"
    assert described[1].angle is not None
    assert _gap(described[1].angle, 0.0) < 10.0
    # The upper part's peak is weaker still (1.17x): it keeps falling back.
    assert described[0].angle is None


def test_course_angle_guards() -> None:
    """Only a large, flat, low-texture hatch part keeps a horizontal peak (#276)."""
    settings = RegionsSettings(colour="")
    assert _course_angle(10.0, 1.7, 600.0, 0.02, 1.0, "hatch", settings) == 10.0
    assert _course_angle(172.5, 1.7, 600.0, 0.02, 1.0, "hatch", settings) == 172.5
    assert _course_angle(10.0, 1.7, 499.0, 0.02, 1.0, "hatch", settings) is None
    assert _course_angle(10.0, 1.4, 600.0, 0.02, 1.0, "hatch", settings) is None
    assert _course_angle(10.0, 1.7, 600.0, 0.02, 1.9, "hatch", settings) is None
    assert _course_angle(10.0, 1.7, 600.0, 0.011, 1.0, "hatch", settings) is None
    assert _course_angle(10.0, 1.7, 600.0, 0.02, 1.0, "scribble", settings) is None
    assert _course_angle(45.0, 1.7, 600.0, 0.02, 1.0, "hatch", settings) is None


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


def test_calm_neighbours_share_one_angle() -> None:
    """Touching calm parts take one angle, not the farthest candidate (#277)."""
    box = (slice(0, 1), slice(0, 1))
    left = _Part(box, 100.0, 0.5, 0, None, "hatch", 0.002, smooth_group=0)
    right = _Part(box, 90.0, 0.48, 1, 30.0, "hatch", 0.004, smooth_group=0)
    assign_angles([left, right], [{1}, {0}])
    assert left.angle == pytest.approx(30.0)
    assert right.angle == pytest.approx(30.0)


def test_calm_parts_are_not_turned_apart() -> None:
    """The look-alike turn pass leaves calm parts alone (#277)."""
    box = (slice(0, 1), slice(0, 1))
    calm = _Part(box, 10.0, 0.5, 1, 35.0, "hatch", 0.002, smooth_group=0)
    wall = _Part(box, 100.0, 0.5, 0, 30.0, "hatch", 0.05)
    assign_angles([wall, calm], [{1}, {0}])
    assert calm.angle == pytest.approx(35.0)


def test_free_part_between_calm_neighbours_takes_their_angle() -> None:
    """A free part flanked by calm parts of similar tone joins their direction."""
    box = (slice(0, 1), slice(0, 1))
    calm = _Part(box, 100.0, 0.5, 0, 60.0, "hatch", 0.002, smooth_group=0)
    middle = _Part(box, 50.0, 0.52, 0, None, "hatch", 0.02)
    assign_angles([calm, middle], [{1}, {0}])
    assert middle.angle == pytest.approx(60.0)


def test_smooth_zero_keeps_the_farthest_candidate() -> None:
    """With ``smooth=0`` no part is calm, so free parts avoid neighbours (#277)."""
    box = (slice(0, 1), slice(0, 1))
    wall = _Part(box, 100.0, 0.5, 0, 45.0, "hatch", 0.0001)
    glass = _Part(box, 10.0, 0.5, 1, None, "hatch", 0.0001)
    assign_angles([wall, glass], [{1}, {0}])
    assert _gap(glass.angle, 45.0) == pytest.approx(90.0)  # type: ignore[arg-type]


def test_calm_group_uses_element_peak_when_no_member_is_clear() -> None:
    """A calm group with no clear member takes its element's peak angle."""
    box = (slice(0, 1), slice(0, 1))
    first = _Part(box, 100.0, 0.5, 0, None, "hatch", 0.002, 72.5, smooth_group=0)
    second = _Part(box, 50.0, 0.5, 1, None, "hatch", 0.003, 10.0, smooth_group=0)
    assign_angles([first, second], [{1}, {0}])
    assert first.angle == pytest.approx(72.5)
    assert second.angle == pytest.approx(72.5)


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


def _rect_image() -> Image.Image:
    """One mid-dark rectangle: a single hatch part at a known tone."""
    image = Image.new("L", (300, 300), 255)
    ImageDraw.Draw(image).rectangle((40, 40, 259, 259), fill=90)
    return image


def _ink_mask(strokes: list[LineString], size: tuple[int, int]) -> NDArray[np.bool_]:
    """Rasterise strokes at a 2 px pen width into a boolean ink mask."""
    canvas = Image.new("L", size, 0)
    draw = ImageDraw.Draw(canvas)
    for stroke in strokes:
        if len(stroke.coords) >= 2:
            draw.line(list(stroke.coords), fill=255, width=2)
    return np.asarray(canvas) > 0


def _chance_ratio(first: NDArray[np.bool_], second: NDArray[np.bool_]) -> float:
    """Observed shared ink over what independent drawing would give, in-image."""
    observed = float(np.logical_and(first, second).sum())
    expected = float(first.sum()) * float(second.sum()) / first.size
    return observed / expected if expected > 0 else 0.0


def test_angle_offset_step_matches_hatch() -> None:
    assert PALETTE_ANGLE_STEP_DEG == 30.0


def test_with_angle_offset_rotates_without_mutating() -> None:
    settings = RegionsSettings(colour="", seed=3)
    rotated = with_angle_offset(settings, 30.0, 0.25)
    assert rotated.angle_offset == pytest.approx(30.0)
    assert rotated.phase == pytest.approx(0.25)
    assert settings.angle_offset == 0.0
    assert settings.phase == 0.0
    assert rotated.spacing == settings.spacing
    assert rotated.levels == settings.levels


def test_with_angle_offset_wraps_modulo_180_and_phase() -> None:
    settings = RegionsSettings(colour="", seed=3)
    assert with_angle_offset(settings, 180.0).angle_offset == pytest.approx(0.0)
    assert with_angle_offset(settings, 390.0).angle_offset == pytest.approx(30.0)
    assert with_angle_offset(settings, 0.0, 1.25).phase == pytest.approx(0.25)


def test_angle_offset_zero_draws_the_same_strokes() -> None:
    image = _rect_image()
    base = RegionsSettings(colour="", seed=3, lines=False)
    same = [s.wkt for s in _draw(image, seed=3)]
    assert same == [s.wkt for s in _draw(image, seed=3)]
    assert [
        s.wkt for s in regions_strokes(image, with_angle_offset(base, 0.0), PX_PER_MM, PEN)
    ] == same


def test_angle_offset_rotates_hatch_lines() -> None:
    """A 30-degree offset turns every long stroke by about 30 degrees."""
    image = _rect_image()
    base = _draw(image)
    rotated = regions_strokes(
        image,
        with_angle_offset(RegionsSettings(colour="", seed=3, lines=False), 30.0),
        PX_PER_MM,
        PEN,
    )
    base_angles = [_angle(s) for s in base if s.length > 20.0]
    rotated_angles = [_angle(s) for s in rotated if s.length > 20.0]
    assert base_angles and rotated_angles

    # The dominant direction of the rotated drawing sits ~30 degrees away.
    def dominant(angles: list[float]) -> float:
        hist = np.bincount((np.asarray(angles) * 2).astype(int) % 360, minlength=360)
        return float(hist.argmax()) / 2.0

    assert _gap(dominant(rotated_angles), (dominant(base_angles) + 30.0) % 180.0) < 5.0


def test_same_angle_pens_interleave_instead_of_overlapping() -> None:
    """Pens 180 degrees apart share an angle; a quarter phase separates them.

    Measured on the same image: identical settings overlap far above chance
    (they are the same tracks), while the interleaved pair is at chance.
    """
    image = _rect_image()
    base = RegionsSettings(colour="", seed=3, lines=False)
    first = _ink_mask(regions_strokes(image, base, PX_PER_MM, PEN), image.size)
    identical = _ink_mask(regions_strokes(image, base, PX_PER_MM, PEN), image.size)
    interleaved = _ink_mask(
        regions_strokes(image, with_angle_offset(base, 180.0, 0.25), PX_PER_MM, PEN),
        image.size,
    )
    shifted = _ink_mask(
        regions_strokes(image, with_angle_offset(base, 30.0), PX_PER_MM, PEN),
        image.size,
    )
    assert _chance_ratio(first, identical) > 2.5
    assert _chance_ratio(first, interleaved) < 1.8
    assert _chance_ratio(first, shifted) < 2.2
    assert _chance_ratio(first, interleaved) < _chance_ratio(first, identical)


def _square_mask() -> tuple[np.ndarray, np.ndarray]:
    mask = np.zeros((100, 100), dtype=bool)
    mask[20:80, 20:80] = True
    return mask, np.full((100, 100), 0.6)


def test_scribble_to_area_covers_what_the_hatch_would() -> None:
    """A scribble must cover the pen-wide area its hatch replacement covers (#282).

    Matching line length alone left uniform mid-dark patches at only about
    75% of the hatch coverage.
    """
    mask, darkness = _square_mask()
    pen_px = PEN * _GRID_FOR_TESTS
    target = _target_area(mask, darkness, 0.0, RegionsSettings(), 6.0, pen_px)
    strokes = _scribble_to_area(mask, darkness, target, pen_px, np.random.default_rng(1))
    covered = int((_covered(mask.shape, strokes, pen_px) & mask).sum())
    assert target > 0.0
    assert 0.8 * target <= covered <= 1.15 * target


def test_scribble_to_area_overshoots_the_naive_length() -> None:
    """Loops waste ink, so matching the area needs more length than target/pen."""
    mask, darkness = _square_mask()
    pen_px = PEN * _GRID_FOR_TESTS
    target = _target_area(mask, darkness, 0.0, RegionsSettings(), 6.0, pen_px)
    strokes = _scribble_to_area(mask, darkness, target, pen_px, np.random.default_rng(1))
    total = sum(float(np.hypot(*np.diff(s, axis=0).T).sum()) for s in strokes)
    assert total > 1.1 * target / pen_px


def test_scribble_to_area_follows_per_pixel_tone() -> None:
    """A part half light, half dark gets its area from each pixel's own tone."""
    mask, _ = _square_mask()
    darkness = np.full((100, 100), 0.3)
    darkness[:, 50:] = 0.75
    pen_px = PEN * _GRID_FOR_TESTS
    target = _target_area(mask, darkness, 0.0, RegionsSettings(), 6.0, pen_px)
    strokes = _scribble_to_area(mask, darkness, target, pen_px, np.random.default_rng(2))
    covered = int((_covered(mask.shape, strokes, pen_px) & mask).sum())
    assert 0.8 * target <= covered <= 1.15 * target


def test_scribble_to_area_honours_the_pen_width() -> None:
    """Check the target area is pen-wide.

    A fatter pen's hatch covers more, and its scribble buys that area with
    (much) less length per covered pixel.
    """
    mask, darkness = _square_mask()
    thin = PEN * _GRID_FOR_TESTS
    fat = 2.0 * thin
    thin_target = _target_area(mask, darkness, 0.0, RegionsSettings(), 6.0, thin)
    fat_target = _target_area(mask, darkness, 0.0, RegionsSettings(), 6.0, fat)
    thin_strokes = _scribble_to_area(mask, darkness, thin_target, thin, np.random.default_rng(1))
    fat_strokes = _scribble_to_area(mask, darkness, fat_target, fat, np.random.default_rng(1))

    def length(paths: list[np.ndarray]) -> float:
        return sum(float(np.hypot(*np.diff(s, axis=0).T).sum()) for s in paths)

    assert fat_target > thin_target
    assert length(fat_strokes) / fat < 0.7 * length(thin_strokes) / thin


def test_target_area_is_zero_for_a_light_part() -> None:
    mask, _ = _square_mask()
    darkness = np.full((100, 100), 0.1)
    assert _target_area(mask, darkness, 0.0, RegionsSettings(), 6.0, PEN * _GRID_FOR_TESTS) == 0.0
    assert (
        _scribble_to_area(mask, darkness, 0.0, PEN * _GRID_FOR_TESTS, np.random.default_rng(1))
        == []
    )


def test_scribble_to_area_keeps_strokes_inside_the_mask() -> None:
    mask, darkness = _square_mask()
    pen_px = PEN * _GRID_FOR_TESTS
    target = _target_area(mask, darkness, 0.0, RegionsSettings(), 6.0, pen_px)
    for stroke in _scribble_to_area(mask, darkness, target, pen_px, np.random.default_rng(1)):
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


def test_smooth_setting_below_zero_is_rejected() -> None:
    with pytest.raises(ValidationError):
        RegionsSettings(smooth=-0.5)


def _soft_two_patch_image() -> Image.Image:
    """Two calm mid-grey patches meeting at a soft edge, no stripes (#277)."""
    image = Image.new("L", (300, 200), 150)
    draw = ImageDraw.Draw(image)
    draw.rectangle((150, 0, 299, 199), fill=165)
    # Soften the seam so neither side has a hard edge of its own.
    from PIL import ImageFilter

    return image.filter(ImageFilter.GaussianBlur(radius=3))


def test_soft_patches_share_a_direction_across_the_seam() -> None:
    """Calm areas hatch one way across their seam instead of patchily (#277)."""
    strokes = _draw(_soft_two_patch_image(), lines=False)
    on_seam = [
        s for s in strokes if s.length > 8.0 and 120 <= s.centroid.x <= 180 and s.centroid.y > 3.0
    ]
    assert on_seam
    angles = [_angle(s) for s in on_seam]
    # The dominant direction is consistent: most long strokes near the seam
    # run within 20 degrees of the median angle, not split across patches.
    median = float(np.median(angles))
    aligned = [a for a in angles if _gap(a, median) < 20.0]
    assert len(aligned) >= 0.7 * len(angles)


def _soft_gradient_image() -> Image.Image:
    """A smooth left-to-right gradient with no texture or hard edges (#277)."""
    width, height = 400, 200
    values = np.tile(np.linspace(90, 180, width), (height, 1)).astype(np.uint8)
    return Image.fromarray(values)


def test_soft_gradient_stays_calm_in_one_direction() -> None:
    """A smooth gradient hatches one way, not in per-band directions (#277)."""
    strokes = [s for s in _draw(_soft_gradient_image(), lines=False) if s.length > 8.0]
    assert strokes
    angles = [_angle(s) for s in strokes]
    median = float(np.median(angles))
    aligned = [a for a in angles if _gap(a, median) < 20.0]
    assert len(aligned) >= 0.7 * len(angles)


def test_convert_regions_smooth_photo_end_to_end(tmp_path: Path) -> None:
    """End to end: a soft photo converts with ``--pfm regions`` (#277)."""
    photo = tmp_path / "soft.png"
    values = np.tile(np.linspace(90, 180, 300), (200, 1)).astype(np.uint8)
    Image.fromarray(values).save(photo)
    output = tmp_path / "soft.svg"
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
    assert output.exists()
    assert output.read_text().count("<path") > 0


def _soft_two_patch() -> Image.Image:
    """Two calm mid-grey patches meeting at a soft edge (#279 treatments)."""
    from PIL import ImageFilter

    image = Image.new("L", (300, 200), 150)
    ImageDraw.Draw(image).rectangle((150, 0, 299, 199), fill=165)
    return image.filter(ImageFilter.GaussianBlur(radius=3))


def test_treatments_smooth_stipple_replaces_calm_hatching_with_dots() -> None:
    """``smooth=stipple`` dots calm parts instead of their long hatch lines."""
    base = _draw(_soft_two_patch())
    treated = _draw(_soft_two_patch(), treatments={"smooth": "stipple"})
    assert treated
    # The built-in hatch draws long lines; stipple draws only short dots.
    assert max(s.length for s in base) > 20.0
    assert max(s.length for s in treated) < 10.0
    assert all(s.length < 10.0 for s in treated)


def test_treatments_hatch_flow_hatch_draws_curved_lines() -> None:
    """``hatch=flow_hatch`` replaces the straight hatch with curved lines."""
    base = _draw(_soft_two_patch())
    treated = _draw(_soft_two_patch(), treatments={"hatch": "flow_hatch"})
    assert treated
    assert len(treated) == len(base) or treated != base
    # Flow lines are curved: some strokes have more than two points.
    assert any(len(s.coords) > 2 for s in treated)


def test_treatments_are_clipped_at_the_part_border() -> None:
    """Treatment strokes never cross into a part of another kind (#279)."""
    # Left: busy noisy texture; right: smooth gradient. Stipple the smooth
    # side only; no dot may lie on the busy side's far edge beyond the seam.
    arr = np.full((200, 400), 180, dtype=np.uint8)
    rng = np.random.default_rng(0)
    arr[:, :200] = rng.integers(40, 200, size=(200, 200), dtype=np.uint8)
    arr[:, 200:] = np.tile(np.linspace(90, 180, 200, dtype=np.uint8), (200, 1))
    image = Image.fromarray(arr)
    treated = _draw(image, treatments={"smooth": "stipple"})
    dots = [s for s in treated if s.length < 10.0]
    assert dots
    # Dots centre on the smooth (right) side; allow the seam tolerance.
    assert sum(1 for s in dots if s.centroid.x > 210) > sum(1 for s in dots if s.centroid.x < 190)


def test_treatments_unknown_kind_is_rejected() -> None:
    with pytest.raises(ValidationError, match="treatments kind"):
        RegionsSettings(treatments={"nope": "stipple"})


def test_treatments_regions_is_refused() -> None:
    with pytest.raises(ValidationError, match="regions itself"):
        RegionsSettings(treatments={"hatch": "regions"})


def test_treatments_unknown_pfm_is_a_clear_error() -> None:
    with pytest.raises(ValueError, match="unknown PFM"):
        _draw(_soft_two_patch(), treatments={"smooth": "nope"})


def test_treatments_unknown_setting_is_a_clear_error() -> None:
    with pytest.raises(ValueError, match="unknown setting"):
        _draw(_soft_two_patch(), treatments={"smooth": "stipple@nosuch=1"})


def test_treatments_relief_needs_a_depth_map() -> None:
    with pytest.raises(ValueError, match="depth map"):
        _draw(_soft_two_patch(), treatments={"hatch": "relief"})


def test_treatments_preset_and_overrides() -> None:
    """``PFM:PRESET@key=value`` resolves and the override takes effect."""
    treated = _draw(
        _soft_two_patch(),
        treatments={"smooth": "stipple@dot_density=0.5"},
    )
    fewer = _draw(
        _soft_two_patch(),
        treatments={"smooth": "stipple@dot_density=2"},
    )
    assert treated and fewer
    assert len(fewer) > len(treated)


def test_convert_regions_treatments_end_to_end(tmp_path: Path) -> None:
    """End to end: ``-s treatments=...`` converts through the CLI (#279)."""
    photo = tmp_path / "soft.png"
    values = np.tile(np.linspace(90, 180, 300), (200, 1)).astype(np.uint8)
    Image.fromarray(values).save(photo)
    output = tmp_path / "treated.svg"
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
            "-s",
            "treatments=busy=flow_hatch,smooth=stipple",
        ],
    )
    assert result.exit_code == 0, result.output
    assert output.exists()
    assert output.read_text().count("<path") > 0


def test_convert_regions_treatments_bad_kind_exits_2(tmp_path: Path) -> None:
    photo = tmp_path / "soft.png"
    values = np.tile(np.linspace(90, 180, 300), (200, 1)).astype(np.uint8)
    Image.fromarray(values).save(photo)
    result = CliRunner().invoke(
        main,
        [
            "convert",
            str(photo),
            "-o",
            str(tmp_path / "x.svg"),
            "--no-vpype",
            "--pfm",
            "regions",
            "-s",
            "treatments=nope=stipple",
        ],
    )
    assert result.exit_code == 2
    assert "treatments" in result.output


def test_calm_parts_hatch_on_picture_wide_tracks() -> None:
    """Touching calm parts draw on the same tracks even when their boxes differ.

    ``hatch_in_mask`` works in each part's box, so the shared phase has to be
    measured from the picture's origin (#277); here the two boxes start at
    different rows and columns.
    """
    spacing = 6.0
    settings = RegionsSettings(levels=(0.1, 0.5, 0.7, 0.9))
    dark = np.full((60, 60), 0.3)
    across: list[float] = []
    for row0, col0 in ((0, 0), (7, 31)):
        box = (slice(row0, row0 + 40), slice(col0, col0 + 25))
        part = _Part(box, 10.0, 0.3, 0, 30.0, "hatch", 0.001, smooth_group=0)
        mask = np.ones((40, 25), dtype=bool)
        for path in _hatch_paths(1 + row0, part, mask, dark[box], 30.0, settings, spacing):
            x, y = path[0][0] + col0, path[0][1] + row0
            theta = math.radians(30.0)
            across.append((-x * math.sin(theta) + y * math.cos(theta)) % spacing)
    assert across
    # Every line of both parts sits on the same track (mod spacing), within
    # the half-pixel sampling of the line ends.
    spread = [min(abs(a - across[0]), spacing - abs(a - across[0])) for a in across]
    assert max(spread) < 0.6


def test_ordinary_parts_keep_their_own_phase() -> None:
    """Parts that are not calm keep an index-based phase (look of #240 kept)."""
    settings = RegionsSettings(levels=(0.1, 0.5, 0.7, 0.9))
    box = (slice(0, 30), slice(0, 30))
    part = _Part(box, 10.0, 0.3, 0, 0.0, "hatch", 0.05)
    mask = np.ones((30, 30), dtype=bool)
    dark = np.full((30, 30), 0.3)
    first = _hatch_paths(1, part, mask, dark, 0.0, settings, 6.0)
    second = _hatch_paths(2, part, mask, dark, 0.0, settings, 6.0)
    assert first[0][0][1] % 6.0 != pytest.approx(second[0][0][1] % 6.0)


def test_treatment_lines_are_clipped_in_grid_coordinates() -> None:
    """Line treatments fill their whole part when the image is coarser than the grid.

    The style draws in working-image pixels and the part mask is on the finer
    regions grid; clipping without scaling kept only a shifted sliver.
    """
    px_per_mm = 2.5
    image = Image.new("L", (250, 150), 255)
    ImageDraw.Draw(image).rectangle((125, 0, 249, 149), fill=110)
    scale = _GRID_FOR_TESTS / px_per_mm
    height, width = round(150 * scale), round(250 * scale)
    parts = np.zeros((height, width), dtype=np.intp)
    parts[:, width // 2 :] = 1
    full = (slice(0, height), slice(0, width))
    described = [
        _Part(full, 1.0, 0.0, 0, 0.0, "blank"),
        _Part(full, 1.0, 0.5, 1, 0.0, "hatch"),
    ]
    settings = RegionsSettings(colour="", seed=1, treatments={"hatch": "hatch"})
    kept = _apply_treatments(image, settings, parts, described, px_per_mm, PEN, scale)
    assert kept
    xs = np.concatenate([path[:, 0] for path in kept])
    # Everything lies in the treated right half, and it is covered edge to edge.
    assert xs.min() >= width / 2 - 1.0
    assert xs.min() < width / 2 + 0.1 * width
    assert xs.max() > width - 0.1 * width


def test_scribble_and_busy_name_the_same_treatment() -> None:
    """``scribble=`` and ``busy=`` both treat scribbled parts."""
    scribbled = _Part((slice(0, 1), slice(0, 1)), 1.0, 0.5, 0, None, "scribble")
    kind = _treatment_kind(scribbled)
    for key in ("scribble", "busy"):
        settings = RegionsSettings(treatments={key: "flow_hatch"})
        assert _treatment_spec(settings, kind) == "flow_hatch"


def test_busy_and_scribble_together_are_rejected() -> None:
    with pytest.raises(ValidationError, match="same kind"):
        RegionsSettings(treatments={"busy": "flow_hatch", "scribble": "stipple"})


def test_treatment_overrides_are_separated_by_at() -> None:
    """``@`` separates several overrides; commas still work outside the CLI."""
    style, overrides = _parse_treatment_spec("stipple:fine@dot_density=2@seed=3")
    assert style == "stipple:fine"
    assert overrides == {"dot_density": "2", "seed": "3"}
    assert _parse_treatment_spec("stipple@dot_density=2,seed=3")[1] == overrides


def test_convert_regions_treatment_with_two_overrides(tmp_path: Path) -> None:
    """End to end: a treatment with two ``@`` settings next to another treatment."""
    photo = tmp_path / "soft.png"
    values = np.tile(np.linspace(90, 180, 300), (200, 1)).astype(np.uint8)
    Image.fromarray(values).save(photo)
    output = tmp_path / "treated.svg"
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
            "treatments=busy=flow_hatch,smooth=stipple@dot_density=2@seed=3",
        ],
    )
    assert result.exit_code == 0, result.output
    assert output.read_text().count("<path") > 0


def test_comma_overrides_on_the_cli_explain_the_at_separator(tmp_path: Path) -> None:
    """A comma inside a style's overrides gives a hint to use ``@``."""
    photo = tmp_path / "soft.png"
    Image.new("L", (60, 40), 150).save(photo)
    result = CliRunner().invoke(
        main,
        [
            "convert",
            str(photo),
            "-o",
            str(tmp_path / "x.svg"),
            "--no-vpype",
            "--pfm",
            "regions",
            "-s",
            "treatments=smooth=stipple@dot_density=2,seed=3",
        ],
    )
    assert result.exit_code == 2
    assert "separate them with '@'" in result.output


def _treatment_raster(lines: list[LineString], size: tuple[int, int]) -> NDArray[np.bool_]:
    canvas = Image.new("1", size, 0)
    draw = ImageDraw.Draw(canvas)
    for line in lines:
        draw.line([tuple(point) for point in line.coords], fill=1, width=1)
    return np.asarray(canvas, dtype=bool)


@pytest.mark.parametrize("spec", ["flow_hatch", "hatch", "stipple"])
def test_treatment_styles_differ_per_palette_pen(spec: str) -> None:
    """Each palette pen's treatment draws its own tracks, not the first pen's (#290)."""
    image = Image.fromarray(np.tile(np.linspace(60, 200, 200), (150, 1)).astype(np.uint8))
    first = with_angle_offset(RegionsSettings(colour="", seed=4), 0.0)
    second = with_angle_offset(RegionsSettings(colour="", seed=4), PALETTE_ANGLE_STEP_DEG, 1 / 24)
    drawn = [
        _treatment_raster(_draw_treatment(spec, image, PX_PER_MM, PEN, pen), image.size)
        for pen in (first, first, second)
    ]
    assert drawn[0].any()
    assert (drawn[0] == drawn[1]).all()  # deterministic for one pen
    # Without the per-pen turn the second pen drew exactly the first pen's
    # strokes (shared 1.0). flow_hatch keeps most (~0.6): its lines follow the
    # image's shape, which does not turn; hatch ~0.4, stipple ~0.1.
    shared = (drawn[0] & drawn[2]).sum() / drawn[0].sum()
    assert shared < 0.8


def test_turn_for_pen_leaves_a_single_pen_alone() -> None:
    from penpath.core.drawing.pfm_hatch import HatchSettings

    settings = HatchSettings(seed=5)
    assert _turn_for_pen(settings, 0.0, 0.0) is settings


def test_turn_for_pen_turns_hatch_and_salts_the_seed() -> None:
    from penpath.core.drawing.pfm_flow_hatch import FlowHatchSettings
    from penpath.core.drawing.pfm_hatch import HatchSettings

    hatch = HatchSettings(seed=5)
    turned = _turn_for_pen(hatch, 30.0, 0.0)
    assert isinstance(turned, HatchSettings)
    assert turned.angles == tuple((a + 30.0) % 180.0 for a in hatch.angles)
    assert turned.seed != hatch.seed
    flow = FlowHatchSettings(seed=None)
    assert _turn_for_pen(flow, 30.0, 0.0).seed is None


# --- depth as a cue (#281) ---------------------------------------------------


def _disc_depth(tmp_path: Path, size: tuple[int, int]) -> str:
    """A near disc in the middle of a flat far background, saved as a depth map."""
    width, height = size
    ys, xs = np.mgrid[0:height, 0:width]
    near = np.hypot(xs - width / 2.0, ys - height / 2.0) < 0.3 * min(size)
    path = tmp_path / "depth.png"
    Image.fromarray(np.where(near, 230, 20).astype(np.uint8)).save(path)
    return str(path)


def test_depth_settings_are_checked() -> None:
    with pytest.raises(ValidationError):
        RegionsSettings(depth_merge=0.0)
    with pytest.raises(ValidationError):
        RegionsSettings(depth_weight=11.0)


def test_depth_auto_needs_convert() -> None:
    from penpath.core.image.depth import DepthMapError

    with pytest.raises(DepthMapError, match="auto"):
        _draw(_soft_gradient_image(), depth="auto")


def test_parts_at_different_depths_are_different_elements() -> None:
    rgb = np.full((60, 80, 3), 0.5)
    depth = np.zeros((60, 80))
    depth[:, 40:] = 1.0
    settings = RegionsSettings(colour="", part_size=1.0)
    flat_elements, _ = segment(rgb, settings)
    assert len(np.unique(flat_elements)) == 1
    elements, parts = segment(rgb, settings, depth)
    assert len(np.unique(elements)) == 2
    assert elements[:, :35].max() != elements[:, 45:].min()
    for label in np.unique(parts):  # no part straddles the depth step
        assert np.ptp(depth[parts == label]) == 0.0


def test_calm_groups_at_different_depths_are_turned_apart() -> None:
    box = (slice(0, 1), slice(0, 1))
    far = _Part(box, 100.0, 0.5, 0, 45.0, "hatch", 0.002, smooth_group=0, depth=0.0)
    near = _Part(box, 40.0, 0.5, 1, 45.0, "hatch", 0.002, smooth_group=1, depth=0.8)
    assign_angles([far, near], [{1}, {0}], depth_merge=0.15)
    assert far.angle == pytest.approx(45.0)
    assert near.angle == pytest.approx(90.0)
    same = _Part(box, 40.0, 0.5, 1, 45.0, "hatch", 0.002, smooth_group=1, depth=0.05)
    far.angle = 45.0
    assign_angles([far, same], [{1}, {0}], depth_merge=0.15)
    assert same.angle == pytest.approx(45.0)


def test_a_near_subject_on_a_same_tone_background_gets_its_own_direction(
    tmp_path: Path,
) -> None:
    """A calm picture of one tone: with a depth map the near disc is hatched differently."""
    image = _soft_gradient_image()
    depth = _disc_depth(tmp_path, image.size)
    centre = np.array(image.size) / 2.0

    def angles(strokes: list[LineString]) -> tuple[float, float]:
        inside, outside = [], []
        for stroke in strokes:
            if stroke.length < 8.0:
                continue
            distance = float(np.hypot(*(np.asarray(stroke.centroid.coords[0]) - centre)))
            if distance < 0.2 * min(image.size):
                inside.append(_angle(stroke))
            elif distance > 0.45 * min(image.size):
                outside.append(_angle(stroke))
        assert inside
        assert outside
        return float(np.median(inside)), float(np.median(outside))

    plain_in, plain_out = angles(_draw(image))
    assert _gap(plain_in, plain_out) < 20.0
    deep_in, deep_out = angles(_draw(image, depth=depth))
    assert _gap(deep_in, deep_out) >= 30.0
