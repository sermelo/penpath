"""Tests for the shared orientation field (structure tensor directions)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from penpath.core.drawing.flow_field import (
    OrientationField,
    orientation_field,
    structure_tensor,
    tensor_orientation,
)


def _axis_error(a: float, b: float) -> float:
    """Smallest difference between two undirected angles, radians."""
    d = abs(a - b) % math.pi
    return min(d, math.pi - d)


def _rings(size: int = 121) -> np.ndarray:
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float64)
    radius = np.hypot(xx - size // 2, yy - size // 2)
    return 0.5 + 0.5 * np.sin(radius / 3.0)


class TestStructureTensor:
    def test_shapes_and_symmetry(self) -> None:
        jxx, jyy, jxy = structure_tensor(_rings(), 2.0)
        assert jxx.shape == jyy.shape == jxy.shape == (121, 121)
        assert np.all(jxx >= 0.0) and np.all(jyy >= 0.0)
        # Cauchy-Schwarz: the smoothed tensor stays positive semi-definite.
        assert np.all(jxx * jyy - jxy * jxy >= -1e-12)

    def test_flat_image_has_zero_coherence(self) -> None:
        angle, coherence = tensor_orientation(*structure_tensor(np.full((40, 40), 0.3), 2.0))
        assert np.all(coherence == 0.0)
        assert np.all((angle >= 0.0) & (angle < math.pi))


class TestOrientationField:
    @pytest.mark.parametrize("stripe_axis", ["vertical", "horizontal"])
    def test_stripes_give_their_direction(self, stripe_axis: str) -> None:
        _, xx = np.mgrid[0:80, 0:80].astype(np.float64)
        darkness = 0.5 + 0.5 * np.sin(xx / 2.0)
        expected = math.pi / 2.0  # vertical stripes: lines run along y
        if stripe_axis == "horizontal":
            darkness = darkness.T
            expected = 0.0
        field = orientation_field(darkness, 2.0)
        centre = field.angle[20:60, 20:60]
        assert max(_axis_error(float(a), expected) for a in centre.ravel()) < math.radians(3)
        assert float(field.coherence[20:60, 20:60].min()) > 0.9

    def test_rings_follow_the_circles(self) -> None:
        size = 121
        field = orientation_field(_rings(size), 2.0)
        errors = []
        for y in range(10, size - 10, 7):
            for x in range(10, size - 10, 7):
                dx, dy = x - size // 2, y - size // 2
                if math.hypot(dx, dy) < 12:
                    continue
                tangent = math.atan2(dy, dx) + math.pi / 2.0
                errors.append(_axis_error(float(field.angle[y, x]), tangent))
        assert np.mean(errors) < math.radians(8)

    def test_no_fill_flat_area_gets_default_angle(self) -> None:
        field = orientation_field(np.full((50, 50), 0.4), 2.0, default_angle=math.radians(30))
        assert np.allclose(field.angle, math.radians(30))
        assert np.all(field.confidence == 0.0)

    def test_fill_carries_direction_into_flat_area(self) -> None:
        _, xx = np.mgrid[0:100, 0:160].astype(np.float64)
        darkness = np.where(xx < 60, 0.5 + 0.5 * np.sin(xx / 2.0), 0.5)
        plain = orientation_field(darkness, 2.0, default_angle=0.0)
        filled = orientation_field(darkness, 2.0, fill_sigma_px=40.0, default_angle=0.0)
        probe = (50, 85)  # flat, 25 px from the stripes
        assert _axis_error(float(plain.angle[probe]), 0.0) < math.radians(1)
        assert _axis_error(float(filled.angle[probe]), math.pi / 2.0) < math.radians(10)
        assert 0.0 < float(filled.confidence[probe]) <= 1.0
        # Far from the stripes the confidence drops towards the default.
        assert float(filled.confidence[50, 159]) < float(filled.confidence[probe])

    def test_direction_interpolates_across_zero_and_pi(self) -> None:
        angle = np.array([[math.radians(2), math.radians(178)]])
        field = OrientationField(angle=angle, coherence=np.ones_like(angle), confidence=angle * 0)
        dx, dy = field.direction(0.5, 0.0)
        assert math.isclose(math.hypot(dx, dy), 1.0)
        assert _axis_error(math.atan2(dy, dx), 0.0) < math.radians(1)

    def test_direction_clamps_outside_points(self) -> None:
        field = orientation_field(np.full((10, 10), 0.4), 1.0, default_angle=math.pi / 2)
        dx, dy = field.direction(-5.0, 50.0)
        assert abs(dx) < 1e-9 and math.isclose(abs(dy), 1.0)
