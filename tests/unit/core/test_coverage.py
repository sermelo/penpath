"""Tests for the real ink coverage cap (penpath.core.coverage)."""

from __future__ import annotations

import itertools
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image
from shapely import LineString

from penpath.cli.main import main
from penpath.core.coverage import (
    CALIBRATION_MIN_PX,
    CALIBRATION_PATCH_MM,
    calibrate_darkness_scale,
    calibration_pixels_per_mm,
    cap_coverage,
    coverage_map,
    measure_coverage,
    scale_darkness,
    tone_feedback,
)

PPM = 4.0
PEN = 0.5


def _parallel(spacing_px: float, size: int = 160) -> list[LineString]:
    """Horizontal lines ``spacing_px`` apart across a ``size`` square."""
    return [
        LineString([(0.0, y), (size - 1.0, y)]) for y in np.arange(0.0, size, spacing_px).tolist()
    ]


def test_measure_coverage_matches_pen_over_spacing() -> None:
    # 0.5 mm pen every 1 mm (4 px): half the paper is ink.
    coverage = measure_coverage(_parallel(4.0), (160, 160), PPM, PEN)
    assert coverage == pytest.approx(0.5, abs=0.06)


def test_scale_darkness() -> None:
    image = Image.new("L", (4, 4), 0)
    assert np.asarray(scale_darkness(image, 0.5)).max() == 128
    assert np.asarray(scale_darkness(Image.new("L", (2, 2), 255), 0.3)).min() == 255


def _hatch_like(image: Image.Image) -> list[LineString]:
    """Lines whose spacing follows the patch's darkness (coverage ~ darkness)."""
    darkness = 1.0 - float(np.asarray(image).mean()) / 255.0
    if darkness <= 0.01:
        return []
    spacing_px = PEN * PPM / darkness
    return _parallel(spacing_px, image.width)


def test_calibration_finds_scale_for_the_cap() -> None:
    scale = calibrate_darkness_scale(_hatch_like, 0.6, PPM, PEN)
    assert scale == pytest.approx(0.6, abs=0.05)


def test_calibration_keeps_light_algorithms() -> None:
    assert (
        calibrate_darkness_scale(lambda image: _parallel(20.0, image.width), 0.8, PPM, PEN) == 1.0
    )
    assert calibrate_darkness_scale(_hatch_like, 1.0, PPM, PEN) == 1.0


def test_cap_coverage_thins_overfull_areas() -> None:
    lines = _parallel(2.0)  # 0.5 mm pen every 0.5 mm: solid
    assert measure_coverage(lines, (160, 160), PPM, PEN) > 0.9
    capped = cap_coverage(lines, (160, 160), PPM, PEN, 0.6)
    assert measure_coverage(capped, (160, 160), PPM, PEN) <= 0.66


def test_cap_coverage_cuts_a_single_long_stroke() -> None:
    zigzag = LineString(
        [(x, 0.0 if i % 2 else 159.0) for i, x in enumerate(np.arange(0, 160, 2.0))]
    )
    capped = cap_coverage([zigzag], (160, 160), PPM, PEN, 0.6)
    assert capped, "the stroke is thinned, not deleted"
    assert measure_coverage(capped, (160, 160), PPM, PEN) <= 0.7


def test_cap_coverage_leaves_light_drawings_alone() -> None:
    lines = _parallel(16.0)
    assert cap_coverage(lines, (160, 160), PPM, PEN, 0.8) == lines
    assert cap_coverage(lines, (160, 160), PPM, PEN, 1.0) is lines


def test_convert_caps_black(tmp_path: Path) -> None:
    source = tmp_path / "black.png"
    Image.new("RGB", (120, 120), "black").save(source)
    outputs = {}
    for cap in ("1.0", "0.6"):
        output = tmp_path / f"{cap}.svg"
        result = CliRunner().invoke(
            main,
            [
                "convert",
                str(source),
                "-o",
                str(output),
                "--no-vpype",
                "--no-background",
                "--pen",
                "0.5",
                "--pfm",
                "hatch",
                "--max-coverage",
                cap,
            ],
        )
        assert result.exit_code == 0, result.output
        outputs[cap] = output.read_text()
    assert len(outputs["0.6"]) < len(outputs["1.0"])


