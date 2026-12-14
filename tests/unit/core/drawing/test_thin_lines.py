"""Tests for thin straight bars (window frames, mullions) inside picture elements (#278)."""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from numpy.typing import NDArray
from PIL import Image
from scipy import ndimage  # type: ignore[import-untyped]

from penpath.core.drawing.pfm_regions import (
    RegionsSettings,
    _frame,
    _split_by_windows,
    regions_strokes,
)
from penpath.core.drawing.thin_lines import (
    ThinLine,
    Window,
    carve_mask,
    find_thin_lines,
    pane_angle,
)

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
    bars, windows = find_thin_lines(grey, elements, WIDTH, CONTRAST, GRID)
    vertical = [bar for bar in bars if _gap(_direction(bar), 90.0) < 3.0]
    horizontal = [bar for bar in bars if _gap(_direction(bar), 0.0) < 3.0]
    assert len(vertical) >= len(xs) - 1
    assert len(horizontal) >= len(ys) - 1
    assert all(bar.light for bar in bars)
    found_x = sorted((bar.start[0] + bar.end[0]) / 2.0 for bar in vertical)
    for x in xs:
        assert min(abs(x - fx) for fx in found_x) <= 1.5
    assert len(windows) == 1
    assert (windows[0].mask == (elements == 1)).mean() > 0.99
    assert _gap(windows[0].angle, 45.0) < 5.0 or _gap(windows[0].angle, 135.0) < 5.0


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
    bars, windows = find_thin_lines(grey, elements, WIDTH, CONTRAST, GRID)
    assert bars == []
    assert windows == []


def test_one_direction_is_not_a_grid() -> None:
    """Courses in one direction only (a wall, a fence) are left to the hatch."""
    grey, elements, _, ys = _window()
    top, left = round(10 * GRID), round(10 * GRID)
    grey[top : top + round(60 * GRID), left : left + round(40 * GRID)] = 0.35
    for y in ys:
        grey[round(y - 2) : round(y + 2), left : left + round(40 * GRID)] = 0.9
    bars, windows = find_thin_lines(grey, elements, WIDTH, CONTRAST, GRID)
    assert bars == []
    assert windows == []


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
    _, windows = find_thin_lines(grey, elements, WIDTH, CONTRAST, GRID)
    assert windows == []


def _wall_chroma(elements: NDArray[np.intp], glass: NDArray[np.bool_]) -> NDArray[np.float64]:
    """Lab (a, b): reddish stone everywhere, bluish where ``glass``."""
    ab = np.zeros((*elements.shape, 2))
    ab[...] = (12.0, 10.0)
    ab[glass] = (0.0, -10.0)
    return ab


def _window_box() -> tuple[slice, slice]:
    top, left = round(10 * GRID), round(10 * GRID)
    return slice(top, top + round(60 * GRID)), slice(left, left + round(40 * GRID))


def test_window_cut_into_elements_is_found_whole() -> None:
    """Strips of a window too narrow for a grid each are found as the hole in their wall."""
    grey, elements, _, _ = _window()
    rows, cols = _window_box()
    strip = round(13 * GRID)
    for k in range(3):
        elements[rows, cols][:, k * strip : (k + 1) * strip] = 1 + k
    elements[rows, cols][:, 3 * strip :] = 3
    _, windows = find_thin_lines(grey, elements, WIDTH, CONTRAST, GRID)
    assert len(windows) == 1
    window = np.zeros(grey.shape, dtype=bool)
    window[rows, cols] = True
    assert (windows[0].mask == window).mean() > 0.99


def test_ring_of_the_walls_chroma_is_left_out() -> None:
    """An arch ring in the wall's stone, round the glass, is not part of the window."""
    grey, elements, _, _ = _window()
    rows, cols = _window_box()
    glass = np.zeros(grey.shape, dtype=bool)
    glass[rows, cols] = True
    ring = ndimage.binary_dilation(glass, iterations=round(4 * GRID)) & ~glass
    elements[ring] = 2
    grey[ring] = 0.6
    _, windows = find_thin_lines(
        grey, elements, WIDTH, CONTRAST, GRID, _wall_chroma(elements, glass)
    )
    assert len(windows) == 1
    assert not windows[0].mask[ring].any()
    assert windows[0].mask[glass].mean() > 0.99
    _, grey_only = find_thin_lines(grey, elements, WIDTH, CONTRAST, GRID)
    assert grey_only[0].mask[ring].mean() > 0.9  # without colour the ring cannot be told apart


