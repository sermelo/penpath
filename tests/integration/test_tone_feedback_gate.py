"""Quality gate for tone feedback as users get it (default cap and passes).

The algorithm gates (``test_hatch_gate.py``, ``test_flow_hatch_gate.py``)
run with ``--max-coverage 1 --tone-feedback 0`` to measure the algorithm
itself. This gate runs Hatch and Flow Hatch with their defaults (cap 0.8,
one feedback pass) and checks what feedback is for: the tone score of
``penpath evaluate`` is high and clearly better than without feedback, and
a black-to-white gradient keeps its order. Floors sit a little under the
values measured when the default was turned on (2026-11-29).
"""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path

import pytest
from click.testing import CliRunner
from hatch_gate import REFERENCE_DIR, strip_ink_densities
from PIL import Image

from penpath.cli.main import main
from penpath.core.evaluate import evaluate
from penpath.core.svg_parse import get_image_placement, get_svg_paper_size, parse_svg_strokes

pytestmark = pytest.mark.slow

# Tone score with the default feedback (measured: hatch 0.933 / 0.953,
# flow_hatch 0.928 / 0.945) and the least gain over --tone-feedback 0
# (measured: hatch +0.067 / +0.028, flow_hatch +0.057 / +0.161).
TONE_FLOORS = {
    ("hatch", "face.jpg"): 0.91,
    ("hatch", "photo.jpg"): 0.93,
    ("flow_hatch", "face.jpg"): 0.91,
    ("flow_hatch", "photo.jpg"): 0.92,
}
MIN_TONE_GAIN = 0.015
GRADIENT_STEP_TOLERANCE = 0.01


def _convert(image: Path, pfm: str, output: Path, *extra: str) -> Path:
    result = CliRunner().invoke(
        main,
        [
            "convert",
            str(image),
            "-o",
            str(output),
            "--pfm",
            pfm,
            "--paper",
            "a5",
            "--pen",
            "0.4",
            "-s",
            "seed=42",
            "--no-vpype",
            "--quiet",
            *extra,
        ],
        env={"XDG_CONFIG_HOME": str(output.parent / "config")},
    )
    assert result.exit_code == 0, result.output
    return output


@pytest.mark.parametrize(("pfm", "name"), sorted(TONE_FLOORS))
def test_default_feedback_gives_truer_tone(pfm: str, name: str, tmp_path: Path) -> None:
    image = REFERENCE_DIR / name
    with_feedback = evaluate(image, _convert(image, pfm, tmp_path / "on.svg"))
    without = evaluate(image, _convert(image, pfm, tmp_path / "off.svg", "--tone-feedback", "0"))
    assert with_feedback.tone_likeness >= TONE_FLOORS[pfm, name]
    assert with_feedback.tone_likeness >= without.tone_likeness + MIN_TONE_GAIN


@pytest.mark.parametrize("pfm", ["hatch", "flow_hatch"])
def test_default_feedback_keeps_gradient_order(pfm: str, tmp_path: Path) -> None:
    image = REFERENCE_DIR / "gradient.png"
    svg = _convert(image, pfm, tmp_path / "gradient.svg")
    placement = get_image_placement(svg, Image.open(image).size)
    paper = get_svg_paper_size(svg)
    assert paper is not None
    strips = strip_ink_densities(
        parse_svg_strokes(svg),
        paper,
        (placement.x, placement.y, placement.width, placement.height),
    )
    assert all(b <= a + GRADIENT_STEP_TOLERANCE for a, b in pairwise(strips)), strips
    assert strips[0] - strips[-1] >= 0.5, strips
