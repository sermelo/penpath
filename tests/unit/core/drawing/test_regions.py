"""Tests for splitting strokes by a subject mask (#255)."""

from __future__ import annotations

import numpy as np
import pytest
from shapely.geometry import LineString

from penpath.core.drawing.regions import split_by_mask


def _left_half(width: int = 40, height: int = 20) -> np.ndarray:
    mask = np.zeros((height, width), dtype=bool)
    mask[:, : width // 2] = True
    return mask


def test_a_stroke_across_the_edge_is_cut_into_one_piece_per_side() -> None:
    line = LineString([(2, 10), (38, 10)])
    inside = split_by_mask([line], _left_half(), keep_subject=True)
    outside = split_by_mask([line], _left_half(), keep_subject=False)
    assert len(inside) == 1 and len(outside) == 1
    assert max(x for x, _ in inside[0].coords) < 20
    assert min(x for x, _ in outside[0].coords) >= 19.5
    assert inside[0].length + outside[0].length == pytest.approx(36.0, abs=1.0)


def test_strokes_wholly_on_one_side_are_kept_or_dropped_unchanged() -> None:
    left = LineString([(2, 2), (10, 15)])
    right = LineString([(25, 2), (35, 15)])
    kept = split_by_mask([left, right], _left_half(), keep_subject=True)
    assert kept == [left]


def test_a_stroke_leaving_and_returning_gives_two_pieces() -> None:
    mask = np.ones((20, 40), dtype=bool)
    mask[:, 15:25] = False
    pieces = split_by_mask([LineString([(2, 10), (38, 10)])], mask, keep_subject=True)
    assert len(pieces) == 2


def test_points_outside_the_image_use_the_nearest_edge_pixel() -> None:
    pieces = split_by_mask([LineString([(-5, 5), (10, 5)])], _left_half(), keep_subject=True)
    assert len(pieces) == 1
