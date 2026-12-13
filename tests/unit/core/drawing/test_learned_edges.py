"""Tests for the learned-edge experiment (#244): response masks and settings."""

from __future__ import annotations

import numpy as np
import pytest

from penpath.core.drawing.feature_lines import response_mask
from penpath.core.drawing.learned_edges import learned_edge_response
from penpath.core.drawing.pfm_pen_and_ink import PenAndInkSettings, feature_paths


class TestResponseMask:
    """Thresholding a learned response, with and without hysteresis."""

    def test_threshold_keeps_only_strong_pixels(self) -> None:
        response = np.array([[0.1, 0.5], [0.9, 0.2]])
        mask = response_mask(response, 0.4)
        assert mask.tolist() == [[False, True], [True, False]]

    def test_hysteresis_keeps_faint_parts_touching_strong_ones(self) -> None:
        response = np.array([[0.9, 0.4, 0.2, 0.4]])
        mask = response_mask(response, 0.8, weak=0.4)
        assert mask.tolist() == [[True, True, False, False]]


class TestEdgeModelSettings:
    """The ``edge_model`` setting accepts only the experiment's choices."""

    def test_defaults_to_xdog(self) -> None:
        assert PenAndInkSettings().edge_model == ""

    def test_rejects_unknown_model(self) -> None:
        with pytest.raises(ValueError, match="edge_model"):
            PenAndInkSettings(edge_model="hed")

    def test_unknown_model_name_raises_before_downloading(self) -> None:
        from PIL import Image

        with pytest.raises(ValueError, match="unknown edge model"):
            learned_edge_response(Image.new("RGB", (8, 8)), "hed")


class TestFeaturePathsWithResponse:
    """Feature lines can be traced from a learned response instead of XDoG."""

    def test_response_cross_becomes_paths(self) -> None:
        response = np.zeros((40, 40))
        response[20, 4:36] = 0.9
        response[4:36, 20] = 0.9
        light = np.ones((40, 40))
        subject = np.ones((40, 40), dtype=bool)
        paths = feature_paths(
            light, subject, None, PenAndInkSettings(), grid=2.0, edge_response=response
        )
        assert paths
        assert all(path.shape[1] == 2 for path in paths)
