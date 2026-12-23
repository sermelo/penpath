"""Tests for canonical PFM preset ids and legacy aliases."""

from __future__ import annotations

import pytest
from pydantic import BaseModel

from penpath.presets.pfms import (
    PFM_PRESET_TYPES,
    get_pfm_preset,
    get_pfm_preset_by_id,
    list_pfm_preset_ids,
    list_pfm_preset_ids_for_pfm,
    list_pfm_presets,
    removed_pfm_message,
)

BUILTIN_PFMS = (
    "sketch_lines",
    "contour",
    "sketch_squares",
    "stipple",
    "spiral_sawtooth",
    "hatch",
    "patch_hatch",
    "tsp",
    "triangles",
    "edge_sketch",
    "squiggle",
    "flow_hatch",
    "pen_and_ink",
    "relief",
    "regions",
    "wavefront",
)


class TestCanonicalPresetIds:
    """One canonical ``PFM:PRESET`` id per built-in preset."""

    @pytest.mark.parametrize(
        ("pfm", "preset", "expected"),
        [
            ("sketch_lines", "default", "sketch_lines:default"),
            ("contour", "contour_portrait", "contour:portrait"),
            ("contour", "contour_silhouette", "contour:silhouette"),
            ("stipple", "stipple_fine", "stipple:fine"),
            ("sketch_squares", "sketch_squares:clean", "sketch_squares:clean"),
        ],
    )
    def test_canonical_id_rule(self, pfm: str, preset: str, expected: str) -> None:
        assert expected in list_pfm_preset_ids_for_pfm(pfm)
        assert get_pfm_preset_by_id(expected) == get_pfm_preset_by_id(preset)

    def test_per_pfm_ids_are_sorted_and_unique(self) -> None:
        for pfm in BUILTIN_PFMS:
            ids = list_pfm_preset_ids_for_pfm(pfm)
            assert ids == sorted(set(ids))
            assert all(preset_id.startswith(f"{pfm}:") for preset_id in ids)

    def test_no_builtin_preset_is_missing(self) -> None:
        assert len(list_pfm_preset_ids()) == len(list_pfm_presets())
        assert set(list_pfm_preset_ids()) == set(PFM_PRESET_TYPES)

    def test_all_required_ids_are_listed(self) -> None:
        ids = set(list_pfm_preset_ids())
        assert ids >= {
            "sketch_lines:default",
            "contour:portrait",
            "contour:silhouette",
            "stipple:fine",
            "sketch_squares:clean",
            "sketch_squares:crosshatch-grid",
            "tsp:fine",
            "flow_hatch:single",
            "pen_and_ink:bold",
        }
        assert list_pfm_preset_ids() == sorted(ids)


class TestLegacyAliasResolution:
    """Canonical ids, legacy bare names and qualified ids share settings."""

    @pytest.mark.parametrize(
        ("preset_id", "legacy_name", "pfm"),
        [
            ("contour:portrait", "contour_portrait", "contour"),
            ("contour:silhouette", "contour_silhouette", "contour"),
            ("stipple:fine", "stipple_fine", "stipple"),
            ("sketch_lines:default", "default", "sketch_lines"),
        ],
    )
    def test_aliases_return_the_same_settings(
        self, preset_id: str, legacy_name: str, pfm: str
    ) -> None:
        canonical = get_pfm_preset_by_id(preset_id)
        legacy = get_pfm_preset_by_id(legacy_name)
        assert canonical == legacy
        assert canonical[0] == pfm
        assert isinstance(canonical[1], BaseModel)

    def test_bare_default_matches_the_legacy_preset(self) -> None:
        pfm, settings = get_pfm_preset_by_id("default")
        assert pfm == "sketch_lines"
        assert settings == get_pfm_preset("default")

    @pytest.mark.parametrize(
        ("preset_id", "replacement"),
        [
            ("engraving", "pen_and_ink"),
            ("engraving:swirl", "pen_and_ink"),
            ("property_hatch:depth", "flow_hatch"),
            ("depth_blend_hatch", "flow_hatch or pen_and_ink"),
            ("fine", "defaults"),
            ("stipple_bold", "defaults"),
            ("hatch:crosshatch", "hatch's defaults"),
        ],
    )
    def test_removed_ids_name_the_replacement(self, preset_id: str, replacement: str) -> None:
        message = removed_pfm_message(preset_id)
        assert message is not None and replacement in message
        with pytest.raises(ValueError, match=r"removed in penpath 0\.2\.0"):
            get_pfm_preset_by_id(preset_id)

    def test_kept_ids_are_not_reported_removed(self) -> None:
        for preset_id in list_pfm_preset_ids():
            assert removed_pfm_message(preset_id) is None

    def test_lookup_returns_a_fresh_copy(self) -> None:
        _, first = get_pfm_preset_by_id("stipple:fine")
        _, second = get_pfm_preset_by_id("stipple:fine")
        assert first == second
        assert first is not second

    def test_unknown_preset_of_known_pfm_still_raises(self) -> None:
        with pytest.raises(ValueError, match="Unknown PFM preset 'stipple:bogus'"):
            get_pfm_preset_by_id("stipple:bogus")

    def test_unknown_bare_name_still_suggests_a_qualified_id(self) -> None:
        with pytest.raises(ValueError, match="did you mean 'sketch_squares:clean'"):
            get_pfm_preset_by_id("clean")
