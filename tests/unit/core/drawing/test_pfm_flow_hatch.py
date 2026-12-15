"""Tests for the Flow Hatch PFM and the streamline tracer it uses."""

from __future__ import annotations

import itertools
import math
from pathlib import Path

import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image, ImageDraw
from pydantic import ValidationError
from scipy.spatial import cKDTree
from shapely import LineString

from penpath.cli.main import main
from penpath.core.drawing.flow_field import (
    StreamlineSettings,
    orientation_field,
    trace_streamlines,
)
from penpath.core.drawing.pfm_flow_hatch import (
    FlowHatchSettings,
    family_spacing,
    family_thresholds,
    flow_hatch_strokes,
    link_lines,
    with_angle_offset,
)
from penpath.core.drawing.registry import get_pfm, list_pfms
from penpath.presets.pfms import FLOW_HATCH_PRESETS, get_pfm_preset_by_id

PX_PER_MM = 4.0
PEN_MM = 0.4


def _grey(level: int, size: tuple[int, int] = (120, 120)) -> Image.Image:
    return Image.new("L", size, level)


def _draw(image: Image.Image, **overrides: object) -> list[LineString]:
    settings = FlowHatchSettings(seed=3, **overrides)  # type: ignore[arg-type]
    return flow_hatch_strokes(image, settings, PX_PER_MM, PEN_MM)


def _ink_mm(lines: list[LineString]) -> float:
    return sum(line.length for line in lines) / PX_PER_MM


def _rings(size: int) -> np.ndarray:
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float64)
    return 0.5 + 0.5 * np.sin(np.hypot(xx - size / 2, yy - size / 2) / 3.0)


def _min_gap_between_lines(lines: list[np.ndarray]) -> float:
    points = np.vstack(lines)
    labels = np.concatenate([np.full(len(line), i) for i, line in enumerate(lines)])
    distances, indices = cKDTree(points).query(points, k=16)
    gaps = [
        distances[row, col]
        for row in range(len(points))
        for col in range(1, 16)
        if labels[indices[row, col]] != labels[row]
    ]
    return float(min(gaps))


class TestTracer:
    def test_rings_give_concentric_evenly_spaced_lines(self) -> None:
        size = 160
        field = orientation_field(_rings(size), 2.0)
        lines = trace_streamlines(
            field,
            np.full((size, size), 6.0),
            StreamlineSettings(step_px=1.0, test_ratio=0.6, min_length_px=6.0),
        )
        assert len(lines) > 5
        # Lines run around the centre: the radius barely changes along a line.
        centre = size / 2
        spreads = [
            float(np.ptp(np.hypot(line[:, 0] - centre, line[:, 1] - centre)))
            for line in lines
            if len(line) > 20
        ]
        assert np.median(spreads) < 3.0
        assert _min_gap_between_lines(lines) >= 0.6 * 6.0 - 0.6

    def test_inactive_pixels_get_no_lines(self) -> None:
        size = 80
        field = orientation_field(np.full((size, size), 0.5), 2.0)
        spacing = np.zeros((size, size))
        spacing[:, :40] = 5.0
        lines = trace_streamlines(field, spacing, StreamlineSettings(step_px=1.0))
        assert lines
        assert max(float(line[:, 0].max()) for line in lines) <= 41.0

    def test_nothing_active_returns_no_lines(self) -> None:
        field = orientation_field(np.full((20, 20), 0.5), 2.0)
        assert trace_streamlines(field, np.zeros((20, 20)), StreamlineSettings(1.0)) == []

    def test_angle_offset_turns_the_family(self) -> None:
        size = 80
        field = orientation_field(np.full((size, size), 0.5), 2.0, default_angle=0.0)
        settings = StreamlineSettings(step_px=1.0, angle_offset=math.pi / 2.0)
        lines = trace_streamlines(field, np.full((size, size), 5.0), settings)
        for line in lines:
            assert float(np.ptp(line[:, 0])) < 1.0  # vertical lines


