"""Pens that would calibrate the same way share one calibration."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
import pytest
from PIL import Image

from penpath.core import convert
from penpath.core.coverage import measure_coverage
from penpath.core.drawing.flow_field import _Occupancy
from penpath.core.drawing.pfm_flow_hatch import (
    PALETTE_ANGLE_STEP_DEG,
    FlowHatchSettings,
    flow_hatch_strokes,
    with_angle_offset,
)

if TYPE_CHECKING:
    from shapely import LineString


@pytest.fixture
def calibrations(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Count calibrations, starting with none remembered."""
    calls: list[float] = []

    def calibrate(_draw: object, max_coverage: float, *_: object) -> float:
        calls.append(max_coverage)
        return 0.5

    monkeypatch.setattr(convert, "_CALIBRATIONS", {})
    monkeypatch.setattr(convert, "calibrate_darkness_scale", calibrate)
    return calls


def _draw(level: int, key: tuple[str, ...] | None, cap: float = 0.8, pen: float = 0.4) -> None:
    def nothing(_image: Image.Image) -> list[LineString]:
        return []

    image = Image.new("L", (20, 20), level)
    convert._draw_capped(image, nothing, cap, 3.0, pen, True, calibration_key=key)


def _key(settings: FlowHatchSettings) -> tuple[str, ...]:
    return convert._calibration_key(flow_hatch_strokes, settings, None, "canny")


def test_twelve_palette_pens_need_six_calibrations(calibrations: list[float]) -> None:
    for index in range(12):
        settings = with_angle_offset(FlowHatchSettings(), index * PALETTE_ANGLE_STEP_DEG)
        _draw(0, _key(settings))
    assert len(calibrations) == 6


def test_anything_that_changes_the_patch_calibrates_again(calibrations: list[float]) -> None:
    key = _key(FlowHatchSettings())
    _draw(0, key)
    _draw(0, key, cap=0.7)
    _draw(0, key, pen=0.8)
    _draw(0, _key(FlowHatchSettings(spacing=1.0)))
    _draw(0, convert._calibration_key(flow_hatch_strokes, FlowHatchSettings(), None, "fdog"))
    assert len(calibrations) == 5


def test_without_a_key_every_call_calibrates(calibrations: list[float]) -> None:
    _draw(0, None)
    _draw(0, None)
    assert len(calibrations) == 2


def test_a_blank_picture_is_not_calibrated(calibrations: list[float]) -> None:
    _draw(255, _key(FlowHatchSettings()))
    assert calibrations == []
    _draw(254, _key(FlowHatchSettings()))
    assert len(calibrations) == 1


def test_remembered_calibrations_are_bounded(
    calibrations: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(convert, "_MAX_CALIBRATIONS", 3)
    for index in range(10):
        _draw(0, (str(index),))
    assert len(calibrations) == 10
    assert len(convert._CALIBRATIONS) <= 3


@pytest.mark.parametrize("angle", [0.0, 45.0, 75.0])
def test_opposite_directions_ink_a_patch_alike(angle: float) -> None:
    # Rounding may move a line end (more so on Windows); calibration works to 2 %.
    patch = Image.new("L", (90, 90), 60)
    one, other = (
        measure_coverage(
            flow_hatch_strokes(patch, FlowHatchSettings(default_angle=a), 3.0, 0.4),
            (90, 90),
            3.0,
            0.4,
        )
        for a in (angle, angle + 180.0)
    )
    assert one > 0.3
    assert one == pytest.approx(other, abs=0.02)


def test_occupancy_marks_exactly_the_cells_within_the_radius() -> None:
    rng = np.random.default_rng(3)
    height, width = 23, 31
    grid = _Occupancy((height, width), 2.0, 6.0)
    x, y = rng.uniform(0, width - 1, 12), rng.uniform(0, height - 1, 12)
    radius = rng.uniform(0, 6.0, 12)
    grid.stamp(x, y, radius)
    cx, cy, cells = (x * 2 + 0.5).astype(int), (y * 2 + 0.5).astype(int), (radius * 2).astype(int)
    for row in range(2 * height + 1):
        for col in range(2 * width + 1):
            expected = bool(((cx - col) ** 2 + (cy - row) ** 2 <= cells**2).any())
            assert grid.taken(col / 2.0, row / 2.0) == expected
            many = grid.taken_many(np.array([col / 2.0]), np.array([row / 2.0]))
            assert bool(many[0]) == expected
    assert grid.taken(-1.0, 3.0)
    assert grid.taken(3.0, height + 1.0)
