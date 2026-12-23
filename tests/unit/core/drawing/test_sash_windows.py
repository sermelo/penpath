"""Windows with few bars, and brick that looks like a grid of bars (#317)."""

from __future__ import annotations

import math

import numpy as np
import pytest
from numpy.typing import NDArray

from penpath.core.drawing.sash_windows import find_sash_windows
from penpath.core.drawing.thin_lines import find_thin_lines

GRID = 5.0


def _mm(value: float) -> int:
    return round(value * GRID)


def _wall(level: float = 0.6, seed: int = 0) -> NDArray[np.float64]:
    noise = np.random.default_rng(seed).normal(0.0, 0.004, (_mm(90), _mm(80)))
    return np.clip(level + noise, 0.0, 1.0)


def _sash(
    grey: NDArray[np.float64],
    pane: float,
    frame: float | None = 0.85,
    columns: int = 1,
) -> tuple[slice, slice]:
    """Paint a 24 x 40 mm window with two rows of panes; return where its glass is."""
    top, left, bottom, right = _mm(20), _mm(25), _mm(60), _mm(49)
    rail = frame if frame is not None else 0.6
    if frame is not None:
        edge = _mm(2.0)
        grey[top - edge : bottom + edge, left - edge : right + edge] = frame
    grey[top:bottom, left:right] = pane
    half = _mm(1.4) // 2
    middle = (top + bottom) // 2
    grey[middle - half : middle + half, left:right] = rail
    for column in range(1, columns):
        x = left + column * (right - left) // columns
        grey[top:bottom, x - half : x + half] = rail
    return slice(top, bottom), slice(left, right)


@pytest.mark.parametrize(("pane", "frame"), [(0.2, 0.85), (0.2, None), (0.9, 0.35)])
def test_two_pane_sash_is_found(pane: float, frame: float | None) -> None:
    grey = _wall()
    glass = _sash(grey, pane, frame)
    windows = find_sash_windows(grey, GRID)
    assert len(windows) == 1
    truth = np.zeros(grey.shape, dtype=bool)
    truth[glass] = True
    mask = windows[0].mask
    assert (mask & truth).sum() / (mask | truth).sum() > 0.85


def test_the_rail_runs_across_the_window() -> None:
    grey = _wall()
    _sash(grey, 0.2)
    ((start, end, light),) = find_sash_windows(grey, GRID)[0].rails
    assert light
    assert math.dist(start, end) > _mm(20)
    assert abs(start[1] - end[1]) < 2.0
    assert start[1] == pytest.approx(_mm(40), abs=2.0)


def test_a_dark_rail_between_light_blinds_is_not_light() -> None:
    grey = _wall()
    _sash(grey, 0.9, 0.35)
    assert [rail[2] for rail in find_sash_windows(grey, GRID)[0].rails] == [False]


def test_four_panes_are_one_window() -> None:
    grey = _wall()
    _sash(grey, 0.2, columns=2)
    windows = find_sash_windows(grey, GRID)
    assert len(windows) == 1
    assert len(windows[0].rails) >= 3