def _tone_drawer(ink_factor: float):  # type: ignore[no-untyped-def]
    """A drawing algorithm whose lines give ``ink_factor`` times the wanted ink."""

    def draw(image: Image.Image) -> list[LineString]:
        darkness = 1.0 - float(np.asarray(image.convert("L"), dtype=np.float64).mean()) / 255.0
        coverage = min(0.95, ink_factor * darkness)
        if coverage <= 0.0:
            return []
        return _parallel(PEN * PPM / coverage, size=image.width)

    return draw


def _ink(lines: list[LineString]) -> float:
    return measure_coverage(lines, (160, 160), PPM, PEN, margin_mm=5.0)


def test_tone_feedback_zero_passes_changes_nothing() -> None:
    grey = Image.new("L", (160, 160), 140)
    assert np.array_equal(
        np.asarray(tone_feedback(grey, _tone_drawer(2.0), PPM, PEN, passes=0)), np.asarray(grey)
    )


@pytest.mark.parametrize("ink_factor", [1.6, 0.6])
def test_tone_feedback_brings_ink_to_the_wanted_tone(ink_factor: float) -> None:
    grey = Image.new("L", (160, 160), 150)  # darkness 0.41
    wanted = 1.0 - 150 / 255
    draw = _tone_drawer(ink_factor)
    before = _ink(draw(grey))
    corrected = tone_feedback(grey, draw, PPM, PEN, passes=1)
    after = _ink(draw(corrected))
    assert abs(after - wanted) < 0.5 * abs(before - wanted)
    lighter = ink_factor > 1.0
    corrected_darkness = 1.0 - float(np.asarray(corrected, dtype=np.float64).mean()) / 255.0
    assert (corrected_darkness < wanted) == lighter


def test_tone_feedback_limits_the_correction() -> None:
    grey = Image.new("L", (160, 160), 200)
    corrected = tone_feedback(grey, lambda image: [], PPM, PEN, passes=1)  # draws nothing
    darkness = 1.0 - np.asarray(corrected, dtype=np.float64) / 255.0
    assert darkness.max() <= 2.0 * (1.0 - 200 / 255) + 0.01  # at most doubled


def test_convert_tone_feedback_flag(tmp_path: Path) -> None:
    source = tmp_path / "grey.png"
    Image.new("L", (80, 60), 120).save(source)
    output = tmp_path / "out.svg"
    base = ["convert", str(source), "-o", str(output), "--no-vpype", "--pfm", "hatch"]
    result = CliRunner().invoke(main, [*base, "--tone-feedback", "1"])
    assert result.exit_code == 0, result.output
    assert output.exists()
    bad = CliRunner().invoke(main, [*base, "--tone-feedback", "4"])
    assert bad.exit_code == 2


def test_tone_feedback_aims_at_the_target_tone() -> None:
    # Start from a light image, aim at a darker target: the ink moves towards
    # the target, not towards the starting tone.
    start = Image.new("L", (160, 160), 200)
    target = Image.new("L", (160, 160), 140)
    draw = _tone_drawer(1.0)
    corrected = tone_feedback(start, draw, PPM, PEN, passes=1, target=target)
    wanted = 1.0 - 140 / 255
    assert abs(_ink(draw(corrected)) - wanted) < 0.5 * abs(_ink(draw(start)) - wanted)


def test_tone_feedback_target_must_match_size() -> None:
    with pytest.raises(ValueError, match="same size"):
        tone_feedback(
            Image.new("L", (160, 160), 200),
            _tone_drawer(1.0),
            PPM,
            PEN,
            target=Image.new("L", (80, 80), 140),
        )


