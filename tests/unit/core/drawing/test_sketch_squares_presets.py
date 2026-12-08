"""Tests for Sketch Squares registration and built-in presets."""

from __future__ import annotations

from itertools import pairwise

import numpy as np
import pytest
from PIL import Image
from shapely import LineString

from penpath.core.drawing.pfm_sketch_squares import SketchSquaresSettings, sketch_squares
from penpath.core.drawing.registry import get_pfm, list_pfms
from penpath.core.models import SketchSquaresPFM
from penpath.presets.pfms import (
    PFM_PRESET_TYPES,
    PFM_PRESETS,
    SKETCH_SQUARES_PRESETS,
    get_pfm_preset,
    get_pfm_preset_by_id,
    list_pfm_preset_ids,
    list_pfm_presets,
)


class TestSketchSquaresRegistration:
    """Sketch Squares is a first-class registered PFM."""

    def test_registry_contains_sketch_squares(self) -> None:
        assert "sketch_squares" in list_pfms()
        fn, model = get_pfm("sketch_squares")
        assert fn is sketch_squares
        assert model is SketchSquaresSettings

    def test_typed_wrapper_uses_the_registered_settings(self) -> None:
        pfm = SketchSquaresPFM(settings=SketchSquaresSettings(grid_angle=12.5, seed=42))
        assert pfm.pfm_type == "sketch_squares"
        assert pfm.to_typed_settings() == pfm.settings


class TestSketchSquaresPresets:
    """Qualified ids resolve to the right PFM and settings model."""

    def test_legacy_presets_are_unchanged(self) -> None:
        assert len(PFM_PRESETS) == 8
        assert set(PFM_PRESETS) <= set(list_pfm_presets())
        fine = get_pfm_preset("fine")
        assert fine.line_density == 0.8
        assert fine.search_angle_step == 5.0

    def test_qualified_ids_list_all_presets(self) -> None:
        ids = list_pfm_preset_ids()
        assert ids == sorted(ids)
        assert all(":" in preset_id for preset_id in ids)
        assert set(PFM_PRESET_TYPES) == set(ids)
        for preset_id, pfm_type in PFM_PRESET_TYPES.items():
            assert pfm_type == preset_id.split(":", 1)[0]

    @pytest.mark.parametrize("preset_id", sorted(SKETCH_SQUARES_PRESETS))
    def test_every_square_preset_resolves_to_its_model(self, preset_id: str) -> None:
        qualified_id = f"sketch_squares:{preset_id}"
        pfm_type, settings = get_pfm_preset_by_id(qualified_id)
        assert pfm_type == "sketch_squares"
        assert isinstance(settings, SketchSquaresSettings)
        assert settings == SKETCH_SQUARES_PRESETS[preset_id]

    def test_legacy_fine_id_resolves_to_sketch_lines(self) -> None:
        pfm_type, settings = get_pfm_preset_by_id("sketch_lines:fine")
        assert pfm_type == "sketch_lines"
        assert settings == get_pfm_preset("fine")

    def test_preset_lookup_returns_a_copy(self) -> None:
        pfm_type, settings = get_pfm_preset_by_id("sketch_squares:coarse")
        assert pfm_type == "sketch_squares"
        assert isinstance(settings, SketchSquaresSettings)
        settings.grid_angle = 123.0
        assert SKETCH_SQUARES_PRESETS["coarse"].grid_angle == 45.0

    def test_bare_square_preset_names_a_qualified_id(self) -> None:
        with pytest.raises(ValueError, match="did you mean 'sketch_squares:coarse'"):
            get_pfm_preset_by_id("coarse")

    def test_bare_fine_resolves_to_the_legacy_sketch_lines_preset(self) -> None:
        pfm_type, settings = get_pfm_preset_by_id("fine")
        assert pfm_type == "sketch_lines"
        assert settings == get_pfm_preset("fine")

    def test_unknown_pfm_is_reported(self) -> None:
        with pytest.raises(ValueError, match="Unknown PFM: 'nope'"):
            get_pfm_preset_by_id("nope:coarse")

    def test_unknown_preset_of_known_pfm_is_reported(self) -> None:
        with pytest.raises(ValueError, match="Unknown PFM preset 'sketch_squares:bogus'"):
            get_pfm_preset_by_id("sketch_squares:bogus")

    def test_unknown_bare_name_is_reported(self) -> None:
        with pytest.raises(ValueError, match="Unknown PFM preset 'bogus'"):
            get_pfm_preset_by_id("bogus")


def _two_islands_on_light_band() -> Image.Image:
    """Two dark islands on a light grey band (like eyes on skin), white around."""
    pixels = np.full((120, 160), 255, dtype=np.uint8)
    pixels[20:100, :] = 190
    pixels[40:80, 20:60] = 20
    pixels[40:80, 100:140] = 20
    return Image.fromarray(pixels)


def _segments_across_gap(lines: list[LineString]) -> int:
    """Count segments that span the light gap between the two islands (x 70 - 90)."""
    count = 0
    for line in lines:
        coords = list(line.coords)
        for (x0, _y0), (x1, _y1) in pairwise(coords):
            if min(x0, x1) < 70 and max(x0, x1) > 90:
                count += 1
    return count


class TestCleanPreset:
    """``sketch_squares:clean`` keeps strokes off light areas between dark islands."""

    def test_clean_is_crosshatch_grid_with_a_low_white_threshold(self) -> None:
        clean = SKETCH_SQUARES_PRESETS["clean"]
        grid = SKETCH_SQUARES_PRESETS["crosshatch-grid"]
        assert clean.white_threshold == 0.5
        assert clean.model_copy(update={"white_threshold": grid.white_threshold}) == grid

    def test_clean_draws_no_strokes_across_a_light_gap(self) -> None:
        image = _two_islands_on_light_band()
        grid = SKETCH_SQUARES_PRESETS["crosshatch-grid"].model_copy(update={"seed": 1})
        clean = SKETCH_SQUARES_PRESETS["clean"].model_copy(update={"seed": 1})
        assert _segments_across_gap(sketch_squares(image, grid)) > 0
        clean_lines = sketch_squares(image, clean)
        assert clean_lines
        assert _segments_across_gap(clean_lines) == 0
