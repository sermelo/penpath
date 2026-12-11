"""Tests for the Edge Sketch PFM (strokes grown along edges, after img2plot)."""

from __future__ import annotations

import math

import numpy as np
import pytest
from PIL import Image, ImageDraw
from shapely import LineString

from penpath.core.drawing.pfm_edge_sketch import (
    EdgeSketchSettings,
    edge_fields,
    edge_sketch_strokes,
    grow_strokes,
)
from penpath.core.drawing.registry import get_pfm, list_pfms

PX_PER_MM = 5.0


def _half_plane(size: int = 200, edge: int = 100) -> Image.Image:
    """Black left half, white right half: one vertical edge at x = ``edge``."""
    image = Image.new("L", (size, size), 255)
    ImageDraw.Draw(image).rectangle((0, 0, edge - 1, size - 1), fill=0)
    return image


def _disc(size: int = 200) -> Image.Image:
    image = Image.new("L", (size, size), 255)
    margin = size // 4
    ImageDraw.Draw(image).ellipse((margin, margin, size - margin, size - margin), fill=0)
    return image


def _draw(image: Image.Image, **overrides: object) -> list[LineString]:
    settings = EdgeSketchSettings(seed=3, **overrides)  # type: ignore[arg-type]
    return edge_sketch_strokes(image, settings, PX_PER_MM, 0.3)


def test_registered_with_its_settings() -> None:
    assert "edge_sketch" in list_pfms()
    fn, settings_model = get_pfm("edge_sketch")
    assert fn is edge_sketch_strokes
    assert settings_model is EdgeSketchSettings


def test_strokes_follow_a_straight_edge() -> None:
    """On a vertical edge the strokes run vertically, right next to it."""
    strokes = _draw(_half_plane())
    assert strokes
    for stroke in strokes:
        xs, ys = np.asarray(stroke.coords).T
        assert abs(float(xs.mean()) - 99.5) < 3.0
        assert float(np.ptp(ys)) > 5.0 * float(np.ptp(xs))


def test_strokes_bend_round_a_disc_but_only_a_little() -> None:
    """Round a disc every stroke stays near the rim and turns at most max_bend."""
    strokes = _draw(_disc(), max_bend=20.0, max_length=200.0)
    assert len(strokes) >= 4
    for stroke in strokes:
        points = np.asarray(stroke.coords)
        radius = np.hypot(points[:, 0] - 100.0, points[:, 1] - 100.0)
        assert np.all(np.abs(radius - 50.0) < 5.0)
        first = points[1] - points[0]
        last = points[-1] - points[-2]
        cos = float(first @ last) / float(np.hypot(*first) * np.hypot(*last))
        # Both sides may turn by max_bend, plus a step of slack per side.
        assert math.degrees(math.acos(min(1.0, cos))) < 2 * 20.0 + 10.0


def test_short_strokes_are_dropped() -> None:
    min_length = 8.0
    for stroke in _draw(_disc(), min_length=min_length, max_bend=45.0):
        assert stroke.length >= min_length * PX_PER_MM - 2.0


def test_min_length_longer_than_any_edge_draws_nothing() -> None:
    small = Image.new("L", (100, 100), 255)
    ImageDraw.Draw(small).rectangle((45, 45, 54, 54), fill=0)
    assert _draw(small, min_length=10.0) == []


def test_max_length_caps_each_stroke() -> None:
    for stroke in _draw(_half_plane(), max_length=5.0, min_length=1.0):
        assert stroke.length <= 5.0 * PX_PER_MM + 2.0


def test_wider_spacing_draws_fewer_strokes() -> None:
    dense = _draw(_disc(), line_spacing=0.3)
    sparse = _draw(_disc(), line_spacing=2.0)
    assert len(sparse) < len(dense)


def test_same_seed_gives_the_same_drawing() -> None:
    first = [list(s.coords) for s in _draw(_disc())]
    second = [list(s.coords) for s in _draw(_disc())]
    assert first == second


def test_strokes_stay_inside_the_image() -> None:
    for stroke in _draw(_disc(), local_contrast=True, blur=0.0):
        xs, ys = np.asarray(stroke.coords).T
        assert xs.min() >= 0.0 and ys.min() >= 0.0
        assert xs.max() <= 199.0 and ys.max() <= 199.0