def test_calibrated_feedback_keeps_the_real_mid_tone() -> None:
    # A drawer that would put too much ink on black is calibrated lighter;
    # feedback then aims at the real tone, so a mid grey keeps its darkness.
    from penpath.core.convert import _draw_capped

    grey = Image.new("L", (160, 160), 150)
    draw = _tone_drawer(1.0)
    plain = _ink(_draw_capped(grey, draw, 0.6, PPM, PEN, calibrate=True))
    fed = _ink(_draw_capped(grey, draw, 0.6, PPM, PEN, calibrate=True, feedback_passes=1))
    wanted = 1.0 - 150 / 255
    assert plain < wanted - 0.1  # the calibration alone lightens the mid tone
    assert abs(fed - wanted) < 0.05


def _stepped_drawer(image: Image.Image) -> list[LineString]:
    """Like Hatch: each 20 px column band gets 0, 0.5 or 0.8 ink by its tone."""
    darkness = 1.0 - np.asarray(image.convert("L"), dtype=np.float64) / 255.0
    lines: list[LineString] = []
    height, width = darkness.shape
    for left in range(0, width, 20):
        tone = float(darkness[:, left : left + 20].mean())
        level = 0.0 if tone < 0.3 else 0.5 if tone < 0.6 else 0.8
        if level == 0.0:
            continue
        for x in np.arange(left, min(left + 20, width), PEN * PPM / level).tolist():
            lines.append(LineString([(x, 0.0), (x, height - 1.0)]))
    return lines


def _band_ink(lines: list[LineString]) -> list[float]:
    ink, scale = coverage_map(lines, (160, 160), PPM, PEN)
    step = round(20 * scale / PPM)
    return [float(ink[:, i * step : (i + 1) * step].mean()) for i in range(8)]


def test_tone_feedback_keeps_a_gradient_in_order() -> None:
    # Dark on the left, light on the right. A per-pixel correction pushes
    # bands near a step across it; the tone curve only rises, so the ink
    # still falls from left to right.
    ramp = np.tile(np.linspace(20.0, 235.0, 160), (160, 1)).astype(np.uint8)
    gradient = Image.fromarray(ramp)
    for passes in (1, 2, 3):
        corrected = tone_feedback(gradient, _stepped_drawer, PPM, PEN, passes=passes)
        bands = _band_ink(_stepped_drawer(corrected))
        assert all(b <= a + 0.01 for a, b in itertools.pairwise(bands)), bands


def test_calibration_scale_is_raised_for_tiny_pictures() -> None:
    """Under 16 px per 30 mm the patch is drawn at a raised scale (#401)."""
    raised = CALIBRATION_MIN_PX / CALIBRATION_PATCH_MM
    assert calibration_pixels_per_mm(0.05) == pytest.approx(raised)
    assert calibration_pixels_per_mm(raised) == pytest.approx(raised)
    assert calibration_pixels_per_mm(3.0) == 3.0


def test_tiny_pictures_calibrate_a_30_mm_patch_at_the_raised_scale() -> None:
    """A 1 px picture on 20 mm paper no longer draws a 320 mm patch (#401)."""
    from penpath.core.convert import _draw_capped

    drawn: list[tuple[float, int]] = []

    def draw_at(scale_ppm: float) -> Callable[[Image.Image], list[LineString]]:
        def draw(image: Image.Image) -> list[LineString]:
            drawn.append((scale_ppm, image.width))
            return _parallel(2.0, image.width)  # dense: needs thinning

        return draw

    _draw_capped(Image.new("L", (1, 1), 0), draw_at(0.05), 0.6, 0.05, PEN, True, draw_at=draw_at)
    patches = [entry for entry in drawn if entry[1] > 1]
    assert patches, "the calibration patch was drawn"
    raised = CALIBRATION_MIN_PX / CALIBRATION_PATCH_MM
    assert {width for _, width in patches} == {CALIBRATION_MIN_PX}
    assert all(scale == pytest.approx(raised) for scale, _ in patches)
    assert drawn[-1] == (0.05, 1)  # the picture itself at its real scale
