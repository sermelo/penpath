"""Tests for the Relief PFM (ridgelines raised by depth, hidden lines removed)."""

from __future__ import annotations

import itertools
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from pydantic import ValidationError
from shapely import LineString

from penpath.core.drawing.pfm_relief import (
    ReliefSettings,
    _raise_lines,
    height_field,
    raise_strokes,
    relief_strokes,
    ridgelines,
)
from penpath.core.drawing.registry import get_pfm, get_pfm_description, list_pfms
from penpath.core.image.depth import DepthMapError

PX_PER_MM = 4.0
SIZE = (200, 160)  # width, height in pixels: 50 x 40 mm


def _bump(width: int = SIZE[0], height: int = SIZE[1]) -> np.ndarray:
    """A round hill in the middle on a flat far background, 0 - 1."""
    ys, xs = np.mgrid[0:height, 0:width]
    radius = np.hypot(xs - width / 2.0, ys - height / 2.0)
    return np.clip(1.0 - radius / (0.3 * min(width, height)), 0.0, 1.0)


def _depth_file(tmp_path: Path, values: np.ndarray, name: str = "depth.png") -> str:
    path = tmp_path / name
    Image.fromarray((values * 255.0).astype(np.uint8)).save(path)
    return str(path)


def _blank() -> Image.Image:
    return Image.new("L", SIZE, 255)


def _draw(depth: str, **overrides: object) -> list[LineString]:
    settings = ReliefSettings(depth=depth, **overrides)  # type: ignore[arg-type]
    return relief_strokes(_blank(), settings, PX_PER_MM, 0.3)


def _points(strokes: list[LineString]) -> np.ndarray:
    return np.vstack([np.asarray(stroke.coords) for stroke in strokes])


def test_registered_with_its_settings() -> None:
    assert "relief" in list_pfms()
    fn, settings_model = get_pfm("relief")
    assert fn is relief_strokes
    assert settings_model is ReliefSettings
    assert "depth" in get_pfm_description("relief")


def test_flat_field_gives_straight_parallel_lines() -> None:
    field = np.zeros((100, 120))
    pieces = ridgelines(field, 10.0, 50.0, 0.0, 1.0)
    # rows 9.5, 19.5, ... 89.5 around the centre, plus -0.5 and 99.5 just past
    # the border, which relief_strokes clips away
    rows = sorted(round(piece[0][1], 6) for piece in pieces)
    assert rows == [-0.5 + 10.0 * k for k in range(11)]
    for piece in pieces:
        ys = {round(y, 6) for _, y in piece}
        assert len(ys) == 1
        xs = sorted(x for x, _ in piece)
        assert xs[0] <= 0.0
        assert xs[-1] >= 119.0


def test_lines_alternate_direction() -> None:
    pieces = ridgelines(np.zeros((60, 80)), 10.0, 0.0, 0.0, 1.0)
    directions = [np.sign(piece[-1][0] - piece[0][0]) for piece in pieces]
    assert all(a == -b for a, b in itertools.pairwise(directions))


def test_vertical_lines_at_ninety_degrees() -> None:
    pieces = ridgelines(np.zeros((60, 80)), 10.0, 0.0, 90.0, 1.0)
    assert pieces
    for piece in pieces:
        xs = np.array([x for x, _ in piece])
        assert np.ptp(xs) < 1e-6


def test_lines_behind_a_raised_block_are_hidden() -> None:
    """A tall wall across the page hides every flat line behind it."""
    field = np.zeros((100, 120))
    field[60:70, :] = 1.0
    flat = _points([LineString(p) for p in ridgelines(field, 4.0, 0.0, 0.0, 1.0)])
    assert (flat[:, 1] < 40.0).any()  # without lift the back lines show
    raised = ridgelines(field, 4.0, 200.0, 0.0, 1.0)
    shown = [(x, y) for piece in raised for x, y in piece if 0.0 <= y <= 99.0]
    behind = [y for _, y in shown if y < 40.0]
    assert not behind


def test_hidden_line_ends_meet_the_horizon() -> None:
    """A line partly hidden by a hill ends on the outline of the line in front."""
    field = np.zeros((80, 100))
    field[50:60, 40:60] = 1.0
    pieces = ridgelines(field, 5.0, 30.0, 0.0, 0.0)
    behind = [p for p in pieces if np.ptp([y for _, y in p]) < 1e-9 and 30.0 < p[0][1] < 50.0]
    assert len(behind) == 6  # three flat lines, each cut in two by the block
    for piece in behind:
        xs = sorted((piece[0][0], piece[-1][0]))
        if xs[0] < 1.0:
            assert 38.0 <= xs[1] <= 41.0
        else:
            assert 58.5 <= xs[0] <= 61.0
            assert xs[1] > 98.0


