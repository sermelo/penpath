"""Tests for the shade filter (shading by the depth map's form)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from penpath.core.image.filters import shade, shade_relief
from penpath.core.image.pipeline import get_filter
from penpath.core.resolve import build_filter_pipeline

SIZE = 80


def _dome(size: int = SIZE) -> np.ndarray:
    """Depth of a dome in the middle of a flat background (near = 1)."""
    yy, xx = np.mgrid[0:size, 0:size]
    r = np.hypot(xx - size / 2, yy - size / 2) / (size / 3)
    return np.clip(1.0 - r**2, 0.0, 1.0) ** 0.5


def _save(depth: np.ndarray, path: Path) -> Path:
    Image.fromarray(np.rint(depth * 65535).astype(np.uint16)).save(path)
    return path


def _grey(level: int = 160, mode: str = "L") -> Image.Image:
    image = Image.new("L", (SIZE, SIZE), level)
    return image.convert(mode) if mode != "L" else image


def test_flat_depth_gives_no_shading() -> None:
    assert np.allclose(shade_relief(np.full((20, 20), 0.5)), 0.0)


def test_side_turned_away_from_the_light_is_darker() -> None:
    shading = shade_relief(_dome(), azimuth=270.0)  # light from the left
    row = SIZE // 2
    left, right = shading[row, SIZE // 2 - 15], shading[row, SIZE // 2 + 15]
    assert left < 0.0 < right


def test_light_direction_follows_the_compass() -> None:
    from_top = shade_relief(_dome(), azimuth=0.0)
    column = SIZE // 2
    assert from_top[SIZE // 2 - 15, column] < 0.0 < from_top[SIZE // 2 + 15, column]


def test_higher_relief_gives_stronger_shading() -> None:
    low = shade_relief(_dome(), height=0.1)
    high = shade_relief(_dome(), height=0.8)
    assert np.abs(high).mean() > np.abs(low).mean()


def test_shade_darkens_the_shadow_side_and_lightens_the_lit_side(tmp_path: Path) -> None:
    depth = _save(_dome(), tmp_path / "d.png")
    result = np.asarray(shade(_grey(), depth=str(depth), azimuth=270.0), dtype=float)
    row = SIZE // 2
    assert result[row, SIZE // 2 - 15] > 160 > result[row, SIZE // 2 + 15]


def test_shade_leaves_the_background_alone_by_default(tmp_path: Path) -> None:
    depth = _save(_dome(), tmp_path / "d.png")
    result = np.asarray(shade(_grey(), depth=str(depth)), dtype=float)
    assert result[2, 2] == 160


def test_shade_strength_zero_changes_nothing(tmp_path: Path) -> None:
    depth = _save(_dome(), tmp_path / "d.png")
    image = _grey()
    assert np.array_equal(np.asarray(shade(image, depth=str(depth), strength=0.0)), image)


def test_shade_keeps_mode(tmp_path: Path) -> None:
    depth = _save(_dome(), tmp_path / "d.png")
    assert shade(_grey(mode="RGBA"), depth=str(depth)).mode == "RGBA"


def test_form_takes_out_a_subject_wide_tilt(tmp_path: Path) -> None:
    """A near square leaning back to one side shades only with form=0."""
    depth = np.zeros((SIZE, SIZE))
    depth[10:70, 10:70] = 0.6 + 0.4 * np.linspace(0.0, 1.0, 60)[None, :]
    path = _save(depth, tmp_path / "d.png")
    centre = (SIZE // 2, SIZE // 2)
    kept = np.asarray(shade(_grey(), depth=str(path), azimuth=270.0, form=0.0), dtype=float)
    taken = np.asarray(shade(_grey(), depth=str(path), azimuth=270.0), dtype=float)
    assert abs(taken[centre] - 160) < abs(kept[centre] - 160)


def test_shade_leaves_no_rim_at_the_outline(tmp_path: Path) -> None:
    """The depth step at the subject's outline does not shade a dark line."""
    depth = np.zeros((SIZE, SIZE))
    depth[20:60, 20:60] = 1.0
    path = _save(depth, tmp_path / "d.png")
    result = np.asarray(shade(_grey(), depth=str(path)), dtype=float)
    assert np.abs(result - 160).max() <= 2


def test_shade_needs_a_depth_map() -> None:
    with pytest.raises(ValueError, match="needs a depth map"):
        shade(_grey())


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("strength", 2.5),
        ("azimuth", 400.0),
        ("elevation", 90.0),
        ("height", 0.0),
        ("smooth", 30.0),
        ("form", 1.5),
    ],
)
def test_shade_rejects_bad_settings(tmp_path: Path, key: str, value: float) -> None:
    depth = _save(_dome(), tmp_path / "d.png")
    with pytest.raises(ValueError, match=key):
        shade(_grey(), depth=str(depth), **{key: value})


def test_shade_is_a_registered_filter_with_typed_params(tmp_path: Path) -> None:
    depth = _save(_dome(), tmp_path / "d.png")
    assert get_filter("shade") is shade
    pipeline = build_filter_pipeline([f"shade:depth={depth},strength=0.5,background=true"])
    step = pipeline.steps[0]
    assert step.kwargs == {"depth": str(depth), "strength": 0.5, "background": True}