class TestToneModel:
    def test_thresholds_follow_crossing_coverage(self) -> None:
        values = family_thresholds(3, 0.8, 0.4)
        assert values == pytest.approx((0.0, 0.5, 0.75))

    def test_more_families_in_darker_tones(self) -> None:
        darkness = np.linspace(0.0, 1.0, 101)[None, :]
        count, spacing = family_spacing(darkness, 3, 0.8, 1.5, 0.4, 0.06)
        assert count[0, 0] == 0  # paper
        assert np.all(np.diff(count[0]) >= 0)
        assert count[0, -1] == 3
        active = spacing[count > 0]
        assert active.min() >= 0.8 - 1e-9 and active.max() <= 1.5 + 1e-9

    def test_spacing_matches_coverage_within_one_family(self) -> None:
        darkness = np.array([[0.35]])
        count, spacing = family_spacing(darkness, 3, 0.4, 3.0, 0.4, 0.0)
        assert count[0, 0] == 1
        assert 0.4 / spacing[0, 0] == pytest.approx(0.35, rel=1e-6)

    def test_too_light_for_max_spacing_stays_paper(self) -> None:
        count, _ = family_spacing(np.array([[0.2]]), 3, 0.8, 1.5, 0.4, 0.06)
        assert count[0, 0] == 0  # 0.4 / 1.5 = 0.27 is the lightest drawn tone


class TestLinkLines:
    @staticmethod
    def _pair() -> list[np.ndarray]:
        return [np.array([[0.0, 5.0], [10.0, 5.0]]), np.array([[13.0, 5.0], [25.0, 5.0]])]

    def test_links_through_covered_area(self) -> None:
        count = np.full((12, 30), 2, dtype=np.int64)
        chained = link_lines(self._pair(), count, needed=2, max_gap_px=5.0)
        assert len(chained) == 1
        assert chained[0][0].tolist() == [0.0, 5.0] and chained[0][-1].tolist() == [25.0, 5.0]

    def test_keeps_gap_where_connector_would_show(self) -> None:
        count = np.full((12, 30), 2, dtype=np.int64)
        count[:, 11:13] = 1  # the connector would cross an area with one family only
        assert len(link_lines(self._pair(), count, needed=2, max_gap_px=5.0)) == 2

    def test_keeps_gap_beyond_max_distance(self) -> None:
        count = np.full((12, 30), 3, dtype=np.int64)
        assert len(link_lines(self._pair(), count, needed=2, max_gap_px=2.0)) == 2

    def test_reverses_a_line_to_link_its_far_end(self) -> None:
        lines = [np.array([[0.0, 5.0], [10.0, 5.0]]), np.array([[25.0, 5.0], [12.0, 5.0]])]
        count = np.full((12, 30), 2, dtype=np.int64)
        chained = link_lines(lines, count, needed=2, max_gap_px=5.0)
        assert len(chained) == 1 and chained[0][-1].tolist() == [25.0, 5.0]

    def test_link_ends_cuts_strokes_in_dark_areas(self) -> None:
        image = _grey(30, (100, 100))
        linked = _draw(image)
        apart = _draw(image, link_ends=False)
        assert len(linked) < 0.8 * len(apart)


class TestSettings:
    def test_defaults(self) -> None:
        settings = FlowHatchSettings()
        assert settings.family_angles == (0.0, 90.0, 45.0)
        assert settings.max_spacing >= settings.spacing

    @pytest.mark.parametrize("angles", [(), (0.0, 1.0, 2.0, 3.0, 4.0), (400.0,)])
    def test_bad_family_angles(self, angles: tuple[float, ...]) -> None:
        with pytest.raises(ValidationError):
            FlowHatchSettings(family_angles=angles)

    def test_max_spacing_below_spacing_rejected(self) -> None:
        with pytest.raises(ValidationError):
            FlowHatchSettings(spacing=2.0, max_spacing=1.0)

    def test_angle_offset_turns_default_angle(self) -> None:
        turned = with_angle_offset(FlowHatchSettings(default_angle=45.0), 330.0)
        assert turned.default_angle == pytest.approx(15.0)


