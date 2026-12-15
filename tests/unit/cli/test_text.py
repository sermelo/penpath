"""CLI tests for text captions and the text-only command."""

from __future__ import annotations

import itertools
import xml.etree.ElementTree as ET
from pathlib import Path

from click.testing import CliRunner
from shapely import LineString

from penpath.cli.main import main
from penpath.core.svg_parse import list_svg_layers, parse_svg_strokes


def _labels(svg: Path) -> list[str]:
    root = ET.parse(svg).getroot()
    return [
        element.attrib["{http://www.inkscape.org/namespaces/inkscape}label"]
        for element in root.iter()
        if "{http://www.inkscape.org/namespaces/inkscape}label" in element.attrib
    ]


def test_convert_text_option_uses_the_main_pen_layer(tmp_path: Path) -> None:
    runner = CliRunner()
    output = tmp_path / "captioned.svg"
    result = runner.invoke(
        main,
        [
            "convert",
            "tests/fixtures/images/reference/circle.png",
            str(output),
            "--max-resolution",
            "120",
            "--no-vpype",
            "--text",
            "Feliz Navidad",
            "--text-font",
            "scripts",
            "--text-size",
            "12",
            "--text-at",
            "right,top",
        ],
    )
    assert result.exit_code == 0, result.output
    assert _labels(output) == ["fine"]
    assert "Feliz Navidad" not in output.read_text(encoding="utf-8")


def test_text_command_writes_text_only_svg(tmp_path: Path) -> None:
    runner = CliRunner()
    output = tmp_path / "text.svg"
    result = runner.invoke(
        main,
        ["text", "Feliz Navidad 2026", "-o", str(output), "--at", "center,middle", "--size", "15"],
    )
    assert result.exit_code == 0, result.output
    assert _labels(output) == ["text"]
    root = ET.parse(output).getroot()
    paths = [element for element in root.iter() if element.tag.endswith("path")]
    assert len(paths) > 5


def test_convert_stacks_repeated_text_lines_and_reports_boxes(tmp_path: Path) -> None:
    runner = CliRunner()
    output = tmp_path / "stacked.svg"
    result = runner.invoke(
        main,
        [
            "convert",
            "tests/fixtures/images/reference/circle.png",
            str(output),
            "--max-resolution",
            "100",
            "--no-vpype",
            "--text",
            "Feliz Navidad",
            "--text",
            "2026",
            "--text-font",
            "scripts",
            "--text-size",
            "10",
            "--text-at",
            "right,top",
        ],
    )
    assert result.exit_code == 0, result.output
    assert result.output.count("box: x") == 2
    layers = {name: layer_id for layer_id, name in list_svg_layers(output)}
    strokes = parse_svg_strokes(output, layer=layers["fine"])
    ys = [y for stroke in strokes for _, y in stroke.polyline]
    first = [stroke for stroke in strokes if min(y for _, y in stroke.polyline) < 22.0]
    second = [stroke for stroke in strokes if min(y for _, y in stroke.polyline) >= 22.0]
    assert first and second, (min(ys), max(ys))
    assert max(y for s in first for _, y in s.polyline) < min(
        y for s in second for _, y in s.polyline
    )


def test_text_knockout_clears_drawing_near_caption(tmp_path: Path) -> None:
    runner = CliRunner()
    plain = tmp_path / "plain.svg"
    cleared = tmp_path / "cleared.svg"
    args = [
        "convert",
        "tests/fixtures/images/reference/circle.png",
        "--max-resolution",
        "120",
        "--no-vpype",
        "--pfm",
        "hatch",
        "--text",
        "Hello",
        "--text-size",
        "18",
        "--text-at",
        "center,middle",
        "--text-pen",
        "0.3,#FF0000",
    ]
    assert runner.invoke(main, [*args, str(plain)]).exit_code == 0
    result = runner.invoke(main, [*args, "--text-knockout", "3", str(cleared)])
    assert result.exit_code == 0, result.output
    assert "Warning: text" not in result.output
    for path in (plain, cleared):
        layers = {name: layer_id for layer_id, name in list_svg_layers(path)}
        assert {"fine", "0.3-#FF0000"} <= set(layers)
    plain_layers = {name: layer_id for layer_id, name in list_svg_layers(plain)}
    cleared_layers = {name: layer_id for layer_id, name in list_svg_layers(cleared)}
    plain_ink = parse_svg_strokes(plain, layer=plain_layers["fine"])
    cleared_ink = parse_svg_strokes(cleared, layer=cleared_layers["fine"])
    text = parse_svg_strokes(cleared, layer=cleared_layers["0.3-#FF0000"])
    assert sum(_length(s) for s in cleared_ink) < sum(_length(s) for s in plain_ink)
    text_lines = [LineString(stroke.polyline) for stroke in text]
    for stroke in cleared_ink:
        line = LineString(stroke.polyline)
        assert all(line.distance(t) >= 3.0 - 0.3 for t in text_lines)


def _length(stroke: object) -> float:
    points = stroke.polyline  # type: ignore[attr-defined]
    return sum(
        ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 for a, b in itertools.pairwise(points)
    )


def test_text_does_not_add_a_pen_change_in_gcode(tmp_path: Path) -> None:
    runner = CliRunner()
    svg = tmp_path / "card.svg"
    result = runner.invoke(
        main,
        [
            "convert",
            "tests/fixtures/images/reference/circle.png",
            str(svg),
            "--max-resolution",
            "90",
            "--no-vpype",
            "--text",
            "Feliz Navidad",
            "--text-size",
            "8",
            "--text-at",
            "right,top",
            "--text-knockout",
            "1",
        ],
    )
    assert result.exit_code == 0, result.output
    gcode = runner.invoke(main, ["gcode", str(svg), "--profile", "aquila", "--dry-run"])
    assert gcode.exit_code == 0, gcode.output
    assert "; layer 1/1" in gcode.stdout
    assert "; layer 2/2" not in gcode.stdout
    assert gcode.stdout.count("; pen change") == 1