def test_stone_blocks_like_their_wall_are_no_window() -> None:
    grey = _wall()
    for y in range(0, 90, 10):
        grey[_mm(y) : _mm(y) + 3] = 0.35
        for x in range(0, 80, 20):
            shift = 10 if (y // 10) % 2 else 0
            grey[_mm(y) : _mm(y + 10), _mm(x + shift) : _mm(x + shift) + 3] = 0.35
    assert find_sash_windows(grey, GRID) == []


def test_panes_between_a_light_and_a_dark_side_are_no_window() -> None:
    grey = _wall()
    grey[:, : _mm(37)] = 0.9
    grey[:, _mm(37) :] = 0.1
    _sash(grey, 0.5, None)
    assert find_sash_windows(grey, GRID) == []


def test_a_shaded_sill_is_forgiven_only_for_dark_glass() -> None:
    dark = _wall()
    _sash(dark, 0.2, None)
    dark[_mm(60) :] = 0.28
    light = _wall()
    _sash(light, 0.9, None)
    light[_mm(60) :] = 0.82
    assert len(find_sash_windows(dark, GRID)) == 1
    assert find_sash_windows(light, GRID) == []


def test_single_pane_and_blank_or_tiny_pictures() -> None:
    grey = _wall()
    grey[_mm(20) : _mm(60), _mm(25) : _mm(49)] = 0.2
    assert find_sash_windows(grey, GRID) == []
    assert find_sash_windows(np.ones((60, 60)), GRID) == []
    assert find_sash_windows(np.ones((1, 40)), GRID) == []


def _mixed_frame(grey: NDArray[np.float64], left: int) -> None:
    """Paint a sash whose frame is light above and left, and in shadow below and right."""
    top, bottom, right, edge = _mm(20), _mm(50), left + _mm(14), _mm(3)
    grey[top - edge : bottom + edge, left - edge : right + edge] = 0.75
    grey[bottom : bottom + edge, left - edge : right + edge] = 0.25
    grey[top - edge : bottom + edge, right : right + edge] = 0.25
    grey[top:bottom, left:right] = 0.5
    grey[_mm(34) : _mm(36), left:right] = 0.25


def test_a_mixed_frame_counts_only_when_the_window_repeats() -> None:
    one = _wall(0.5)
    _mixed_frame(one, _mm(10))
    assert find_sash_windows(one, GRID) == []
    two = one.copy()
    _mixed_frame(two, _mm(45))
    assert len(find_sash_windows(two, GRID)) == 2


def test_the_wall_past_a_wide_frame_sets_a_large_window_off() -> None:
    grey = _wall(0.6)
    grey[_mm(12) : _mm(78), _mm(12) : _mm(68)] = 0.26  # a frame about as dark as the glass
    grey[_mm(19) : _mm(71), _mm(19) : _mm(61)] = 0.2
    grey[_mm(44) : _mm(46), _mm(19) : _mm(61)] = 0.35
    assert len(find_sash_windows(grey, GRID)) == 1


def _barred(grey: NDArray[np.float64], bars: int) -> tuple[slice, slice]:
    """Paint a dark window with ``bars`` thin light bars upright and four across."""
    where = slice(_mm(20), _mm(60)), slice(_mm(20), _mm(62))
    grey[where] = 0.1
    for k in range(1, bars + 1):
        x = _mm(20) + k * _mm(42) // (bars + 1)
        grey[where[0], x - 1 : x + 2] = 0.6
    for k in range(1, 5):
        y = _mm(20) + k * _mm(8)
        grey[y - 1 : y + 2, where[1]] = 0.6
    return where


def test_a_barred_window_merged_into_its_wall_is_found_by_its_dark_patch() -> None:
    grey = np.pad(_wall(), _mm(60), constant_values=0.6)  # the bars span little of the wall
    inner = grey[_mm(60) : -_mm(60), _mm(60) : -_mm(60)]
    where = _barred(inner, 6)
    # One element for the whole picture, and colour, so no run candidates are tried.
    ab = np.zeros((*grey.shape, 2))
    ab[..., 0] = 10.0
    _, windows = find_thin_lines(grey, np.zeros(grey.shape, dtype=np.intp), 6.0, 0.04, GRID, ab)
    assert len(windows) == 1
    truth = np.zeros(grey.shape, dtype=bool)
    truth[_mm(60) : -_mm(60), _mm(60) : -_mm(60)][where] = True
    mask = windows[0].mask
    assert (mask & truth).sum() / (mask | truth).sum() > 0.9


def test_a_plain_dark_patch_is_no_window() -> None:
    grey = _wall()
    grey[_mm(20) : _mm(60), _mm(20) : _mm(62)] = 0.1
    ab = np.full((*grey.shape, 2), 10.0)
    _, windows = find_thin_lines(grey, np.zeros(grey.shape, dtype=np.intp), 6.0, 0.04, GRID, ab)
    assert windows == []


def test_regions_bar_search_reports_the_sash_window() -> None:
    grey = _wall()
    _sash(grey, 0.2)
    bars, windows = find_thin_lines(grey, np.zeros(grey.shape, dtype=np.intp), 6.0, 0.04, GRID)
    assert len(windows) == 1
    assert len(bars) == 1
    assert windows[0].angle == pytest.approx(45.0, abs=3.0)


def _panel(texture: float) -> tuple[NDArray[np.float64], NDArray[np.intp]]:
    """Five by four bars over panes that are plain or as busy as brick."""
    rng = np.random.default_rng(1)
    grey, elements = _wall(0.75), np.zeros((_mm(90), _mm(80)), dtype=np.intp)
    area = (slice(_mm(20), _mm(60)), slice(_mm(20), _mm(60)))
    speckle = np.kron(rng.choice([-1.0, 1.0], (_mm(40) // 2, _mm(40) // 2)), np.ones((2, 2)))
    grey[area] = 0.45 + texture * speckle
    for k in range(1, 5):
        grey[_mm(20 + 8 * k) - 1 : _mm(20 + 8 * k) + 2, area[1]] = 0.95
        grey[area[0], _mm(20 + 8 * k) - 1 : _mm(20 + 8 * k) + 2] = 0.95
    elements[area] = 1
    return np.clip(grey, 0.0, 1.0), elements


def test_a_grid_over_busy_panes_is_brick() -> None:
    for texture, expected in ((0.0, 1), (0.2, 0)):
        grey, elements = _panel(texture)
        _, windows = find_thin_lines(grey, elements, 6.0, 0.04, GRID)
        assert len(windows) == expected, texture
