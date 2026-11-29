"""Unit tests for the public ``evaluate`` scoring path."""

from __future__ import annotations

import json
from importlib import import_module
from pathlib import Path
from typing import cast
from unittest.mock import Mock

import pytest
from PIL import Image

from penpath import Drawing, EvaluationResult, convert, evaluate
from penpath.core import (
    CoverageResult,
    EvaluationError,
    PaperColorError,
)
from penpath.core import (
    evaluate as core_evaluate,
)
from penpath.core.evaluate import RenderBudgetError
from penpath.core.simulation import LayerMetrics

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
CIRCLE = FIXTURES / "images" / "reference" / "circle.png"

evaluate_core = import_module("penpath.core.evaluate")


def _svg() -> str:
    return """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg"
     xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
     xmlns:penpath="http://penpath.org/ns/penpath"
     width="100mm" height="100mm" viewBox="0 0 100 100">
  <metadata><penpath:image-placement x="0" y="0" width="100" height="100"/></metadata>
  <g inkscape:groupmode="layer" inkscape:label="Pen: fine" stroke="#000000" stroke-width="1">
    <path d="M 10 10 L 90 90" fill="none"/>
  </g>
  <g inkscape:groupmode="layer" inkscape:label="Pen: bold" stroke="#FF0000" stroke-width="1">
    <path d="M 10 90 L 90 10" fill="none"/>
  </g>
</svg>"""


def _pen_name(metrics: LayerMetrics) -> str:
    """Read the pen name the evaluator attaches to a per-layer cost row."""
    return cast(str, cast(dict[str, object], metrics)["pen"])


def _filled_svg() -> str:
    paths = " ".join(f"M 0 {y + 0.5} L 100 {y + 0.5}" for y in range(100))
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100">
  <path d="{paths}" fill="none" stroke="#000000" stroke-width="1"/>
</svg>"""


@pytest.fixture
def source(tmp_path: Path) -> Path:
    image = Image.new("RGB", (64, 64), "white")
    pixels = image.load()
    assert pixels is not None
    for index in range(64):
        pixels[index, index] = (0, 0, 0)
    path = tmp_path / "reference.png"
    image.save(path)
    return path


@pytest.fixture
def svg(tmp_path: Path) -> Path:
    path = tmp_path / "plot.svg"
    path.write_text(_svg(), encoding="utf-8")
    return path


def test_result_serialisation_matches_cli_json_shape() -> None:
    """to_dict/to_json expose only the five keys the CLI prints."""
    result = EvaluationResult(
        likeness=0.5,
        masked_likeness=0.25,
        edge_likeness=0.75,
        tone_likeness=0.9,
        machine_cost={"per_layer": {}, "total": {}},
        coverage=CoverageResult({}, 0.0),
    )

    payload = result.to_dict()
    assert list(payload) == [
        "likeness",
        "masked_likeness",
        "edge_likeness",
        "tone_likeness",
        "machine_cost",
    ]
    assert json.loads(result.to_json()) == payload
    assert result.to_json().startswith('{\n  "likeness": 0.5,')


def test_evaluate_returns_scores_and_cost_for_svg(source: Path, svg: Path) -> None:
    """A library call scores both likeness measures and attaches cost metadata."""
    result = evaluate(source, svg)

    assert isinstance(result, EvaluationResult)
    for score in (
        result.likeness,
        result.masked_likeness,
        result.edge_likeness,
        result.tone_likeness,
    ):
        assert isinstance(score, float)
        assert 0.0 <= score <= 1.0
    total = cast(LayerMetrics, result.machine_cost["total"])
    assert total["num_strokes"] == 2
    assert "ink_coverage_pct" in total
    per_layer = cast(dict[str, LayerMetrics], result.machine_cost["per_layer"])
    assert _pen_name(per_layer["#000000"]) == "Pen: fine"
    assert _pen_name(per_layer["#FF0000"]) == "Pen: bold"
    assert set(result.coverage.per_layer) == {"#000000", "#FF0000"}


def test_layer_filter_limits_cost(source: Path, svg: Path) -> None:
    """The layer option selects one pen without changing the scoring path."""
    result = evaluate(source, svg, layer="Pen: bold")

    assert list(result.machine_cost["per_layer"]) == ["#FF0000"]
    assert cast(LayerMetrics, result.machine_cost["total"])["num_strokes"] == 1
    per_layer = cast(dict[str, LayerMetrics], result.machine_cost["per_layer"])
    assert _pen_name(per_layer["#FF0000"]) == "Pen: bold"


def test_coverage_warning_threshold_and_zero(
    source: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A covering layer warns on stderr; zero disables it without changing scores."""
    filled = tmp_path / "filled.svg"
    filled.write_text(_filled_svg(), encoding="utf-8")

    warned = evaluate(source, filled, px_per_mm=10)
    warning = capsys.readouterr().err
    assert "Warning" in warning
    assert "#000000" in warning
    assert "--background-threshold" in warning

    quiet = evaluate(source, filled, px_per_mm=10, coverage_warn_pct=0)
    assert capsys.readouterr().err == ""
    assert quiet.likeness == warned.likeness
    assert quiet.machine_cost == warned.machine_cost


