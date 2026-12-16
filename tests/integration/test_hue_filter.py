"""Public olive-tree acceptance checks for the hue filter (#313)."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from penpath.cli.main import main
from penpath.core.svg_parse import list_svg_layers, parse_svg_strokes

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
OLIVE = FIXTURES / "images" / "colour" / "olive_tree.jpg"
PALETTE = "red=0.4,#E4002B;green=0.4,#00963E;brown=0.4,#7A4B23;blue=0.4,#1E3A8A;black=0.4,#000000"
HUE = "hue:from=auto,to=pen:green"

pytestmark = pytest.mark.slow


def _convert(output: Path, pfm: str, paper: str, max_resolution: int, hue: bool = False) -> Path:
    arguments = [
        "convert",
        str(OLIVE),
        str(output),
        "--pfm",
        pfm,
        "--palette",
        PALETTE,
        "--paper",
        paper,
        "--max-resolution",
        str(max_resolution),
        "--no-vpype",
        "--quiet",
    ]
    if hue:
        arguments.extend(["-f", HUE])
    result = CliRunner().invoke(main, arguments)
    assert result.exit_code == 0, result.output
    return output


def _stroke_count(svg_path: Path, label: str) -> int:
    for layer_id, name in list_svg_layers(svg_path):
        if name == label:
            return len(parse_svg_strokes(svg_path, layer=layer_id))
    return 0


def test_public_olive_tree_flow_hatch_green_grows_with_hue_shift(tmp_path: Path) -> None:
    plain = _convert(tmp_path / "plain.svg", "flow_hatch", "210x297", 250, hue=False)
    shifted = _convert(tmp_path / "shifted.svg", "flow_hatch", "210x297", 250, hue=True)
    plain_green = _stroke_count(plain, "green")
    shifted_green = _stroke_count(shifted, "green")
    assert plain_green <= 30, plain_green
    assert shifted_green >= 150, shifted_green
    assert shifted_green >= 5 * max(plain_green, 1)
    assert _stroke_count(shifted, "brown") < _stroke_count(plain, "brown")


def test_public_olive_tree_pen_and_ink_keeps_substantial_green(tmp_path: Path) -> None:
    plain = _convert(tmp_path / "plain.svg", "pen_and_ink", "90x60,5", 160, hue=False)
    shifted = _convert(tmp_path / "shifted.svg", "pen_and_ink", "90x60,5", 160, hue=True)
    assert _stroke_count(shifted, "green") >= 150
    assert _stroke_count(shifted, "brown") <= _stroke_count(plain, "brown")
    assert _stroke_count(shifted, "red") == _stroke_count(plain, "red") == 0
