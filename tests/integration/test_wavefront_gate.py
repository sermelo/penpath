"""Quality gate for the wavefront PFM (thresholds recorded in docs/TESTING.md).

Reuses the hatch gate harness (``hatch_gate.py``): the real ``penpath convert``
CLI on A5 paper with one 0.4 mm black pen and ``--max-coverage 1``, measured
against blank, random and ideal baselines. Floors sit about 10 % under the
values measured when the gate was added (2026-12-23).
"""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path

import pytest
from hatch_gate import (
    REFERENCE_DIR,
    HatchReport,
    all_report_values_finite,
    convert_preset,
    measure,
)

pytestmark = pytest.mark.slow

PRESET = "wavefront"
MAX_WALL_SECONDS = 45.0
FLOORS: dict[str, dict[str, float]] = {
    "face.jpg": {
        "ssim": 0.40,
        "coverage_area": 0.94,
        "ink_spread_min": 0.030,
        "tone_ratio": 2.4,
        "rank_correlation": 0.83,
    },
    "photo.jpg": {
        "ssim": 0.42,
        "coverage_area": 0.94,
        "ink_spread_min": 0.033,
        "tone_ratio": 1.9,
        "rank_correlation": 0.85,
    },
}
DARK_TEXTURED_INK_MAX = 0.92
# Nearly every line crosses the whole page, so there are few lifts.
MAX_LIFTS = {"face.jpg": 280, "photo.jpg": 170}
MAX_LENGTH_MM = {"face.jpg": 29000.0, "photo.jpg": 14000.0}
GRADIENT_STEP_TOLERANCE = 0.01
GRADIENT_END_SPREAD = 0.45


@pytest.fixture(scope="module")
def reports(tmp_path_factory: pytest.TempPathFactory) -> dict[str, HatchReport]:
    work = tmp_path_factory.mktemp("wavefront_gate")
    names = ("face.jpg", "photo.jpg", "gradient.png")
    return {name: measure(REFERENCE_DIR / name, PRESET, work / Path(name).stem) for name in names}


@pytest.mark.parametrize("name", sorted(FLOORS))
def test_readability_floors(reports: dict[str, HatchReport], name: str) -> None:
    report = reports[name]
    assert all_report_values_finite(report)
    failures = [
        f"{field} {getattr(report.algorithm, field):.4f} < {floor:.4f}"
        for field, floor in FLOORS[name].items()
        if getattr(report.algorithm, field) < floor
    ]
    assert not failures, f"{name}: {failures}"
    assert report.algorithm.rank_correlation > report.blank.rank_correlation
    assert report.algorithm.rank_correlation > report.random.rank_correlation
    assert not report.geometry_failures
    assert report.algorithm.dark_textured_ink_max <= DARK_TEXTURED_INK_MAX


@pytest.mark.parametrize("name", sorted(FLOORS))
def test_plot_cost(reports: dict[str, HatchReport], name: str) -> None:
    report = reports[name]
    assert report.lifts <= MAX_LIFTS[name]
    assert report.length_mm <= MAX_LENGTH_MM[name]
    assert report.wall_seconds < MAX_WALL_SECONDS


def test_gradient_strips_descend(reports: dict[str, HatchReport]) -> None:
    strips = reports["gradient.png"].strip_ink  # dark on the left
    assert all(b <= a + GRADIENT_STEP_TOLERANCE for a, b in pairwise(strips)), strips
    assert strips[0] - strips[-1] >= GRADIENT_END_SPREAD


def test_same_input_same_svg(tmp_path: Path) -> None:
    image = REFERENCE_DIR / "sphere.png"
    first, second = tmp_path / "a.svg", tmp_path / "b.svg"
    convert_preset(image, PRESET, first)
    convert_preset(image, PRESET, second)
    assert first.read_bytes() == second.read_bytes()