def test_low_resolution_is_drawn_on_a_finer_grid() -> None:
    """Below the internal grid the strokes still come back in image pixels."""
    image = _disc(60)
    strokes = edge_sketch_strokes(image, EdgeSketchSettings(seed=1, min_length=1.0), 2.0, 0.3)
    assert strokes
    for stroke in strokes:
        xs, ys = np.asarray(stroke.coords).T
        assert xs.max() <= 59.0 and ys.max() <= 59.0


@pytest.mark.parametrize("image", [Image.new("L", (80, 80), 255), Image.new("L", (1, 1), 0)])
def test_blank_or_tiny_image_is_empty(image: Image.Image) -> None:
    assert _draw(image) == []


def test_edge_direction_runs_along_the_edge() -> None:
    light = np.asarray(_half_plane(), dtype=np.float64) / 255.0
    importance, tx, ty = edge_fields(light, PX_PER_MM)
    row, col = np.unravel_index(int(np.argmax(importance)), importance.shape)
    assert abs(float(ty[row, col])) > 0.99
    assert abs(float(tx[row, col])) < 0.1


def test_grow_strokes_clears_importance_under_strokes() -> None:
    light = np.asarray(_half_plane(), dtype=np.float64) / 255.0
    importance, tx, ty = edge_fields(light, PX_PER_MM)
    paths = grow_strokes(importance, (tx, ty), EdgeSketchSettings(seed=1), PX_PER_MM)
    assert paths
    for path in paths:
        rows = np.rint(path[:, 1]).astype(int)
        cols = np.rint(path[:, 0]).astype(int)
        assert not importance[rows, cols].any()


def test_grow_strokes_on_flat_importance_is_empty() -> None:
    flat = np.zeros((20, 20))
    assert grow_strokes(flat, (flat, flat), EdgeSketchSettings(), PX_PER_MM) == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("min_length", 0.0),
        ("line_spacing", 0.0),
        ("max_bend", 0.5),
        ("max_bend", 120.0),
        ("stop_ratio", 0.0),
        ("stop_ratio", 1.0),
        ("continue_ratio", 1.0),
        ("blur", -0.1),
        ("busy", -0.1),
        ("busy", 1.5),
    ],
)
def test_settings_are_validated(field: str, value: float) -> None:
    with pytest.raises(ValueError):
        EdgeSketchSettings(**{field: value})  # type: ignore[arg-type]


def test_max_length_must_reach_min_length() -> None:
    with pytest.raises(ValueError, match="max_length"):
        EdgeSketchSettings(min_length=10.0, max_length=5.0)


def test_rejects_a_bad_scale() -> None:
    with pytest.raises(ValueError):
        edge_sketch_strokes(_disc(), EdgeSketchSettings(), 0.0, 0.3)


def _texture_beside_an_outline(size: int = 200) -> Image.Image:
    """Random speckle texture on the left, one clean vertical edge on the right."""
    rng = np.random.default_rng(0)
    data = np.full((size, size), 255, dtype=np.uint8)
    blocks = rng.integers(0, 2, (size // 4, size // 8)).repeat(4, axis=0).repeat(4, axis=1)
    data[:, : size // 2] = np.where(blocks == 1, 60, 200)
    data[:, size * 3 // 4 :] = 0
    return Image.fromarray(data)


def _ink_by_side(strokes: list[LineString], split: float) -> tuple[float, float]:
    left = sum(s.length for s in strokes if float(np.asarray(s.coords)[:, 0].mean()) < split)
    return left, sum(s.length for s in strokes) - left


def test_busy_thins_texture_and_keeps_the_outline() -> None:
    image = _texture_beside_an_outline()
    plain_texture, plain_outline = _ink_by_side(_draw(image), 100.0)
    busy_texture, busy_outline = _ink_by_side(_draw(image, busy=0.8), 100.0)
    assert plain_texture > 0.0
    assert busy_texture < 0.6 * plain_texture
    assert busy_outline > 0.7 * plain_outline


def test_busy_zero_matches_the_default() -> None:
    image = _disc()
    assert [s.wkt for s in _draw(image, busy=0.0)] == [s.wkt for s in _draw(image)]


def test_edge_fields_busy_lowers_importance_on_texture_only() -> None:
    light = np.asarray(_texture_beside_an_outline(), dtype=np.float64) / 255.0
    plain, _, _ = edge_fields(light, PX_PER_MM)
    damped, _, _ = edge_fields(light, PX_PER_MM, busy=1.0)
    assert damped[:, :90].sum() < 0.5 * plain[:, :90].sum()
    assert damped[:, 140:160].sum() > 0.8 * plain[:, 140:160].sum()
