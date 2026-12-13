"""Tests for thin straight bars (window frames, mullions) inside picture elements (#278)."""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from numpy.typing import NDArray
from PIL import Image

from penpath.core.drawing.pfm_regions import RegionsSettings, regions_strokes
from penpath.core.drawing.thin_lines import ThinLine, carve_mask, find_thin_lines, pane_angle

GRID = 5.0
WIDTH = 1.2 * GRID
CONTRAST = 0.04


def _window(
    pane: float = 0.35, bar: float = 0.9, step_mm: float = 5.0, bar_mm: float = 0.6
) -> tuple[NDArray[np.float64], NDArray[np.intp], list[float], list[float]]:
    """A 40 x 60 mm window (bars ``bar_mm`` wide every ``step_mm``) on an 80 x 100 mm wall.

    Returns grey (0 - 1), elements (window 1, wall 0) and the bar centres
    in x and y, in grid pixels.
    """
    height, width = round(100 * GRID), round(80 * GRID)
    grey = np.full((height, width), 0.75)
    rng = np.random.default_rng(0)
    grey += rng.normal(0.0, 0.01, grey.shape)
    top, left = round(10 * GRID), round(10 * GRID)
    bottom, right = top + round(60 * GRID), left + round(40 * GRID)
    grey[top:bottom, left:right] = pane
    half = bar_mm * GRID / 2.0
    xs = [left + k * step_mm * GRID for k in range(1, round(40 / step_mm))]
    ys = [top + k * step_mm * GRID for k in range(1, round(60 / step_mm))]
    rows, cols = np.indices(grey.shape)
    inside = (rows >= top) & (rows < bottom) & (cols >= left) & (cols < right)
    for x in xs:
        grey[inside & (np.abs(cols - x) <= half)] = bar
    for y in ys:
        grey[inside & (np.abs(rows - y) <= half)] = bar
    elements = np.zeros(grey.shape, dtype=np.intp)
    elements[top:bottom, left:right] = 1
    return np.clip(grey, 0.0, 1.0), elements, xs, ys


def _direction(line: ThinLine) -> float:
    (x0, y0), (x1, y1) = line.start, line.end
    return math.degrees(math.atan2(y1 - y0, x1 - x0)) % 180.0


def _gap(first: float, second: float) -> float:
    gap = abs(first - second) % 180.0
    return min(gap, 180.0 - gap)


def test_light_bars_found_in_both_directions() -> None:
    grey, elements, xs, ys = _window()
    bars, angles = find_thin_lines(grey, elements, WIDTH, CONTRAST, GRID)
    vertical = [bar for bar in bars if _gap(_direction(bar), 90.0) < 3.0]
    horizontal = [bar for bar in bars if _gap(_direction(bar), 0.0) < 3.0]
    assert len(vertical) >= len(xs) - 1
    assert len(horizontal) >= len(ys) - 1
    assert all(bar.light for bar in bars)
    found_x = sorted((bar.start[0] + bar.end[0]) / 2.0 for bar in vertical)
    for x in xs:
        assert min(abs(x - fx) for fx in found_x) <= 1.5
    assert set(angles) == {1}
    assert _gap(angles[1], 45.0) < 5.0 or _gap(angles[1], 135.0) < 5.0


def test_bars_span_the_window() -> None:
    grey, elements, _, _ = _window()
    bars, _ = find_thin_lines(grey, elements, WIDTH, CONTRAST, GRID)
    vertical = [bar for bar in bars if _gap(_direction(bar), 90.0) < 3.0]
    lengths = [math.dist(bar.start, bar.end) / GRID for bar in vertical]
    assert np.median(lengths) > 45.0  # the window is 60 mm tall


def test_dark_bars_are_drawn_not_left_as_paper() -> None:
    grey, elements, _, _ = _window(pane=0.8, bar=0.15)
    bars, _ = find_thin_lines(grey, elements, WIDTH, CONTRAST, GRID)
    assert bars
    assert not any(bar.light for bar in bars)


def test_no_bars_in_texture_without_lines() -> None:
    rng = np.random.default_rng(1)
    grey = np.clip(0.6 + rng.normal(0.0, 0.15, (300, 300)), 0.0, 1.0)
    elements = np.zeros(grey.shape, dtype=np.intp)
    bars, angles = find_thin_lines(grey, elements, WIDTH, CONTRAST, GRID)
    assert bars == []
    assert angles == {}