def test_background_false_draws_only_the_raised_parts() -> None:
    assert ridgelines(np.zeros((60, 80)), 10.0, 20.0, 0.0, 1.0, background=False) == []
    field = np.zeros((60, 80))
    field[20:40, 30:50] = 1.0
    pieces = ridgelines(field, 5.0, 10.0, 0.0, 1.0, background=False)
    assert pieces
    xs = np.array([x for piece in pieces for x, _ in piece])
    assert xs.min() >= 28.0
    assert xs.max() <= 52.0


def test_depth_bump_strokes_stay_inside_the_page(tmp_path: Path) -> None:
    depth = _depth_file(tmp_path, _bump())
    strokes = _draw(depth)
    assert strokes
    points = _points(strokes)
    assert points[:, 0].min() >= -1e-6
    assert points[:, 1].min() >= -1e-6
    assert points[:, 0].max() <= SIZE[0] - 1 + 1e-6
    assert points[:, 1].max() <= SIZE[1] - 1 + 1e-6


def test_depth_raises_the_lines(tmp_path: Path) -> None:
    depth = _depth_file(tmp_path, _bump())
    flat = _draw(depth, height=0.0)
    raised = _draw(depth, height=10.0)
    assert max(np.ptp(np.asarray(s.coords)[:, 1]) for s in flat) < 1e-6
    assert max(np.ptp(np.asarray(s.coords)[:, 1]) for s in raised) > 5.0 * PX_PER_MM


def test_same_settings_give_same_strokes(tmp_path: Path) -> None:
    depth = _depth_file(tmp_path, _bump())
    first = _draw(depth, seed=1)
    second = _draw(depth, seed=2)
    assert len(first) == len(second)
    assert all(a.equals_exact(b, 1e-9) for a, b in zip(first, second, strict=True))


def test_short_pieces_are_dropped(tmp_path: Path) -> None:
    depth = _depth_file(tmp_path, _bump())
    strokes = _draw(depth, min_length=3.0)
    assert all(stroke.length >= 3.0 * PX_PER_MM - 1e-6 for stroke in strokes)


def test_without_depth_dark_areas_are_raised() -> None:
    image = _blank()
    image.paste(0, (80, 60, 120, 100))
    field = height_field(image, ReliefSettings(), PX_PER_MM)
    assert field[80, 100] > 0.5
    assert field[5, 5] < 0.01
    strokes = relief_strokes(image, ReliefSettings(), PX_PER_MM, 0.3)
    assert max(np.ptp(np.asarray(s.coords)[:, 1]) for s in strokes) > PX_PER_MM


def test_thin_removes_whiskers(tmp_path: Path) -> None:
    values = np.zeros((SIZE[1], SIZE[0]))
    values[:, 100] = 1.0  # a one-pixel bright line
    values[0, 0] = 0.5  # keep the map from being a two-level image
    depth = _depth_file(tmp_path, values)
    kept = height_field(_blank(), ReliefSettings(depth=depth, thin=0.0, smooth=0.0), PX_PER_MM)
    removed = height_field(_blank(), ReliefSettings(depth=depth, smooth=0.0), PX_PER_MM)
    assert kept[:, 100].max() > 0.5
    assert removed[:, 100].max() < 0.1


def test_detail_boosts_small_forms(tmp_path: Path) -> None:
    values = 0.2 + 0.6 * _bump()
    values[78:82, 98:102] += 0.1  # a small nose on the hill
    depth = _depth_file(tmp_path, np.clip(values, 0.0, 1.0))

    def nose(detail: float) -> float:
        field = height_field(
            _blank(), ReliefSettings(depth=depth, detail=detail, smooth=0.0), PX_PER_MM
        )
        return float(field[80, 100] - field[80, 90])

    assert nose(2.0) > 1.5 * nose(0.0)


def test_edge_spreads_the_silhouette_step(tmp_path: Path) -> None:
    values = np.zeros((SIZE[1], SIZE[0]))
    values[40:120, 50:150] = 1.0
    values[0, 0] = 0.3
    depth = _depth_file(tmp_path, values)

    def steepest(edge: float) -> float:
        field = height_field(
            _blank(),
            ReliefSettings(depth=depth, edge=edge, detail=0.0, smooth=0.0, thin=0.0),
            PX_PER_MM,
        )
        return float(np.abs(np.diff(field, axis=0)).max())

    assert steepest(3.0) < 0.5 * steepest(0.0)


def test_stretch_flattens_the_background(tmp_path: Path) -> None:
    values = 0.3 + 0.7 * _bump()  # background at 0.3, not 0
    depth = _depth_file(tmp_path, values)
    stretched = height_field(_blank(), ReliefSettings(depth=depth, smooth=0.0), PX_PER_MM)
    plain = height_field(
        _blank(), ReliefSettings(depth=depth, stretch=False, detail=0.0, smooth=0.0), PX_PER_MM
    )
    assert stretched[2, 2] < 0.01
    assert stretched.max() > 0.9
    assert plain[2, 2] < 0.01  # load_depth already stretches the whole map


