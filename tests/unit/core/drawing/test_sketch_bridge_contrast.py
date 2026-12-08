"""Tests for ``bridge_contrast``: strokes stay in the dark area they start in."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image
from shapely import LineString

from penpath.core.drawing.pfm_sketch_lines import (
    SketchLinesSettings,
    _stroke_cutoff,
    sketch_lines,
)
from penpath.core.drawing.pfm_sketch_squares import SketchSquaresSettings, sketch_squares

# A ray may still enter a lighter area by up to seven pixels before the
# eight-pixel stop run, so "inside an island" allows that much margin.
_RUN_MARGIN = 8
_SEEDS = (1, 2, 3)


def _islands_on_mid_grey() -> Image.Image:
    """Two dark islands (20) on a mid-grey band (110) with white above and below.

    The band is darker than any useful ``white_threshold``, so only a rule
    relative to the stroke's own tone can keep strokes from crossing it.
    """
    pixels = np.full((120, 160), 255, dtype=np.uint8)
    pixels[20:100, :] = 110
    pixels[40:80, 20:60] = 20
    pixels[40:80, 100:140] = 20
    return Image.fromarray(pixels)


def _in_island(x: float, y: float, margin: int = 0) -> bool:
    return 40 - margin <= y < 80 + margin and (
        20 - margin <= x < 60 + margin or 100 - margin <= x < 140 + margin
    )


def _island_strokes_that_leave(lines: list[LineString]) -> int:
    """Count strokes that start in an island and reach points outside it."""
    leaving = 0
    for line in lines:
        start_x, start_y = line.coords[0]
        if not _in_island(start_x, start_y):
            continue
        if not all(_in_island(x, y, _RUN_MARGIN) for x, y in line.coords):
            leaving += 1
    return leaving


class TestSettings:
    @pytest.mark.parametrize("model", [SketchLinesSettings, SketchSquaresSettings])
    def test_default_is_off(self, model: type[SketchLinesSettings | SketchSquaresSettings]) -> None:
        assert model().bridge_contrast == 1.0

    @pytest.mark.parametrize("model", [SketchLinesSettings, SketchSquaresSettings])
    @pytest.mark.parametrize("value", [-0.01, 1.01])
    def test_bounds(
        self, model: type[SketchLinesSettings | SketchSquaresSettings], value: float
    ) -> None:
        with pytest.raises(ValueError):
            model(bridge_contrast=value)


class TestStrokeCutoff:
    def _state(self, white_cutoff: float | None, bridge_delta: float | None) -> SimpleNamespace:
        source = np.array([[20.0, 200.0]])
        return SimpleNamespace(source=source, white_cutoff=white_cutoff, bridge_delta=bridge_delta)

    def test_off_keeps_the_white_cutoff(self) -> None:
        assert _stroke_cutoff(self._state(234.6, None), 0, 0) == 234.6  # type: ignore[arg-type]

    def test_relative_level_is_start_tone_plus_contrast(self) -> None:
        assert _stroke_cutoff(self._state(None, 50.0), 0, 0) == 70.0  # type: ignore[arg-type]

    def test_the_lower_of_both_levels_wins(self) -> None:
        state = self._state(234.6, 50.0)
        assert _stroke_cutoff(state, 0, 0) == 70.0  # type: ignore[arg-type]
        assert _stroke_cutoff(state, 1, 0) == 234.6  # type: ignore[arg-type]


class TestNoBridges:
    def test_sketch_squares_strokes_stay_in_their_island(self) -> None:
        image = _islands_on_mid_grey()
        off = [
            sketch_squares(image, SketchSquaresSettings(grid_angle=0.0, max_length=60.0, seed=s))
            for s in _SEEDS
        ]
        on = [
            sketch_squares(
                image,
                SketchSquaresSettings(grid_angle=0.0, max_length=60.0, bridge_contrast=0.3, seed=s),
            )
            for s in _SEEDS
        ]
        assert sum(_island_strokes_that_leave(lines) for lines in off) > 0
        assert all(lines for lines in on)
        assert sum(_island_strokes_that_leave(lines) for lines in on) == 0

    def test_sketch_lines_strokes_stay_in_their_island(self) -> None:
        image = _islands_on_mid_grey()
        off = [sketch_lines(image, SketchLinesSettings(seed=s)) for s in _SEEDS]
        on = [sketch_lines(image, SketchLinesSettings(bridge_contrast=0.3, seed=s)) for s in _SEEDS]
        assert sum(_island_strokes_that_leave(lines) for lines in off) > 0
        assert all(lines for lines in on)
        assert sum(_island_strokes_that_leave(lines) for lines in on) == 0

    def test_explicit_off_matches_the_default(self) -> None:
        image = _islands_on_mid_grey()
        settings = SketchSquaresSettings(seed=7)
        explicit = settings.model_copy(update={"bridge_contrast": 1.0})
        before = [tuple(line.coords) for line in sketch_squares(image, settings)]
        after = [tuple(line.coords) for line in sketch_squares(image, explicit)]
        assert before == after