def test_dpi_and_px_per_mm_are_equivalent_and_exclusive(source: Path, svg: Path) -> None:
    """Real DPI is converted once, and giving both resolutions is rejected."""
    by_dpi = evaluate(source, svg, dpi=100)
    by_px = evaluate(source, svg, px_per_mm=100 / 25.4)
    assert by_dpi.likeness == by_px.likeness

    with pytest.raises(EvaluationError, match="mutually exclusive"):
        evaluate(source, svg, dpi=100, px_per_mm=4)


def test_force_bypasses_only_the_render_budget(
    source: Path, svg: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An oversized raster is refused before allocation unless force is set."""
    with pytest.raises(RenderBudgetError, match="above the 40 MP limit"):
        evaluate(source, svg, px_per_mm=1000)

    simulate = Mock(return_value=Image.new("RGB", (8, 8), "white"))
    monkeypatch.setattr(evaluate_core, "simulate_plot", simulate)
    monkeypatch.setattr(
        evaluate_core,
        "compute_layer_coverage",
        Mock(return_value=CoverageResult({}, 0.0)),
    )
    result = evaluate(source, svg, px_per_mm=1000, force=True)

    assert simulate.call_args.kwargs["dpi_px_per_mm"] == 1000
    assert 0.0 <= result.likeness <= 1.0


def test_invalid_inputs_raise_domain_errors(source: Path, svg: Path, tmp_path: Path) -> None:
    """Bad images, SVGs and paper colours get distinct actionable errors."""
    bad_image = tmp_path / "bad.png"
    bad_image.write_bytes(b"not an image")
    with pytest.raises(EvaluationError, match="Could not read image"):
        evaluate(bad_image, svg)

    bad_svg = tmp_path / "bad.svg"
    bad_svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><polygon', encoding="utf-8")
    with pytest.raises(EvaluationError, match="Could not parse SVG"):
        evaluate(source, bad_svg)

    empty_svg = tmp_path / "empty.svg"
    empty_svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" '
        'viewBox="0 0 100 100"><polygon points="" fill="none"/></svg>',
        encoding="utf-8",
    )
    with pytest.raises(EvaluationError, match="No pen strokes found"):
        evaluate(source, empty_svg)

    with pytest.raises(PaperColorError):
        evaluate(source, svg, paper_color="notacolour")


def test_drawing_input_matches_its_saved_svg(tmp_path: Path) -> None:
    """A Drawing scores exactly like the SVG it exports to a temporary file."""
    drawing = convert(CIRCLE, use_vpype=False, max_resolution_px=48)
    assert isinstance(drawing, Drawing)

    saved = tmp_path / "drawing.svg"
    drawing.to_svg(saved, use_vpype=False)
    from_drawing = evaluate(CIRCLE, drawing)
    from_svg = evaluate(CIRCLE, saved)

    assert isinstance(from_drawing, EvaluationResult)
    assert from_drawing.likeness == from_svg.likeness
    assert from_drawing.masked_likeness == from_svg.masked_likeness
    assert from_drawing.edge_likeness == from_svg.edge_likeness
    assert from_drawing.machine_cost == from_svg.machine_cost
    assert cast(LayerMetrics, from_drawing.machine_cost["total"])["num_strokes"] > 0


def test_public_exports_expose_evaluate() -> None:
    """Library users can import the facade from the package root."""
    import penpath
    from penpath import api

    assert penpath.evaluate is core_evaluate
    assert penpath.EvaluationResult is EvaluationResult
    assert api.evaluate is core_evaluate


def test_tone_resolution_keeps_the_thinnest_pen_wide_enough() -> None:
    """The tone simulation draws a 0.4 mm pen 4 px wide, inside the budget."""
    from penpath.core.evaluate import TONE_MIN_PEN_PX, _tone_px_per_mm
    from penpath.core.simulation import MAX_RENDER_MEGAPIXELS, PenStroke

    fine = PenStroke(polyline=[(0.0, 0.0), (1.0, 1.0)], width_mm=0.4, color="#000000")
    thick = PenStroke(polyline=[(0.0, 0.0), (1.0, 1.0)], width_mm=1.0, color="#000000")
    travel = PenStroke(
        polyline=[(0.0, 0.0), (1.0, 1.0)], width_mm=0.01, color="#000000", pen_up=True
    )
    px = _tone_px_per_mm([thick, fine, travel], 210.0, 297.0, 96 / 25.4)
    assert px * 0.4 == pytest.approx(TONE_MIN_PEN_PX)
    # Never below the requested resolution.
    assert _tone_px_per_mm([thick], 210.0, 297.0, 20.0) == 20.0
    # A very thin pen on a big page is capped by the render budget.
    hair = PenStroke(polyline=[(0.0, 0.0), (1.0, 1.0)], width_mm=0.01, color="#000000")
    capped = _tone_px_per_mm([hair], 1000.0, 1000.0, 1.0)
    assert (capped * 1000.0) ** 2 <= MAX_RENDER_MEGAPIXELS * 1_000_000