def test_one_direction_is_not_a_grid() -> None:
    """Courses in one direction only (a wall, a fence) are left to the hatch."""
    grey, elements, _, ys = _window()
    top, left = round(10 * GRID), round(10 * GRID)
    grey[top : top + round(60 * GRID), left : left + round(40 * GRID)] = 0.35
    for y in ys:
        grey[round(y - 2) : round(y + 2), left : left + round(40 * GRID)] = 0.9
    bars, angles = find_thin_lines(grey, elements, WIDTH, CONTRAST, GRID)
    assert bars == []
    assert angles == {}


def test_long_band_is_skipped() -> None:
    """A cornice-like band with cross ticks is not taken for a window."""
    grey = np.full((200, 800), 0.75)
    elements = np.zeros(grey.shape, dtype=np.intp)
    elements[80:120, :] = 1
    grey[80:120, :] = 0.35
    for x in range(10, 800, 12):
        grey[80:120, x : x + 3] = 0.9
    grey[99:102, :] = 0.9
    grey[88:91, :] = 0.9
    grey[110:113, :] = 0.9
    _, angles = find_thin_lines(grey, elements, WIDTH, CONTRAST, GRID)
    assert 1 not in angles


def test_small_elements_are_skipped() -> None:
    grey, _, _, _ = _window()
    rows, cols = np.indices(grey.shape)
    tile = round(8 * GRID)  # 64 mm2 tiles, under the smallest element searched
    tiles = (rows // tile) * (grey.shape[1] // tile + 1) + cols // tile
    bars, _ = find_thin_lines(grey, tiles.astype(np.intp), WIDTH, CONTRAST, GRID)
    assert bars == []


@pytest.mark.parametrize(
    ("angles", "expected"),
    [([0.0], 45.0), ([90.0], 135.0), ([0.0, 90.0], 45.0), ([170.0, 80.0], 35.0)],
)
def test_pane_angle(angles: list[float], expected: float) -> None:
    assert _gap(pane_angle(angles), expected) < 1e-9


def test_carve_mask_band_width() -> None:
    line = ThinLine((10.0, 50.0), (90.0, 50.0), light=True)
    carved = carve_mask([line], (100, 100), 2.0)
    assert carved[50, 50] and carved[48, 50] and carved[52, 50]
    assert not carved[45, 50] and not carved[55, 50]
    assert not carve_mask([], (10, 10), 2.0).any()


def _photo(grey: NDArray[np.float64]) -> Image.Image:
    return Image.fromarray(np.rint(grey * 255.0).astype(np.uint8))


def _touches(strokes: list, xs: list[float], top: float, bottom: float, radius: float) -> int:
    """Hatch sample points within ``radius`` grid px of a vertical bar centre."""
    count = 0
    for stroke in strokes:
        coords = np.asarray(stroke.coords)
        for (x0, y0), (x1, y1) in itertools.pairwise(coords):
            for t in np.linspace(0.0, 1.0, 20):
                x, y = x0 + t * (x1 - x0), y0 + t * (y1 - y0)
                if top + 10 < y < bottom - 10 and min(abs(x - bx) for bx in xs) < radius:
                    count += 1
    return count


def test_regions_leaves_light_bars_as_paper() -> None:
    grey, _, xs, _ = _window()
    image = _photo(grey)
    top, bottom = 10 * GRID, 70 * GRID
    settings = {"colour": "", "seed": 3, "lines": False, "smooth": 0.0}
    with_bars = regions_strokes(image, RegionsSettings(**settings), GRID, 0.3)
    without = regions_strokes(image, RegionsSettings(**settings, thin=0.0), GRID, 0.3)
    assert _touches(with_bars, xs, top, bottom, 1.0) < 0.2 * _touches(without, xs, top, bottom, 1.0)


def test_regions_draws_dark_bars() -> None:
    grey, _, xs, _ = _window(pane=0.8, bar=0.15)
    image = _photo(grey)
    strokes = regions_strokes(image, RegionsSettings(colour="", seed=3, lines=False), GRID, 0.3)
    long_vertical = [
        stroke
        for stroke in strokes
        if stroke.length > 40 * GRID
        and _gap(
            math.degrees(
                math.atan2(
                    stroke.coords[-1][1] - stroke.coords[0][1],
                    stroke.coords[-1][0] - stroke.coords[0][0],
                )
            ),
            90.0,
        )
        < 3.0
    ]
    assert len(long_vertical) >= len(xs) - 1


def test_thin_settings_validated() -> None:
    with pytest.raises(ValueError, match="thin"):
        RegionsSettings(thin=-1.0)
    with pytest.raises(ValueError, match="thin_contrast"):
        RegionsSettings(thin_contrast=0.0)
    assert RegionsSettings(thin=0.0).thin == 0.0
