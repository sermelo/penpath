"""CLI tests for text captions and the text-only command."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from click.testing import CliRunner

from penpath.cli.main import main


def _labels(svg: Path) -> list[str]:
    root = ET.parse(svg).getroot()
    return [
        element.attrib["{http://www.inkscape.org/namespaces/inkscape}label"]
        for element in root.iter()
        if "{http://www.inkscape.org/namespaces/inkscape}label" in element.attrib
    ]


def test_convert_text_option_adds_own_layer(tmp_path: Path) -> None:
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
    labels = _labels(output)
    assert labels[-1] == "text"
    assert "text" in output.read_text(encoding="utf-8")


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
