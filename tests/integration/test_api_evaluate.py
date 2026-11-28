"""End-to-end coverage of the public API and the CLI sharing one evaluation path."""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from click.testing import CliRunner
from PIL import Image

from penpath import Drawing, EvaluationResult, convert, evaluate
from penpath.cli.main import main
from penpath.core.simulation import LayerMetrics

CIRCLE = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference" / "circle.png"


def test_api_scores_match_cli_json(tmp_path: Path) -> None:
    """A library call and a CLI run produce the same JSON payload."""
    source = tmp_path / "source.png"
    Image.new("RGB", (64, 64), "white").save(source)
    svg = tmp_path / "plot.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" '
        'viewBox="0 0 100 100">'
        '<path d="M 10 10 L 90 90 M 10 90 L 90 10" fill="none" '
        'stroke="#000000" stroke-width="1"/></svg>',
        encoding="utf-8",
    )

    result = evaluate(source, svg)
    cli = CliRunner().invoke(main, ["evaluate", str(source), str(svg), "--json"])

    assert cli.exit_code == 0, cli.output
    assert isinstance(result, EvaluationResult)
    assert json.loads(cli.stdout) == result.to_dict()
    assert cli.stdout.strip() == result.to_json()
    assert all(
        0.0 <= score <= 1.0 for score in json.loads(cli.stdout).values() if isinstance(score, float)
    )


def test_api_evaluates_a_drawing_from_convert(tmp_path: Path) -> None:
    """The public evaluate call accepts a Drawing without writing an SVG first."""
    drawing = convert(
        CIRCLE,
        settings={"seed": 42},
        use_vpype=False,
        max_resolution_px=48,
    )
    assert isinstance(drawing, Drawing)

    result = evaluate(CIRCLE, drawing)

    assert isinstance(result, EvaluationResult)
    assert 0.0 <= result.likeness <= 1.0
    assert 0.0 <= result.masked_likeness <= 1.0
    assert 0.0 <= result.edge_likeness <= 1.0
    total = cast(LayerMetrics, result.machine_cost["total"])
    assert total["num_strokes"] > 0
    assert total["ink_coverage_pct"] > 0.0
    assert json.loads(result.to_json())["machine_cost"] == result.machine_cost
