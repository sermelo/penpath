"""Tests for feature-line extraction (XDoG, skeleton tracing, joining)."""

from __future__ import annotations

import numpy as np

from penpath.core.drawing.feature_lines import (
    drop_busy,
    join_lines,
    path_length,
    skeleton_paths,
    smooth_path,
    trace_skeleton,
    xdog_mask,
)


def _light_with_line(contrast: float = 0.6) -> np.ndarray:
    light = np.ones((60, 120))
    light[29:31, 20:100] = 1.0 - contrast
    return light


def test_xdog_finds_a_thin_dark_line_and_ignores_flat_paper() -> None:
    mask = xdog_mask(_light_with_line(), sigma=1.5, threshold=0.01)
    assert mask[30, 60]
    assert not mask[5:20].any()


def test_hysteresis_keeps_faint_parts_touching_strong_ones() -> None:
    light = np.ones((60, 120))
    light[29:31, 20:100] = 1.0 - np.linspace(0.6, 0.05, 80)  # fades out to the right
    plain = xdog_mask(light, sigma=1.5, threshold=0.03)
    whole = xdog_mask(light, sigma=1.5, threshold=0.03, weak=0.2)
    plain_end = max(np.nonzero(plain[30])[0])
    whole_end = max(np.nonzero(whole[30])[0])
    assert whole_end > plain_end + 10


def test_trace_skeleton_gives_one_path_per_branch() -> None:
    skeleton = np.zeros((20, 30), dtype=bool)
    skeleton[10, 2:28] = True  # a straight line
    paths = trace_skeleton(skeleton)
    assert len(paths) == 1
    assert path_length(paths[0]) == 25.0

    skeleton[2:10, 15] = True  # a branch makes a T junction
    branched = trace_skeleton(skeleton)
    assert len(branched) >= 3  # split at the junction (into short pieces around it)
    covered = {tuple(point) for path in branched for point in path.astype(int).tolist()}
    assert covered == set(zip(*np.nonzero(skeleton), strict=True))


def test_skeleton_paths_thin_a_thick_stroke() -> None:
    stroke = np.zeros((30, 60), dtype=bool)
    stroke[12:18, 5:55] = True
    paths = skeleton_paths(stroke)
    assert sum(path_length(path) for path in paths) > 40
    assert all(10 <= path[:, 0].mean() <= 20 for path in paths)


def test_join_lines_bridges_aligned_gaps_only() -> None:
    left = np.array([[10.0, 0.0], [10.0, 10.0]])
    right = np.array([[10.0, 13.0], [10.0, 20.0]])
    across = np.array([[13.0, 10.5], [25.0, 10.5]])  # starts near the gap but turns 90 degrees
    joined = join_lines([left, right, across], gap=4.0)
    assert len(joined) == 2
    longest = max(joined, key=path_length)
    assert path_length(longest) == 20.0


def test_smooth_path_keeps_ends() -> None:
    corner = np.array([[0.0, 0.0], [0.0, 10.0], [10.0, 10.0]])
    smoothed = smooth_path(corner)
    assert len(smoothed) > len(corner)
    assert np.array_equal(smoothed[0], corner[0])
    assert np.array_equal(smoothed[-1], corner[-1])


def test_drop_busy_removes_short_lines_in_crowded_areas() -> None:
    ink = np.zeros((40, 80), dtype=bool)
    ink[:, :40] = True  # left half crowded
    short_crowded = np.array([[20.0, 10.0], [20.0, 13.0]])
    short_clear = np.array([[20.0, 60.0], [20.0, 63.0]])
    long_crowded = np.array([[20.0, 5.0], [20.0, 35.0]])
    kept = drop_busy([short_crowded, short_clear, long_crowded], ink, 8, 0.5, 10)
    assert len(kept) == 2
    assert kept[0] is short_clear
    assert kept[1] is long_crowded
