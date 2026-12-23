"""Tests for the Wavefront PFM (a front that slows down in the dark)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw
from pydantic import ValidationError
from shapely import LineString, STRtree

from penpath.api import convert
from penpath.core.drawing.pfm_wavefront import (
    WavefrontSettings,
    arrival_times,
    wavefront_strokes,
    with_start_offset,
)

PX_PER_MM = 4.0


def _grey(level: int, size: tuple[int, int] = (120, 80)) -> Image.Image:
    return Image.new("L", size, level)


def _spot() -> Image.Image:
    image = _grey(255, (160, 160))
    ImageDraw.Draw(image).ellipse((50, 50, 110, 110), fill=0)
    return image


def _draw(image: Image.Image, **overrides: object) -> list[LineString]:
    settings = WavefrontSettings(**overrides)  # type: ignore[arg-type]
    return wavefront_strokes(image, settings, PX_PER_MM, 0.4)


def test_times_from_an_edge_are_exact() -> None:
    sources = np.zeros((20, 30), dtype=np.bool_)
    sources[:, 0] = True
    times = arrival_times(np.full((20, 30), 0.5), sources)
    assert np.allclose(times, np.arange(30) * 0.5)


def test_times_from_a_point_are_round() -> None:
    sources = np.zeros((101, 101), dtype=np.bool_)
    sources[50, 50] = True
    ys, xs = np.mgrid[:101, :101]
    error = arrival_times(np.ones((101, 101)), sources) - np.hypot(ys - 50, xs - 50)
    assert np.abs(error).max() < 1.5


def test_front_goes_round_a_slow_wall() -> None:
    slowness = np.ones((60, 60))
    slowness[:40, 30] = 1000.0
    sources = np.zeros((60, 60), dtype=np.bool_)
    sources[10, 10] = True
    # Down to the gap at row 40 and back up: far longer than the straight 40.
    straight, detour = 40.0, np.hypot(30, 20) + np.hypot(30, 20)
    time = arrival_times(slowness, sources)[10, 50]
    assert straight * 1.5 < time < detour * 1.05


@pytest.mark.parametrize(("start", "axis"), [("left", 0), ("right", 0), ("top", 1), ("bottom", 1)])
def test_white_paper_gives_straight_even_lines(start: str, axis: int) -> None:
    lines = _draw(_grey(255), start=start, line_spacing=2.0)
    places = []
    for line in lines:
        across = np.asarray(line.coords)[:, axis]
        assert np.ptp(across) < 1e-6
        places.append(across[0])
    assert np.allclose(np.abs(np.diff(places)), 2.0 * PX_PER_MM, rtol=0.01)
    assert (places[0] < places[-1]) == (start in ("left", "top"))


def test_black_spacing_follows_the_pen() -> None:
    xs = [line.coords[0][0] for line in _draw(_grey(0))]
    assert np.allclose(np.diff(xs), 1.25 * 0.4 * PX_PER_MM, rtol=0.01)


def test_darker_means_more_ink() -> None:
    lengths = [sum(line.length for line in _draw(_grey(level))) for level in (255, 160, 90, 0)]
    assert lengths == sorted(lengths)
    assert lengths[-1] > 3.0 * lengths[0]


def test_lines_bend_round_a_dark_spot() -> None:
    bent = max(np.ptp(np.asarray(line.coords)[:, 0]) for line in _draw(_spot()))
    assert bent > 20


def test_lines_do_not_cross_and_stay_inside() -> None:
    for start in ("left", "point"):
        lines = _draw(_spot(), start=start)
        pairs = STRtree(lines).query(lines, predicate="intersects")
        assert np.all(pairs[0] == pairs[1])
        for line in lines:
            low_x, low_y, high_x, high_y = line.bounds
            assert min(low_x, low_y) >= 0 and max(high_x, high_y) <= 159


def test_point_start_gives_rings() -> None:
    ring = _draw(_grey(255, (160, 160)), start="point")[1]
    assert ring.coords[0] == ring.coords[-1]
    assert ring.centroid.x == pytest.approx(79.5, abs=1.0)


def test_skip_white_draws_only_the_dark_part() -> None:
    assert _draw(_grey(255), skip_white=True) == []
    lines = _draw(_spot(), skip_white=True)
    assert lines
    for line in lines:
        low_x, low_y, high_x, high_y = line.bounds
        assert min(low_x, low_y) > 35 and max(high_x, high_y) < 125


def test_min_length_drops_short_lines() -> None:
    lines = _draw(_spot(), min_length=10.0)
    assert all(line.length >= 10.0 * PX_PER_MM for line in lines)


def test_same_input_same_lines() -> None:
    assert _draw(_spot()) == _draw(_spot())


def test_tiny_image_gives_nothing() -> None:
    assert _draw(_grey(0, (1, 5))) == []


def test_spacing_order_is_checked() -> None:
    with pytest.raises(ValidationError, match="min_spacing"):
        WavefrontSettings(line_spacing=1.0, min_spacing=2.0)


def test_palette_pens_start_at_the_next_edge() -> None:
    settings = WavefrontSettings()
    starts = [with_start_offset(settings, i).start for i in range(5)]
    assert starts == ["left", "top", "right", "bottom", "left"]
    assert with_start_offset(WavefrontSettings(start="point"), 1).start == "point"


def test_conversion_keeps_the_curves(tmp_path: Path) -> None:
    """The geometry step must not cut rings into facets (its 0.1 mm is ~0.4 mm)."""
    photo = tmp_path / "white.png"
    _grey(255, (300, 300)).save(photo)
    drawing = convert(photo, pfm="wavefront", settings={"start": "point"})
    ring = max(
        (line for line in drawing.strokes_by_pen[0] if line.is_ring), key=lambda line: line.length
    )
    points = np.asarray(ring.coords)
    radius = np.hypot(*(points - points[:-1].mean(axis=0)).T)
    turns = len(points) - 1
    # Sagitta of a facet of a circle with that many sides, in millimetres.
    scale = drawing.image_placement.width / 300
    assert radius.mean() * scale * (1 - np.cos(np.pi / turns)) < 0.06
