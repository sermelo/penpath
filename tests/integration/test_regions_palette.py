"""Regions with a palette: pens must not hatch on the same lines (#283).

End to end through ``penpath convert --palette ... --pfm regions`` on the
sunflower. The angle/phase offset follows each pen's position in the
palette, so reversing a two-pen palette must change both pens' strokes
(the same pen draws differently at index 0 and at index 1); without the
offset the same pen would draw identical strokes in both runs.
"""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner

from penpath.cli.main import main
from penpath.core.svg_parse import parse_svg_strokes

SUNFLOWER = Path(__file__).resolve().parents[2] / "docs" / "images" / "sources" / "sunflower.jpg"
YELLOW = "#F7E300"
BLACK = "#000000"


def _long_strokes_by_colour(svg: Path) -> dict[str, set[tuple[tuple[float, float], ...]]]:
    """Exact long-stroke geometry per pen colour, as rounded point tuples."""
    by_colour: dict[str, set[tuple[tuple[float, float], ...]]] = {}
    for stroke in parse_svg_strokes(svg):
        if stroke.pen_up or len(stroke.polyline) < 2:
            continue
        points = tuple((round(x, 2), round(y, 2)) for x, y in stroke.polyline)
        span = max(abs(points[-1][0] - points[0][0]), abs(points[-1][1] - points[0][1]))
        if span > 3.0:
            by_colour.setdefault(stroke.color, set()).add(points)
    return by_colour


def _convert(tmp_path: Path, name: str, palette: str) -> Path:
    output = tmp_path / f"{name}.svg"
    result = CliRunner().invoke(
        main,
        [
            "convert",
            str(SUNFLOWER),
            "-o",
            str(output),
            "--palette",
            palette,
            "--pfm",
            "regions",
            "--paper",
            "a5",
            "--no-vpype",
            "--quiet",
            "-s",
            "seed=1",
            "-s",
            "lines=False",
        ],
        env={"XDG_CONFIG_HOME": str(tmp_path / "config")},
    )
    assert result.exit_code == 0, result.output
    return output


def test_reversing_palette_changes_each_pens_regions_strokes(tmp_path: Path) -> None:
    forward = _long_strokes_by_colour(
        _convert(tmp_path, "forward", f"a=0.4,{YELLOW};b=0.4,{BLACK}")
    )
    reverse = _long_strokes_by_colour(
        _convert(tmp_path, "reverse", f"b=0.4,{BLACK};a=0.4,{YELLOW}")
    )
    assert forward[YELLOW] and forward[BLACK]
    # The offset follows palette position, so neither pen redraws the other's
    # tracks when the order flips: most long strokes differ between runs.
    for colour in (YELLOW, BLACK):
        shared = forward[colour] & reverse[colour]
        assert len(shared) < 0.5 * min(len(forward[colour]), len(reverse[colour]))


def test_palette_regions_draws_several_layers(tmp_path: Path) -> None:
    """The full built-in palette still produces its substantial colour layers."""
    output = tmp_path / "sunflower_regions.svg"
    result = CliRunner().invoke(
        main,
        [
            "convert",
            str(SUNFLOWER),
            "-o",
            str(output),
            "--palette",
            "stabilo_88",
            "--pfm",
            "regions",
            "--paper",
            "a5",
            "--no-vpype",
            "--quiet",
            "-s",
            "seed=1",
            "-s",
            "lines=False",
        ],
        env={"XDG_CONFIG_HOME": str(tmp_path / "config")},
    )
    assert result.exit_code == 0, result.output
    layers = _long_strokes_by_colour(output)
    substantial = [colour for colour, strokes in layers.items() if len(strokes) >= 40]
    assert len(substantial) >= 3
