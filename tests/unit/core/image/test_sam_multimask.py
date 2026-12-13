"""Tests for the multi-mask SAM protocol (#246 follow-up): prompt tensors."""

from __future__ import annotations

import pytest

from penpath.core.image.sam_multimask import _prompt_tensors, _transform_size


class TestTransformSize:
    def test_long_side_scales_to_1024(self) -> None:
        assert _transform_size((2000, 1000)) == (1024, 512)

    def test_portrait(self) -> None:
        assert _transform_size((1000, 2000)) == (512, 1024)


class TestPromptTensors:
    def test_points_scaled_to_1024_space(self) -> None:
        coords, labels = _prompt_tensors([(100.0, 50.0)], None, None, (200, 100))
        assert coords.shape == (1, 1, 2)
        assert coords[0, 0].tolist() == [512.0, 256.0]
        assert labels.tolist() == [[1.0]]

    def test_box_becomes_labels_2_3(self) -> None:
        _coords, labels = _prompt_tensors([], None, (0.0, 0.0, 10.0, 10.0), (200, 100))
        assert labels.tolist() == [[2.0, 3.0]]

    def test_out_of_bounds_rejected(self) -> None:
        with pytest.raises(ValueError, match="outside"):
            _prompt_tensors([(300.0, 0.0)], None, None, (200, 100))

    def test_label_mismatch_rejected(self) -> None:
        with pytest.raises(ValueError, match="same length"):
            _prompt_tensors([(1.0, 1.0)], [1, 0], None, (200, 100))
