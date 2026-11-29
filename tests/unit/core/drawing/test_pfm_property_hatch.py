"""Tests for the Property Hatch PFM."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw
from pydantic import ValidationError
from shapely import LineString

from penpath.core.drawing.flow_field import OrientationField
from penpath.core.drawing.pfm_property_hatch import (
    PropertyHatchSettings,
    depth_properties,
    property_direction,
    property_hatch_strokes,
    with_angle_offset,
)
from penpath.core.drawing.registry import get_pfm, list_pfms
from penpath.core.image.depth import load_depth
from penpath.presets.pfms import PROPERTY_HATCH_PRESETS, get_pfm_preset_by_id

PX_PER_MM = 4.0
PEN_MM = 0.4


def _grey(level: int = 90, size: tuple[int, int] = (120, 120)) -> Image.Image:
    return Image.new("L", size, level)


def _photo() -> Image.Image:
    image = _grey(220)
    ImageDraw.Draw(image).ellipse((25, 25, 95, 95), fill=60)
    return image


def _depth(path: Path, size: int = 60) -> str:
    values = np.zeros((size, size), dtype=np.uint8)
    values[15:45, 15:45] = 255
    Image.fromarray(values).save(path)
    return str(path)


def _draw(image: Image.Image, **overrides: object) -> list[LineString]:
    return property_hatch_strokes(
        image, PropertyHatchSettings(seed=3, **overrides), PX_PER_MM, PEN_MM
    )


def _ink(lines: list[LineString]) -> float:
    return sum(line.length for line in lines)


class TestSettings:
    def test_rejects_bad_values(self) -> None:
        with pytest.raises(ValidationError):
            PropertyHatchSettings(max_spacing=0.1, spacing=1.0)
        with pytest.raises(ValidationError):
            PropertyHatchSettings(family_angles=())
        with pytest.raises(ValidationError):
            PropertyHatchSettings(long_length=2.0, short_length=10.0)

    def test_angle_offset(self) -> None:
        settings = PropertyHatchSettings(family_angles=(10.0, 100.0), default_angle=30.0)
        turned = with_angle_offset(settings, 20.0)
        assert turned.family_angles == (30.0, 120.0)
        assert turned.default_angle == 50.0
        assert settings.family_angles == (10.0, 100.0)


class TestDepthProperties:
    def test_near_mask_edge_band_and_tangent(self) -> None:
        depth = np.zeros((60, 60), dtype=np.float64)
        depth[15:45, 15:45] = 1.0
        near, edge_fade, tangent = depth_properties(
            depth, PropertyHatchSettings(edge_width=1.0), 4.0
        )
        assert near[30, 30] > 0.9
        assert near[5, 5] < 0.1
        assert edge_fade[30, 30] > 0.9
        assert edge_fade[15, 30] < 0.5
        assert np.isfinite(tangent).all()
        assert ((tangent >= 0.0) & (tangent < math.pi)).all()

    def test_direction_blends_by_amount(self) -> None:
        shape = (20, 20)
        image = OrientationField(
            angle=np.zeros(shape),
            coherence=np.ones(shape),
            confidence=np.ones(shape),
        )
        tangent = np.full(shape, math.pi / 4.0)
        none = property_direction(image, tangent, np.zeros(shape), 0.0)
        full = property_direction(image, tangent, np.ones(shape), 0.0)
        assert none.angle[0, 0] == pytest.approx(0.0)
        assert full.angle[0, 0] == pytest.approx(math.pi / 4.0)
        assert full.confidence is image.confidence


class TestStrokes:
    def test_white_image_draws_nothing(self) -> None:
        assert _draw(_grey(255)) == []

    def test_darker_image_uses_more_ink(self) -> None:
        assert _ink(_draw(_grey(80))) > _ink(_draw(_grey(180)))

    def test_same_seed_is_deterministic(self) -> None:
        image = _photo()
        assert [line.wkt for line in _draw(image)] == [line.wkt for line in _draw(image)]

    def test_lines_stay_inside_image(self) -> None:
        for line in _draw(_photo()):
            x, y = np.asarray(line.coords).T
            assert x.min() >= 0.0 and x.max() <= 119.0
            assert y.min() >= 0.0 and y.max() <= 119.0

    def test_depth_fades_the_background(self, tmp_path: Path) -> None:
        depth = _depth(tmp_path / "depth.png")
        base = {"depth": depth, "background_tone": 1.0}
        assert _ink(_draw(_photo(), **base)) > _ink(
            _draw(_photo(), **(base | {"background_tone": 0.0}))
        )

    def test_edge_band_stops_strokes_at_silhouettes(self, tmp_path: Path) -> None:
        depth = _depth(tmp_path / "depth.png")
        base = {"depth": depth, "seed": 3}
        open_draw = property_hatch_strokes(
            _photo(), PropertyHatchSettings(**(base | {"edge_width": 0.0})), PX_PER_MM, PEN_MM
        )
        gated = property_hatch_strokes(
            _photo(), PropertyHatchSettings(**(base | {"edge_width": 5.0})), PX_PER_MM, PEN_MM
        )

        def at_edge(lines: list[LineString]) -> float:
            points = np.vstack([np.asarray(line.coords) for line in lines])
            return float(
                (
                    (np.abs(points[:, 0] - 30.0) < 3.0)
                    | (np.abs(points[:, 0] - 90.0) < 3.0)
                    | (np.abs(points[:, 1] - 30.0) < 3.0)
                    | (np.abs(points[:, 1] - 90.0) < 3.0)
                ).mean()
            )

        assert at_edge(gated) < at_edge(open_draw)

    def test_short_length_property_cuts_strokes(self, tmp_path: Path) -> None:
        depth = _depth(tmp_path / "depth.png")
        base = {"depth": depth, "seed": 3}
        long = property_hatch_strokes(
            _photo(),
            PropertyHatchSettings(**(base | {"short_length": 80.0, "long_length": 80.0})),
            PX_PER_MM,
            PEN_MM,
        )
        short = property_hatch_strokes(
            _photo(),
            PropertyHatchSettings(**(base | {"short_length": 2.0, "long_length": 2.0})),
            PX_PER_MM,
            PEN_MM,
        )
        assert _ink(short) < _ink(long)

    @pytest.mark.parametrize(("ppm", "pen"), [(0.0, PEN_MM), (PX_PER_MM, 0.0)])
    def test_rejects_bad_scale(self, ppm: float, pen: float) -> None:
        with pytest.raises(ValueError):
            property_hatch_strokes(_photo(), PropertyHatchSettings(), ppm, pen)

    def test_accepts_a_real_depth_map(self) -> None:
        source = Path(__file__).parents[3] / "fixtures/images/reference/face.jpg"
        depth = source.with_name("face_depth.png")
        image = Image.open(source).resize((80, 100))
        lines = property_hatch_strokes(
            image,
            PropertyHatchSettings(depth=str(depth), seed=3),
            PX_PER_MM,
            PEN_MM,
        )
        assert lines
        assert load_depth(depth, image.size).shape == (100, 80)


class TestRegistration:
    def test_registered(self) -> None:
        assert "property_hatch" in list_pfms()
        fn, model = get_pfm("property_hatch")
        assert fn is property_hatch_strokes
        assert model is PropertyHatchSettings

    @pytest.mark.parametrize("name", sorted(PROPERTY_HATCH_PRESETS))
    def test_presets_resolve(self, name: str) -> None:
        assert get_pfm_preset_by_id(f"property_hatch:{name}") is not None
