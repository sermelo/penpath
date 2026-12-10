"""End-to-end coverage of the public ``gcode`` API."""

from __future__ import annotations

import shutil
from pathlib import Path

from click.testing import CliRunner

from penpath import Drawing, convert, gcode
from penpath.cli.main import main

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
SIMPLE_SVG = FIXTURES / "svg" / "gcode" / "simple.svg"
CIRCLE = FIXTURES / "images" / "reference" / "circle.png"


def test_public_gcode_emits_the_same_text_as_the_cli(tmp_path: Path) -> None:
    svg = tmp_path / "plot.svg"
    shutil.copyfile(SIMPLE_SVG, svg)

    api_text = gcode(svg, profile="generic").text
    dry_run = CliRunner().invoke(main, ["gcode", str(svg), "--profile", "generic", "--dry-run"])
    assert dry_run.exit_code == 0, dry_run.stderr
    assert dry_run.stdout == api_text

    written = tmp_path / "cli.gcode"
    saved = CliRunner().invoke(
        main, ["gcode", str(svg), "--profile", "generic", "-o", str(written)]
    )
    assert saved.exit_code == 0, saved.stderr
    assert written.read_text(encoding="utf-8") == api_text


def test_public_gcode_accepts_a_drawing(tmp_path: Path) -> None:
    drawing = convert(
        CIRCLE,
        pfm="sketch_squares:clean",
        settings={"seed": 42},
        use_vpype=False,
        max_resolution_px=64,
    )
    assert isinstance(drawing, Drawing)

    from_drawing = gcode(drawing, profile="generic").text
    svg = drawing.to_svg(tmp_path / "drawing.svg", use_vpype=False)
    from_svg = gcode(svg, profile="generic").text

    assert from_drawing == from_svg
    assert from_drawing.startswith("; penpath gcode profile=generic ")
