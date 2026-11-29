"""Gate for Engraving's ``ridge`` layout (thresholds recorded in docs/TESTING.md).

Converts ``face.jpg`` with ``layout=ridge`` and its depth map
(``face_depth.png``) and with plain straight lines at the same angle, through
the real CLI (A5, one 0.4 mm pen, ``--max-coverage 1``), and checks that the
lines really bend over the face while the plot stays close to the straight
one in likeness and cost.

The simulated tone of ridge plots reads lower than their real ink: strokes of
a bundle touch at one pen width, which tiles exactly in pixels for horizontal
lines but leaves raster gaps once lines tilt. The exact stroke area (Shapely)
of the face plot loses only 2 - 11 % against straight lines.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from hatch_gate import REFERENCE_DIR, convert_preset

from penpath.core import parse_svg_strokes
from penpath.core.evaluate import evaluate

pytestmark = pytest.mark.slow

FACE = REFERENCE_DIR / "face.jpg"
DEPTH = REFERENCE_DIR / "face_depth.png"
# About 10 % under the values measured when the gate was added (2026-11-29):
# straight SSIM 0.487, tone 0.803, 23.9 m; ridge SSIM 0.421, tone 0.709, 23.5 m.
MIN_SSIM = 0.38
MIN_TONE = 0.64
MAX_LENGTH_RATIO = 1.1
# A ridge line rises at least this much (mm) across its length over the face.
MIN_BEND_MM = 4.0


def _bend_mm(svg: Path) -> float:
    spans = [
        max(y for _, y in stroke.polyline) - min(y for _, y in stroke.polyline)
        for stroke in parse_svg_strokes(svg)
        if not stroke.pen_up
    ]
    return max(spans)


def test_ridge_bends_over_the_face_and_keeps_likeness(tmp_path: Path) -> None:
    straight = tmp_path / "straight.svg"
    ridge = tmp_path / "ridge.svg"
    convert_preset(FACE, "engraving", straight, "-s", "angle=0")
    convert_preset(
        FACE, "engraving", ridge, "-s", "angle=0", "-s", "layout=ridge", "-s", f"depth={DEPTH}"
    )
    plain, bent = evaluate(FACE, straight), evaluate(FACE, ridge)
    ratio = (
        bent.machine_cost["total"]["drawing_length_mm"]
        / plain.machine_cost["total"]["drawing_length_mm"]
    )
    report = (
        f"ridge SSIM {bent.likeness:.3f} tone {bent.tone_likeness:.3f} length x{ratio:.2f}, "
        f"bend {_bend_mm(ridge):.1f} mm (straight {_bend_mm(straight):.1f} mm)"
    )
    assert bent.likeness >= MIN_SSIM, report
    assert bent.tone_likeness >= MIN_TONE, report
    assert ratio <= MAX_LENGTH_RATIO, report
    assert _bend_mm(ridge) >= MIN_BEND_MM, report
    assert _bend_mm(straight) < 1.0, report
