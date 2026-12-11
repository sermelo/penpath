"""Background drawn with fewer lines: ``--background-density`` (#255)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image
from shapely.geometry import LineString, box

from penpath.cli.main import main
from penpath.core.svg_parse import parse_svg_strokes


def _inputs(tmp_path: Path) -> tuple[Path, Path]:
    """A top-to-bottom grey ramp and a mask with the left half as the subject.

    Both halves hold the same tones, so only the density setting differs.
    """
    photo = tmp_path / "ramp.png"
    ramp = np.linspace(30, 230, 120, dtype=np.float64)[:, None].repeat(160, axis=1)
    Image.fromarray(ramp.astype(np.uint8)).save(photo)
    mask = np.zeros((120, 160), dtype=np.uint8)
    mask[:, :80] = 255
    mask_path = tmp_path / "mask.png"
    Image.fromarray(mask).save(mask_path)
    return photo, mask_path


def _lengths(svg: Path) -> tuple[float, float]:
    """Drawn length left and right of the page's vertical centre line (x = 80 mm)."""
    left_half = box(-1.0, -1.0, 80.0, 1000.0)
    left = right = 0.0
    for stroke in parse_svg_strokes(svg):
        if stroke.pen_up or len(stroke.polyline) < 2:
            continue
        line = LineString(stroke.polyline)
        inside = line.intersection(left_half).length
        left += inside
        right += line.length - inside
    return left, right


def _convert(tmp_path: Path, name: str, *extra: str) -> Path:
    photo, mask = _inputs(tmp_path)
    output = tmp_path / f"{name}.svg"
    result = CliRunner().invoke(
        main,
        [
            "convert", str(photo), "-o", str(output), "--no-vpype", "-q",
            "--no-auto-equalize", "--paper", "160x120", "--margin", "0",
            "-s", "seed=1", *extra, "--background-subject", str(mask),
        ],
        env={"XDG_CONFIG_HOME": str(tmp_path / "config")},
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    return output


@pytest.mark.parametrize("pfm", ["flow_hatch", "patch_hatch", "hatch"])
def test_half_density_thins_only_the_background(tmp_path: Path, pfm: str) -> None:
    full_left, full_right = _lengths(_convert(tmp_path, "full", "--pfm", pfm))
    half_left, half_right = _lengths(
        _convert(tmp_path, "half", "--pfm", pfm, "--background-density", "0.5")
    )
    assert half_left == pytest.approx(full_left, rel=0.1)
    assert half_right < 0.75 * full_right
    assert half_right > 0.2 * full_right  # sparser, not blank


def test_density_one_is_unchanged(tmp_path: Path) -> None:
    plain = _convert(tmp_path, "plain", "--pfm", "flow_hatch")
    one = _convert(tmp_path, "one", "--pfm", "flow_hatch", "--background-density", "1")
    assert plain.read_bytes() == one.read_bytes()


def test_other_styles_are_a_clear_error(tmp_path: Path) -> None:
    photo, mask = _inputs(tmp_path)
    result = CliRunner().invoke(
        main,
        [
            "convert", str(photo), "-o", str(tmp_path / "x.svg"), "--no-vpype", "-q",
            "--background-density", "0.5", "--background-subject", str(mask),
        ],
        env={"XDG_CONFIG_HOME": str(tmp_path / "config")},
    )  # fmt: skip
    assert result.exit_code != 0
    assert "hatch, patch_hatch and flow_hatch" in result.output


def test_density_out_of_range_is_rejected(tmp_path: Path) -> None:
    photo, _ = _inputs(tmp_path)
    result = CliRunner().invoke(
        main, ["convert", str(photo), "-o", str(tmp_path / "x.svg"), "--background-density", "0.1"]
    )
    assert result.exit_code == 2
