"""Exporting a node's files and its plot numbers (#345)."""

from __future__ import annotations

from pathlib import Path

import pytest

from penpath.core.session import Session, create_session
from penpath.core.session.export import (
    ExportError,
    export_node,
    export_paths,
    file_stem,
    format_duration,
    format_length,
    plot_numbers,
)

CIRCLE = Path(__file__).resolve().parents[3] / "fixtures" / "images" / "reference" / "circle.png"

# Two pens on a 40 x 30 mm page: 60 mm of red, 26 mm of blue.
TWO_LAYERS = """<svg xmlns="http://www.w3.org/2000/svg"
 xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
 width="40mm" height="30mm" viewBox="0 0 40 30">
 <g inkscape:groupmode="layer" id="layer1" inkscape:label="red">
  <path d="M 5 5 L 35 5 M 5 20 L 35 20" stroke="#ff0000" stroke-width="1" fill="none"/>
 </g>
 <g inkscape:groupmode="layer" id="layer2" inkscape:label="blue">
  <path d="M 10 2 L 10 28" stroke="#0000ff" stroke-width="1" fill="none"/>
 </g>
</svg>
"""

# 1 m wide: bigger than any bed.
HUGE = """<svg xmlns="http://www.w3.org/2000/svg"
 width="1000mm" height="30mm" viewBox="0 0 1000 30">
 <path d="M 5 5 L 995 5" stroke="#000000" stroke-width="1" fill="none"/>
</svg>
"""


@pytest.fixture
def svg(tmp_path: Path) -> Path:
    path = tmp_path / "result.svg"
    path.write_text(TWO_LAYERS, encoding="utf-8")
    return path


@pytest.fixture
def session(tmp_path: Path) -> Session:
    session = create_session(tmp_path / "s.penpath", CIRCLE)
    project = session.active.draft()
    session.apply("draw", project, {}, label="owl: flow/hatch")
    return session


def test_plot_numbers_without_a_profile(svg: Path) -> None:
    numbers = plot_numbers(svg)
    assert numbers.ink_mm == pytest.approx(86.0)
    assert numbers.strokes == 3
    assert numbers.pens == ("red", "blue")
    assert numbers.seconds is None and numbers.profile is None
    assert numbers.warnings == ()
    assert numbers.text().startswith("ink 86 mm · ")
    assert numbers.text().endswith(" · 2 pens")


def test_plot_numbers_with_a_profile_add_time_and_bed_warnings(svg: Path, tmp_path: Path) -> None:
    numbers = plot_numbers(svg, profile="generic")
    assert numbers.profile == "generic"
    assert numbers.seconds is not None and numbers.seconds > 0
    assert numbers.ink_mm == pytest.approx(86.0)
    assert numbers.warnings == ()
    assert "on generic" in numbers.text()

    huge = tmp_path / "huge.svg"
    huge.write_text(HUGE, encoding="utf-8")
    warned = plot_numbers(huge, profile="generic")
    assert warned.warnings and "generic bed" in warned.warnings[-1]
    assert warned.ink_mm < 990  # numbers of the fitted G-code, not of the SVG


def test_plot_numbers_errors(tmp_path: Path, svg: Path) -> None:
    with pytest.raises(ExportError, match="cannot read"):
        plot_numbers(tmp_path / "missing.svg")
    with pytest.raises(ExportError, match="nope"):
        plot_numbers(svg, profile="nope")


def test_export_svg_gcode_and_project(session: Session, svg: Path, tmp_path: Path) -> None:
    out = tmp_path / "out"
    node = session.active_id
    result = export_node(
        session, node, svg, out, formats=("project", "svg", "gcode"), profile="generic"
    )
    names = [p.name for p in result.files]
    assert names == ["owl_ flow_hatch.svg", "owl_ flow_hatch.gcode", "owl_ flow_hatch.yaml"]
    assert (out / names[0]).read_text(encoding="utf-8") == TWO_LAYERS
    assert (out / names[1]).read_text(encoding="utf-8").startswith(";")
    assert b"\r\n" not in (out / names[1]).read_bytes()
    assert "penpath convert --project" in (result.command or "")
    assert result.numbers is not None and result.numbers.profile == "generic"

    with pytest.raises(ExportError, match="already in"):
        export_node(session, node, svg, out, formats=("svg",))
    again = export_node(session, node, svg, out, name="mine", formats=("svg",))
    assert again.files == [out / "mine.svg"] and again.command is None and again.numbers is None
    export_node(session, node, svg, out, formats=("svg",), overwrite=True)


def test_export_refusals_write_nothing(session: Session, svg: Path, tmp_path: Path) -> None:
    out = tmp_path / "out"
    node = session.active_id
    with pytest.raises(ExportError, match="machine profile"):
        export_node(session, node, svg, out, formats=("svg", "gcode"))
    with pytest.raises(ExportError, match="nope"):
        export_node(session, node, svg, out, formats=("svg", "gcode"), profile="nope")
    with pytest.raises(ExportError, match="unknown export format"):
        export_node(session, node, svg, out, formats=("png",))  # type: ignore[arg-type]
    with pytest.raises(ExportError, match="at least one"):
        export_node(session, node, svg, out, formats=())
    with pytest.raises(ExportError, match="no finished drawing"):
        export_node(session, node, tmp_path / "missing.svg", out)
    assert not out.exists()


def test_names_and_formatting(tmp_path: Path) -> None:
    assert file_stem('a/b:c*?"<>|d') == "a_b_c_d"
    assert file_stem("  ..  ") == "drawing"
    assert file_stem("x" * 200) == "x" * 80
    assert export_paths(tmp_path, "n", ["gcode", "svg"]) == [
        tmp_path / "n.svg",
        tmp_path / "n.gcode",
    ]
    assert format_length(850) == "850 mm"
    assert format_length(12_340) == "12.3 m"
    assert format_duration(45) == "45 s"
    assert format_duration(12 * 60) == "12 min"
    assert format_duration(65 * 60) == "1 h 05 min"