def test_mismatched_depth_map_is_rejected(tmp_path: Path) -> None:
    depth = _depth_file(tmp_path, np.zeros((50, 200)))
    with pytest.raises(DepthMapError):
        _draw(depth)


@pytest.mark.parametrize(
    "overrides",
    [
        {"spacing": 0.0},
        {"height": -1.0},
        {"angle": 91.0},
        {"detail": 11.0},
        {"detail_size": 0.0},
        {"edge": -1.0},
        {"thin": -0.5},
        {"smooth": -0.1},
        {"min_length": -1.0},
        {"line_threshold": 0.0},
        {"line_min": -1.0},
        {"busy": 1.5},
    ],
)
def test_invalid_settings_are_rejected(overrides: dict[str, float]) -> None:
    with pytest.raises(ValidationError):
        ReliefSettings(**overrides)  # type: ignore[arg-type]


def test_invalid_scale_is_rejected() -> None:
    with pytest.raises(ValueError, match="pixels_per_mm"):
        relief_strokes(_blank(), ReliefSettings(), 0.0, 0.3)
    with pytest.raises(ValueError, match="pen_width_mm"):
        relief_strokes(_blank(), ReliefSettings(), PX_PER_MM, -1.0)


def _ring_photo() -> Image.Image:
    """A light grey photo with a dark ring (an eye) in the middle."""
    ys, xs = np.mgrid[0 : SIZE[1], 0 : SIZE[0]]
    radius = np.hypot(xs - SIZE[0] / 2.0, ys - SIZE[1] / 2.0)
    light = np.where(np.abs(radius - 16.0) < 1.5, 0, 200).astype(np.uint8)
    return Image.fromarray(light)


def test_raised_strokes_follow_the_surface() -> None:
    """A flat stroke over a raised block is lifted by the same amount as the ridgelines."""
    field = np.zeros((100, 120))
    field[40:80, :] = 1.0
    _, horizons = _raise_lines(field, 4.0, 10.0, 0.0, 0.0, background=True)
    stroke = LineString([(20.0, 60.0), (100.0, 60.0)])
    pieces = raise_strokes([stroke], field, horizons, 10.0, 0.0)
    ys = np.array([y for piece in pieces for _, y in piece])
    assert ys.size
    assert np.allclose(ys, 50.0)
    flat = raise_strokes([stroke], np.zeros_like(field), horizons, 10.0, 0.0)
    assert flat == []  # the raised ridgelines in front hide it on a flat field


def test_raised_strokes_behind_a_wall_are_hidden() -> None:
    field = np.zeros((100, 120))
    field[60:70, :] = 1.0
    _, horizons = _raise_lines(field, 4.0, 200.0, 0.0, 1.0, background=True)
    behind = LineString([(10.0, 30.0), (110.0, 30.0)])
    assert raise_strokes([behind], field, horizons, 200.0, 1.0) == []
    in_front = LineString([(10.0, 90.0), (110.0, 90.0)])
    assert raise_strokes([in_front], field, horizons, 200.0, 1.0)


def test_lines_add_the_photo_features_on_the_subject(tmp_path: Path) -> None:
    depth = _depth_file(tmp_path, _bump())
    photo = _ring_photo()
    plain = relief_strokes(photo, ReliefSettings(depth=depth), PX_PER_MM, 0.3)
    lined = relief_strokes(photo, ReliefSettings(depth=depth, lines=True), PX_PER_MM, 0.3)
    assert len(lined) > len(plain)
    extra = [s for s in lined if not any(s.equals_exact(p, 1e-9) for p in plain)]
    ys = np.concatenate([np.asarray(s.coords)[:, 1] for s in extra])
    # The ring sits around row 80 on the hill's top: it is drawn raised.
    assert ys.mean() < SIZE[1] / 2.0 - 2.0 * PX_PER_MM


def test_lines_off_the_subject_are_dropped(tmp_path: Path) -> None:
    """With a depth map, a mark on the flat background gets no feature line."""
    hill_on_the_left = np.roll(_bump(), -SIZE[0] // 3, axis=1)
    depth = _depth_file(tmp_path, hill_on_the_left)
    photo = _ring_photo()
    plain = relief_strokes(photo, ReliefSettings(depth=depth), PX_PER_MM, 0.3)
    lined = relief_strokes(photo, ReliefSettings(depth=depth, lines=True), PX_PER_MM, 0.3)
    assert len(lined) == len(plain)


@pytest.mark.parametrize("size", [(1, 1), (1, 60), (60, 1)])
def test_one_pixel_wide_image_draws_nothing(size: tuple[int, int]) -> None:
    """No area to draw in, so no strokes (#397: GEOS raised on the empty clip rectangle)."""
    assert relief_strokes(Image.new("L", size, 0), ReliefSettings(), PX_PER_MM, 0.3) == []
