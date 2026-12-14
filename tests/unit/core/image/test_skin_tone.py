"""Tests for generic skin tone lifting and feature lines."""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw

from penpath.core.image.skin_tone import lift_skin_darkness, lift_skin_image, skin_feature_lines


def test_lift_keeps_only_darkest_share_visible() -> None:
    darkness = np.linspace(0.1, 0.9, 100).reshape(10, 10)
    skin = np.ones((10, 10), dtype=bool)
    lifted = lift_skin_darkness(darkness, skin, skin_share=0.2)
    flat = lifted.ravel()
    order = np.argsort(darkness.ravel())
    lifted_ordered = flat[order]
    assert np.all(lifted_ordered[:80] < 0.05)
    assert np.all(lifted_ordered[80:] >= 0.2)
    assert float(lifted_ordered[-1]) <= 0.6


def test_small_skin_patch_is_dropped() -> None:
    darkness = np.full((80, 80), 0.7)
    skin = np.zeros((80, 80), dtype=bool)
    skin[30:34, 30:34] = True
    lifted = lift_skin_darkness(darkness, skin, skin_share=0.2, skin_island_px=100.0)
    assert np.allclose(lifted, darkness)


def test_lift_skin_image_returns_light_skin_l_image() -> None:
    image = Image.new("L", (40, 40), 100)
    skin = np.zeros((40, 40), dtype=bool)
    skin[5:35, 5:35] = True
    out = lift_skin_image(image, skin, skin_share=0.15)
    assert out.mode == "L"
    values = np.asarray(out)
    assert values[5:35, 5:35].mean() > 180
    assert values[0, 0] == 100


def test_skin_feature_lines_find_eye_and_mouth() -> None:
    image = Image.new("L", (240, 240), 190)
    draw = ImageDraw.Draw(image)
    draw.ellipse((60, 70, 95, 90), fill=25)
    draw.arc((70, 130, 170, 180), 0, 180, fill=20, width=4)
    skin = np.zeros((240, 240), dtype=bool)
    skin[20:220, 20:220] = True
    lines = skin_feature_lines(image, skin, pixels_per_mm=2.0)
    assert lines
    assert all(line.length > 0 for line in lines)


def test_lift_skin_image_edge_ramp_blends_the_mask_boundary() -> None:
    image = Image.new("L", (80, 80), 80)
    skin = np.zeros((80, 80), dtype=bool)
    skin[20:60, 20:60] = True
    hard = np.asarray(lift_skin_image(image, skin, skin_share=0.15))
    soft = np.asarray(lift_skin_image(image, skin, skin_share=0.15, edge_ramp_px=2.0))
    assert soft[40, 40] > 180
    assert soft[40, 19] > 80  # just outside the mask gets partial lifting
    assert soft[40, 5] == 80  # far from the edge is unchanged
    assert int(soft[40, 20]) != int(hard[40, 20])
