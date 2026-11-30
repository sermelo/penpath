"""Tests for the Depth Blend Hatch PFM."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw
from pydantic import ValidationError
from shapely import LineString

from penpath.core.drawing.pfm_depth_blend import (
    DepthBlendSettings,
    depth_blend_hatch_strokes,
    depth_blend_with_angle_offset,
    merged_darkness,
)
from penpath.core.drawing.registry import get_pfm, list_pfms
from penpath.presets.pfms import DEPTH_BLEND_PRESETS, get_pfm_preset_by_id

PX_PER_MM = 4.0
PEN_MM = 0.4


def _photo() -> Image.Image:
    image = Image.new("L", (120, 120), 220)
    ImageDraw.Draw(image).ellipse((25, 25, 95, 95), fill=40)
    return image


def _depth(path: Path, size: int = 60) -> str:
    values = np.zeros((size, size), dtype=np.uint8)
    values[15:45, 15:45] = 255
    Image.fromarray(values).save(path)
    return str(path)


def _ink(lines: list[LineString]) -> float:
    return sum(line.length for line in lines)


class TestSettings:
    def test_defaults(self) -> None:
        settings = DepthBlendSettings()
        assert settings.depth == ""
        assert settings.depth_clahe == 0.03
        assert settings.depth_contrast == 1.5
        assert settings.depth_blend == 0.3
        assert settings.engine == "property_hatch"
        assert settings.style == "property_hatch:default"

    def test_rejects_bad_values(self) -> None:
        with pytest.raises(ValidationError):
            DepthBlendSettings(depth_blend=1.2)
        with pytest.raises(ValidationError):
            DepthBlendSettings(depth_contrast=0.0)
        with pytest.raises(ValidationError):
            DepthBlendSettings(depth_clahe=-0.1)
        with pytest.raises(ValidationError):
            DepthBlendSettings(engine="stipple")  # type: ignore[arg-type]

    def test_style_must_match_engine(self) -> None:
        with pytest.raises(ValidationError, match="qualified hatch:PRESET id"):
            DepthBlendSettings(engine="hatch", style="property_hatch:default")
        with pytest.raises(ValidationError, match="qualified"):
            DepthBlendSettings(style="crosshatch")


class TestMergedDarkness:
    def test_without_depth_keeps_the_photo(self) -> None:
        photo = _photo()
        merged = merged_darkness(photo, DepthBlendSettings())
        expected = 1.0 - np.asarray(photo.convert("L"), dtype=np.float64) / 255.0
        np.testing.assert_allclose(merged, expected)

    def test_depth_blend_0_is_the_photo(self) -> None:
        photo = _photo()
        settings = DepthBlendSettings(depth_blend=0.0, engine="hatch", style="hatch:crosshatch")
        merged = merged_darkness(photo, settings)
        expected = 1.0 - np.asarray(photo.convert("L"), dtype=np.float64) / 255.0
        np.testing.assert_allclose(merged, expected)

    def test_depth_darkens_the_subject_and_fades_the_background(self, tmp_path: Path) -> None:
        photo = Image.new("L", (120, 120), 180)
        depth = _depth(tmp_path / "depth.png")
        near, far = 60, 5
        with_depth = merged_darkness(photo, DepthBlendSettings(depth=depth))
        assert with_depth[near, near] > with_depth[far, far]
        assert 0.0 <= with_depth.min() <= with_depth.max() <= 1.0

    def test_stronger_contrast_separates_subject_more(self, tmp_path: Path) -> None:
        photo = Image.new("L", (120, 120), 180)
        ramp = np.tile(np.linspace(0, 255, 120, dtype=np.uint8), (120, 1))
        depth_path = tmp_path / "ramp.png"
        Image.fromarray(ramp).save(depth_path)
        depth = str(depth_path)

        def merged(contrast: float) -> np.ndarray:
            return merged_darkness(
                photo,
                DepthBlendSettings(depth=depth, depth_clahe=0.0, depth_contrast=contrast),
            )

        def gap(values: np.ndarray) -> float:
            return float(values[60, 100] - values[60, 10])

        assert gap(merged(2.0)) > gap(merged(1.0))

    def test_zero_clahe_is_allowed(self, tmp_path: Path) -> None:
        depth = _depth(tmp_path / "depth.png")
        merged = merged_darkness(
            Image.new("L", (120, 120), 180),
            DepthBlendSettings(depth=depth, depth_clahe=0.0),
        )
        assert np.isfinite(merged).all()


class TestStrokes:
    def test_property_hatch_engine(self, tmp_path: Path) -> None:
        photo = _photo()
        depth = _depth(tmp_path / "depth.png")
        settings = DepthBlendSettings(depth=depth, seed=4)
        lines = depth_blend_hatch_strokes(photo, settings, PX_PER_MM, PEN_MM)
        assert lines
        assert _ink(lines) > 0.0

    def test_hatch_engine(self, tmp_path: Path) -> None:
        photo = _photo()
        depth = _depth(tmp_path / "depth.png")
        settings = DepthBlendSettings(depth=depth, engine="hatch", style="hatch:crosshatch")
        lines = depth_blend_hatch_strokes(photo, settings, PX_PER_MM, PEN_MM)
        assert lines
        assert _ink(lines) > 0.0

    def test_unknown_style_is_rejected(self, tmp_path: Path) -> None:
        photo = _photo()
        depth = _depth(tmp_path / "depth.png")
        settings = DepthBlendSettings(depth=depth, style="property_hatch:nonexistent")
        with pytest.raises(ValueError, match="Unknown PFM preset"):
            depth_blend_hatch_strokes(photo, settings, PX_PER_MM, PEN_MM)

    def test_palette_angle_offset(self) -> None:
        patched = depth_blend_with_angle_offset(DepthBlendSettings(), 2)
        assert patched.angle_offset == 60.0
        assert DepthBlendSettings().angle_offset == 0.0


class TestRegistration:
    def test_registered(self) -> None:
        assert "depth_blend_hatch" in list_pfms()
        fn, model = get_pfm("depth_blend_hatch")
        assert fn is depth_blend_hatch_strokes
        assert model is DepthBlendSettings

    @pytest.mark.parametrize("name", sorted(DEPTH_BLEND_PRESETS))
    def test_presets_resolve(self, name: str) -> None:
        pfm, settings = get_pfm_preset_by_id(f"depth_blend_hatch:{name}")
        assert pfm == "depth_blend_hatch"
        assert isinstance(settings, DepthBlendSettings)
