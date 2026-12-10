"""Tests for the default ``mix`` palette split (inks blend, #231)."""

from __future__ import annotations

import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image

from penpath.cli.main import main
from penpath.core.image.separate import mix_coverage, palette_match, separate_palette
from penpath.core.models import Pen
from penpath.presets.palettes import STABILO_88

YELLOW = Pen(name="yellow", width_mm=0.4, color="#FFFF00")
CYAN = Pen(name="cyan", width_mm=0.4, color="#00FFFF")
BLACK = Pen(name="black", width_mm=0.4, color="#000000")
ORANGE = Pen(name="orange", width_mm=0.4, color="#F4741F")


def _swatch(color: str, size: int = 8) -> Image.Image:
    return Image.new("RGB", (size, size), color)


def test_a_pen_colour_is_drawn_by_that_pen_alone() -> None:
    coverage = mix_coverage(_swatch("#F4741F"), [YELLOW, ORANGE, BLACK])
    assert coverage[0, 0, 1] > 0.9
    assert coverage[0, 0, 0] < 0.05
    assert coverage[0, 0, 2] < 0.05


def test_green_is_mixed_from_yellow_and_cyan() -> None:
    coverage = mix_coverage(_swatch("#00FF00"), [YELLOW, CYAN, BLACK])
    # Full yellow plus full cyan would need 200 % ink; capped at the paper's 100 %.
    assert coverage[0, 0, 0] == pytest.approx(0.5, abs=0.02)
    assert coverage[0, 0, 1] == pytest.approx(0.5, abs=0.02)
    assert coverage[0, 0, 2] < 0.05


def test_grey_uses_black_only() -> None:
    coverage = mix_coverage(_swatch("#808080"), [YELLOW, CYAN, BLACK])
    assert coverage[0, 0, 2] == pytest.approx(0.5, abs=0.06)
    assert coverage[0, 0, :2].max() < 0.05


def test_paper_stays_paper() -> None:
    assert not mix_coverage(_swatch("#FFFFFF"), [YELLOW, CYAN, BLACK]).any()


def test_photo_coverage_is_sparse_and_bounded() -> None:
    rng = np.random.default_rng(1)
    image = Image.fromarray(rng.integers(0, 256, (24, 24, 3), dtype=np.uint8))
    coverage = mix_coverage(image, list(STABILO_88.pens))
    assert coverage.min() >= 0.0
    assert coverage.sum(axis=2).max() <= 1.0 + 1e-9
    used = (coverage > 0).sum(axis=2)
    assert used.max() <= 3  # at most two colour pens plus black


def test_separate_palette_mixes_by_default() -> None:
    layers = separate_palette(_swatch("#00FF00"), [YELLOW, CYAN, BLACK])
    darkness = [255 - int(np.asarray(layer).mean()) for _, layer in layers]
    assert darkness[0] > 100
    assert darkness[1] > 100
    assert darkness[2] < 15
    assert all(layer.mode == "L" for _, layer in layers)


def test_separate_palette_rejects_an_unknown_method() -> None:
    with pytest.raises(ValueError, match="method"):
        separate_palette(_swatch("#00FF00"), [YELLOW, CYAN], method="blend")  # type: ignore[arg-type]


def test_palette_match_rows_can_overlap_with_mix() -> None:
    image = _swatch("#00FF00", 10)
    match = palette_match(image, [YELLOW, CYAN, BLACK])
    shares = {row.name: row.percent for row in match.rows}
    assert shares["yellow"] == pytest.approx(100.0)
    assert shares["cyan"] == pytest.approx(100.0)
    assert match.unassigned_percent == pytest.approx(0.0)


def test_info_palette_match_takes_the_split(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "green.png"
    _swatch("#00FF00", 10).save(path)
    palette = "yellow=0.4,#FFFF00;cyan=0.4,#00FFFF"
    mixed = CliRunner().invoke(
        main, ["info", "palette-match", str(path), "--palette", palette, "--format", "json"]
    )
    nearest = CliRunner().invoke(
        main,
        [
            "info", "palette-match", str(path), "--palette", palette,
            "--palette-split", "nearest", "--format", "json",
        ],
    )  # fmt: skip
    assert mixed.exit_code == 0, mixed.output
    assert nearest.exit_code == 0, nearest.output
    assert '"split": "mix"' in mixed.output
    assert '"split": "nearest"' in nearest.output
