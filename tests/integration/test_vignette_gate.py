"""Gate for the vignette filter (thresholds recorded in docs/TESTING.md).

Converts the cathedral photo with and without
``-f vignette:mode=bottom,strength=0.85,inner=0.35,outer=0.9`` through the real
CLI (hatch, A5, one 0.4 mm pen, seed 42, ``--max-coverage 1``), simulates both
plots and compares their ink in the top band (kept zone) and the bottom band
(faded zone): the unfinished-edge look of #280, where a hand drawing leaves the
lower floor half finished.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from hatch_gate import convert_preset
from PIL import Image
from sketch_lines_gate import PX_PER_MM, REFERENCE_DIR

from penpath.core import get_image_placement, get_svg_paper_size, parse_svg_strokes, simulate_plot

pytestmark = pytest.mark.slow

CATHEDRAL = Path(__file__).resolve().parents[2] / "docs" / "images" / "sources" / "cathedral.jpg"
# The filter under test (kept zone = top 35 %, full fade from 90 % down).
FILTER = "vignette:mode=bottom,strength=0.85,inner=0.35,outer=0.9"
# Least share of its ink the bottom band (and the edges-mode corner) must lose,
# about 10 % under the values measured when the gate was added (2026-12-11:
# cathedral bottom 97 %, face corner 82 %). The kept zone (top band / centre)
# must keep its ink within tolerance (measured 0.2 %).
MIN_BOTTOM_DROP = 0.75
MAX_TOP_CHANGE = 0.15
BAND = 0.20  # top and bottom fifth of the picture height


def _ink(svg: Path, image_size: tuple[int, int]) -> np.ndarray:
    """Simulated darkness (0 - 1) of the plot inside the image, at a small size."""
    width_mm, height_mm = get_svg_paper_size(svg)
    plot = simulate_plot(parse_svg_strokes(svg), width_mm, height_mm, dpi_px_per_mm=PX_PER_MM)
    placement = get_image_placement(svg, image_size)
    box = tuple(
        round(v * PX_PER_MM)
        for v in (
            placement.x,
            placement.y,
            placement.x + placement.width,
            placement.y + placement.height,
        )
    )
    crop = plot.convert("L").crop(box)
    return 1.0 - np.asarray(crop.resize((200, 150), Image.Resampling.BOX), dtype=np.float64) / 255.0


def test_bottom_vignette_leaves_the_lower_floor_unfinished(tmp_path: Path) -> None:
    assert CATHEDRAL.exists(), f"missing gallery source: {CATHEDRAL}"
    plain = tmp_path / "plain.svg"
    faded = tmp_path / "faded.svg"
    convert_preset(CATHEDRAL, "hatch", plain)
    convert_preset(CATHEDRAL, "hatch", faded, "-f", FILTER)

    size = Image.open(CATHEDRAL).size
    before, after = _ink(plain, size), _ink(faded, size)
    rows = before.shape[0]
    top = slice(0, int(rows * BAND))
    bottom = slice(int(rows * (1.0 - BAND)), rows)

    drop = 1.0 - after[bottom].mean() / before[bottom].mean()
    change = abs(after[top].mean() / before[top].mean() - 1.0)
    report = f"bottom ink -{drop:.0%}, top ink change {change:.1%}"
    assert drop >= MIN_BOTTOM_DROP, report
    assert change <= MAX_TOP_CHANGE, report


def test_edges_vignette_keeps_the_centre(tmp_path: Path) -> None:
    """The centre keeps its ink; the corners lose most of theirs (edges mode)."""
    face = REFERENCE_DIR / "face.jpg"
    plain = tmp_path / "plain.svg"
    faded = tmp_path / "faded.svg"
    convert_preset(face, "hatch", plain)
    convert_preset(
        face, "hatch", faded, "-f", "vignette:mode=edges,strength=0.85,inner=0.35,outer=0.9"
    )

    size = Image.open(face).size
    before, after = _ink(plain, size), _ink(faded, size)
    height, width = before.shape
    centre = (
        slice(int(height * 0.4), int(height * 0.6)),
        slice(int(width * 0.4), int(width * 0.6)),
    )
    corner = np.zeros_like(before, dtype=bool)
    corner[: int(height * 0.15), : int(width * 0.15)] = True

    centre_change = abs(after[centre].mean() / before[centre].mean() - 1.0)
    corner_drop = 1.0 - after[corner].mean() / before[corner].mean()
    report = f"centre change {centre_change:.1%}, corner ink -{corner_drop:.0%}"
    assert centre_change <= MAX_TOP_CHANGE, report
    assert corner_drop >= MIN_BOTTOM_DROP, report
