"""Tests for depth maps and the depth_fade filter."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from penpath.core.image.depth import DepthMapError, load_depth, subject_mask
from penpath.core.image.filters import depth_fade
from penpath.core.image.pipeline import get_filter
from penpath.core.resolve import build_filter_pipeline


def _near_square(path: Path, size: int = 60, bits: int = 8) -> Path:
    """A depth map: far (black) everywhere, a near (white) square in the middle."""
    values = np.zeros((size, size))
    values[20:40, 20:40] = 1.0
    if bits == 16:
        Image.fromarray(np.rint(values * 65535).astype(np.uint16)).save(path)
    else:
        Image.fromarray(np.rint(values * 255).astype(np.uint8)).save(path)
    return path


def _grey(size: int = 60, level: int = 100, mode: str = "L") -> Image.Image:
    image = Image.new("L", (size, size), level)
    return image.convert(mode) if mode != "L" else image


@pytest.mark.parametrize("bits", [8, 16])
def test_load_depth_reads_and_stretches_to_0_1(tmp_path: Path, bits: int) -> None:
    depth = load_depth(_near_square(tmp_path / "d.png", bits=bits), (120, 120))
    assert depth.shape == (120, 120)
    assert depth.min() == pytest.approx(0.0)
    assert depth.max() == pytest.approx(1.0)
    assert depth[60, 60] == pytest.approx(1.0)
    assert depth[5, 5] == pytest.approx(0.0)


def test_load_depth_rejects_a_map_of_another_shape(tmp_path: Path) -> None:
    with pytest.raises(DepthMapError, match="does not match"):
        load_depth(_near_square(tmp_path / "d.png"), (120, 60))


def test_load_depth_reports_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(DepthMapError, match="cannot read"):
        load_depth(tmp_path / "missing.png", (10, 10))


def test_flat_depth_map_is_all_far(tmp_path: Path) -> None:
    path = tmp_path / "flat.png"
    Image.new("L", (10, 10), 128).save(path)
    assert not load_depth(path, (10, 10)).any()


def test_subject_mask_is_near_one_on_the_subject_and_zero_far() -> None:
    depth = np.zeros((90, 90))
    depth[30:60, 30:60] = 1.0
    mask = subject_mask(depth)
    assert mask[45, 45] > 0.95
    assert mask[5, 5] < 0.05


def test_depth_fade_lightens_only_the_far_part(tmp_path: Path) -> None:
    depth = _near_square(tmp_path / "d.png")
    result = np.asarray(depth_fade(_grey(), depth=str(depth), strength=0.6), dtype=float)
    before = 1.0 - 100 / 255
    assert 1.0 - result[30, 30] / 255 == pytest.approx(before, abs=0.02)
    assert 1.0 - result[3, 3] / 255 == pytest.approx(0.4 * before, abs=0.02)


def test_depth_fade_strength_zero_changes_nothing(tmp_path: Path) -> None:
    depth = _near_square(tmp_path / "d.png")
    image = _grey()
    assert np.array_equal(
        np.asarray(depth_fade(image, depth=str(depth), strength=0.0)), np.asarray(image)
    )


def test_depth_fade_keeps_mode_and_colour(tmp_path: Path) -> None:
    depth = _near_square(tmp_path / "d.png")
    result = depth_fade(_grey(mode="RGBA"), depth=str(depth))
    assert result.mode == "RGBA"
    assert result.getchannel("A").getextrema() == (255, 255)


def test_depth_fade_needs_a_depth_map() -> None:
    with pytest.raises(ValueError, match="needs a depth map"):
        depth_fade(_grey())


@pytest.mark.parametrize(
    ("strength", "softness"), [(-0.1, 0.03), (1.1, 0.03), (0.5, 0.0), (0.5, 0.6)]
)
def test_depth_fade_rejects_bad_settings(tmp_path: Path, strength: float, softness: float) -> None:
    depth = _near_square(tmp_path / "d.png")
    with pytest.raises(ValueError):
        depth_fade(_grey(), depth=str(depth), strength=strength, softness=softness)


def test_depth_fade_is_a_registered_filter_with_typed_params(tmp_path: Path) -> None:
    depth = _near_square(tmp_path / "d.png")
    assert get_filter("depth_fade") is depth_fade
    pipeline = build_filter_pipeline([f"depth_fade:depth={depth},strength=0.5"])
    step = pipeline.steps[0]
    assert step.kwargs == {"depth": str(depth), "strength": 0.5}
    assert pipeline.apply(_grey()).size == (60, 60)


def test_limit_slope_caps_a_jump() -> None:
    from penpath.core.image.depth import limit_slope

    step = np.zeros((40, 80))
    step[:, 40:] = 1.0
    limited = limit_slope(step, 0.05)
    grad_y, grad_x = np.gradient(limited)
    assert float(np.hypot(grad_x, grad_y).max()) <= 0.05 * 1.1
    # Only the capped slope of the one-pixel jump remains.
    assert 0.04 < limited[:, -1].mean() - limited[:, 0].mean() < 0.2


def test_limit_slope_keeps_gentle_relief() -> None:
    from penpath.core.image.depth import limit_slope

    rows, cols = np.mgrid[0:60, 0:60]
    bump = np.exp(-((rows - 30.0) ** 2 + (cols - 30.0) ** 2) / 200.0)  # slope < 0.05
    limited = limit_slope(bump, 0.5)
    assert np.allclose(limited - limited.min(), bump - bump.min(), atol=0.01)