class TestStrokes:
    def test_white_image_draws_nothing(self) -> None:
        assert _draw(_grey(255)) == []

    def test_strokes_stay_inside_the_image(self) -> None:
        image = _grey(90, (100, 70))
        for line in _draw(image):
            xs, ys = line.xy
            assert min(xs) >= 0.0 and max(xs) <= 99.0
            assert min(ys) >= 0.0 and max(ys) <= 69.0

    def test_darker_tone_uses_more_ink(self) -> None:
        inks = [_ink_mm(_draw(_grey(level))) for level in (180, 120, 60, 10)]
        assert all(a < b for a, b in itertools.pairwise(inks))

    def test_same_seed_same_strokes(self) -> None:
        image = Image.fromarray((255 * _rings(90)).astype(np.uint8))
        first = [line.wkt for line in _draw(image)]
        assert first == [line.wkt for line in _draw(image)]

    def test_lines_follow_rings(self) -> None:
        size = 160
        image = Image.fromarray((120 + 60 * (_rings(size) - 0.5)).astype(np.uint8))
        lines = _draw(image, family_angles=(0.0,), direction_blur=0.5, fill=0.0)
        centre = size / 2
        errors = []
        for line in lines:
            coords = np.asarray(line.coords)
            for (ax, ay), (bx, by) in itertools.pairwise(coords):
                mx, my = (ax + bx) / 2 - centre, (ay + by) / 2 - centre
                if math.hypot(mx, my) < 10:
                    continue
                seg = math.atan2(by - ay, bx - ax)
                tangent = math.atan2(my, mx) + math.pi / 2
                d = abs(seg - tangent) % math.pi
                errors.append(min(d, math.pi - d))
        assert errors
        assert math.degrees(float(np.mean(errors))) < 15.0

    def test_same_family_lines_keep_their_distance(self) -> None:
        # One family on flat grey: neighbouring lines never come closer than
        # test_ratio (0.75) of the 0.8 mm minimum spacing, less simplification.
        lines = _draw(_grey(40, (100, 100)), family_angles=(0.0,))
        arrays = [np.asarray(line.coords) for line in lines]
        assert len(arrays) > 3
        assert _min_gap_between_lines(arrays) / PX_PER_MM >= 0.75 * 0.8 - 0.1

    @pytest.mark.parametrize(("ppm", "pen"), [(0.0, 0.3), (4.0, 0.0), (math.nan, 0.3)])
    def test_rejects_bad_scale(self, ppm: float, pen: float) -> None:
        with pytest.raises(ValueError):
            flow_hatch_strokes(_grey(100), FlowHatchSettings(), ppm, pen)

    def test_tiny_image(self) -> None:
        assert flow_hatch_strokes(_grey(0, (1, 1)), FlowHatchSettings(), 4.0, 0.3) == []


class TestRegistration:
    def test_registered(self) -> None:
        assert "flow_hatch" in list_pfms()
        fn, model = get_pfm("flow_hatch")
        assert fn is flow_hatch_strokes and model is FlowHatchSettings

    @pytest.mark.parametrize("name", sorted(FLOW_HATCH_PRESETS))
    def test_presets_resolve(self, name: str) -> None:
        preset = get_pfm_preset_by_id(f"flow_hatch:{name}")
        assert preset is not None


def test_convert_cli_writes_svg(tmp_path: Path) -> None:
    source = tmp_path / "in.png"
    image = Image.new("L", (80, 60), 230)
    ImageDraw.Draw(image).ellipse((10, 10, 70, 50), fill=60)
    image.save(source)
    output = tmp_path / "out.svg"
    result = CliRunner().invoke(
        main,
        [
            "convert",
            str(source),
            "-o",
            str(output),
            "--pfm",
            "flow_hatch",
            "--paper",
            "100x80,5",
            "-s",
            "seed=1",
        ],
    )
    assert result.exit_code == 0, result.output
    text = output.read_text()
    assert "<path" in text or "<polyline" in text


def test_sparse_specks_still_get_short_flow_marks() -> None:
    image = Image.new("L", (200, 200), 255)
    draw = ImageDraw.Draw(image)
    for y in range(10, 190, 20):
        for x in range(10, 190, 20):
            draw.ellipse((x, y, x + 3, y + 3), fill=40)
    strokes = flow_hatch_strokes(image, FlowHatchSettings(), pixels_per_mm=2.0, pen_width_mm=0.4)
    assert strokes
    assert all(stroke.length > 0 for stroke in strokes)