def test_window_grows_over_glass_given_to_the_wall() -> None:
    """Glass given to the wall joins by chroma, but growth stops past the bars (#302).

    The window's outermost vertical bar is at 37 mm, its right edge at 40 mm.
    A 39-40 mm strip of glass belongs to the wall element; a same-chroma
    patch attached at 40-46 mm (a vent box beside the window) must not be
    grown over beyond a small sliver past the bars.
    """
    grey = np.full((round(100 * GRID), round(80 * GRID)), 0.75)
    top, left = round(10 * GRID), round(10 * GRID)
    bottom, right_edge = top + round(60 * GRID), left + round(40 * GRID)
    grey[top:bottom, left:right_edge] = 0.35
    rows, cols = np.indices(grey.shape)
    inside = (rows >= top) & (rows < bottom) & (cols >= left) & (cols < right_edge)
    for rel in (2, 7, 12, 17, 22, 27, 32, 37):
        grey[inside & (np.abs(cols - (left + rel * GRID)) <= 0.3 * GRID)] = 0.9
    for rel in range(2, 58, 5):
        grey[inside & (np.abs(rows - (top + rel * GRID)) <= 0.3 * GRID)] = 0.9
    glass = np.zeros(grey.shape, dtype=bool)
    glass[top:bottom, left:right_edge] = True
    strip = glass.copy()
    strip[:, : left + round(39 * GRID)] = False
    # Glass above the first horizontal bar (at 7 mm here) given to the wall:
    # growth may reach 6 mm above the bars, into the arch (#302 review).
    topstrip = glass.copy()
    topstrip[top + round(6 * GRID) :, :] = False
    patch = np.zeros(grey.shape, dtype=bool)
    patch[top:bottom, right_edge : right_edge + round(6 * GRID)] = True
    grey[patch] = 0.35
    elements = np.zeros(grey.shape, dtype=np.intp)
    elements[glass & ~strip & ~topstrip] = 1
    ab = np.zeros((*grey.shape, 2))
    ab[...] = (12.0, 10.0)
    ab[glass | patch] = (0.0, -10.0)
    _, before = find_thin_lines(grey, elements, WIDTH, CONTRAST, GRID)
    assert not before[0].mask[strip].any()
    assert not before[0].mask[topstrip].any()
    _, after = find_thin_lines(grey, elements, WIDTH, CONTRAST, GRID, ab)
    assert after[0].mask[strip].mean() > 0.9
    assert after[0].mask[topstrip].mean() > 0.5
    # Only the sliver within 2 mm past the bars (40-41 mm of the 40-46 mm patch).
    assert after[0].mask[patch].mean() < 0.3
    assert not after[0].mask[~ndimage.binary_dilation(glass | patch, iterations=2)].any()


def test_a_few_crossing_strokes_are_no_window() -> None:
    """Three bars each way (a badge, a sign) is too few: a window has a longer run of panes."""
    grey = np.full((round(60 * GRID), round(60 * GRID)), 0.75)
    elements = np.zeros(grey.shape, dtype=np.intp)
    inside = (slice(round(10 * GRID), round(50 * GRID)),) * 2
    elements[inside] = 1
    grey[inside] = 0.35
    for k in (1, 2, 3):
        at = round((10 + 10 * k) * GRID)
        grey[inside[0], at - 1 : at + 2] = 0.9
        grey[at - 1 : at + 2, inside[1]] = 0.9
    bars, windows = find_thin_lines(grey, elements, WIDTH, CONTRAST, GRID)
    assert bars == []
    assert windows == []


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


def _closed_strokes(strokes: list) -> list:
    return [
        stroke
        for stroke in strokes
        if stroke.length > 100 * GRID and np.allclose(stroke.coords[0], stroke.coords[-1])
    ]


def test_regions_draws_the_window_frame() -> None:
    grey, _, _, _ = _window(pane=0.45, bar=0.1)
    image = _photo(grey)
    settings = {"colour": "", "seed": 3, "lines": False}
    frames = _closed_strokes(regions_strokes(image, RegionsSettings(**settings), GRID, 0.3))
    # The outline plus its inner band passes (#302): several closed strokes,
    # the outermost still on the window's edge.
    assert len(frames) >= 2
    xs, ys = np.asarray(frames[0].coords).T
    rows, cols = _window_box()
    assert abs(xs.min() - cols.start) < 2.0 and abs(xs.max() - cols.stop) < 2.0
    assert abs(ys.min() - rows.start) < 2.0 and abs(ys.max() - rows.stop) < 2.0
    without = regions_strokes(image, RegionsSettings(**settings, frames=False), GRID, 0.3)
    assert _closed_strokes(without) == []


def test_split_by_windows() -> None:
    parts = np.array([[0, 0, 1, 1], [0, 0, 1, 1]], dtype=np.intp)
    mask = np.array([[False, True, True, False], [False, True, True, False]])
    split, pane_of = _split_by_windows(parts, [Window(mask, 30.0)])
    assert int(split.max()) + 1 == 4
    assert len({int(v) for v in split[mask]}) == 2
    assert sorted(pane_of) == [-1, -1, 0, 0]
    assert all(pane_of[int(v)] == 0 for v in split[mask])
    same, none = _split_by_windows(parts, [])
    assert same is parts
    assert none == [-1, -1]


def test_frame_is_a_solid_band() -> None:
    """The frame is the outline plus inner outlines one pen width apart (#302)."""
    mask = np.zeros((round(60 * GRID), round(40 * GRID)), dtype=bool)
    mask[round(10 * GRID) : round(50 * GRID), round(10 * GRID) : round(30 * GRID)] = True
    rings = _frame(mask, 0.3, 1.2)
    assert len(rings) >= 3
    assert len(_frame(mask, 0.3, 0.0)) == 1  # a zero band is the single outline line
    for ring in rings:
        assert np.allclose(ring[0], ring[-1])
    widths = [ring[:, 0].max() - ring[:, 0].min() for ring in rings]
    assert widths == sorted(widths, reverse=True)


def test_thin_settings_validated() -> None:
    with pytest.raises(ValueError, match="thin"):
        RegionsSettings(thin=-1.0)
    with pytest.raises(ValueError, match="thin_contrast"):
        RegionsSettings(thin_contrast=0.0)
    assert RegionsSettings(thin=0.0).thin == 0.0
