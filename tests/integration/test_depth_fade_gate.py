"""Gate for the depth_fade filter (thresholds recorded in docs/TESTING.md).

Converts ``face.jpg`` with and without ``-f depth_fade:depth=face_depth.png``
through the real CLI (A5, one 0.4 mm pen, ``--max-coverage 1``), simulates both
plots and compares their ink inside the subject and in the background, using
the same subject mask the filter uses. ``face_depth.png`` was made with Depth
Anything V2 Small (see the fixtures README).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from hatch_gate import REFERENCE_DIR, convert_preset
from PIL import Image
from sketch_lines_gate import PX_PER_MM

from penpath.core import get_image_placement, get_svg_paper_size, parse_svg_strokes, simulate_plot
from penpath.core.image.depth import load_depth, subject_mask

pytestmark = pytest.mark.slow

FACE = REFERENCE_DIR / "face.jpg"
DEPTH = REFERENCE_DIR / "face_depth.png"
STRENGTH = 0.6
# Least share of its ink the background must lose, per PFM, about 10 % under
# the values measured when the gate was added (2026-11-29: hatch 34 %,
# flow_hatch 64 %, engraving 68 %, sketch_lines 89 %). The filter asks for
# 60 %; Hatch draws tone in fixed steps, so a lighter background often keeps
# one layer of lines.
MIN_BACKGROUND_DROP = {"hatch": 0.30, "flow_hatch": 0.58, "engraving": 0.61, "sketch_lines": 0.80}
# The subject keeps its ink within this relative change (measured 0.3 - 9.7 %).
MAX_SUBJECT_CHANGE = 0.15


def _ink(svg: Path, mask_size: tuple[int, int]) -> np.ndarray:
    """Simulated darkness (0 - 1) of the plot inside the image, at ``mask_size``."""
    width_mm, height_mm = get_svg_paper_size(svg)
    plot = simulate_plot(parse_svg_strokes(svg), width_mm, height_mm, dpi_px_per_mm=PX_PER_MM)
    placement = get_image_placement(svg, Image.open(FACE).size)
    box = tuple(
        round(v * PX_PER_MM)
        for v in (
            placement.x,
            placement.y,
            placement.x + placement.width,
            placement.y + placement.height,
        )
    )
    crop = plot.convert("L").crop(box).resize(mask_size, Image.Resampling.BOX)
    return 1.0 - np.asarray(crop, dtype=np.float64) / 255.0


@pytest.mark.parametrize("pfm", sorted(MIN_BACKGROUND_DROP))
def test_depth_fade_lightens_the_background_and_keeps_the_subject(pfm: str, tmp_path: Path) -> None:
    plain = tmp_path / "plain.svg"
    faded = tmp_path / "faded.svg"
    convert_preset(FACE, pfm, plain)
    convert_preset(FACE, pfm, faded, "-f", f"depth_fade:depth={DEPTH},strength={STRENGTH}")

    size = (200, 250)
    near = subject_mask(load_depth(DEPTH, size))
    subject, background = near > 0.9, near < 0.1
    before, after = _ink(plain, size), _ink(faded, size)

    drop = 1.0 - after[background].mean() / before[background].mean()
    change = abs(after[subject].mean() / before[subject].mean() - 1.0)
    report = f"{pfm}: background ink -{drop:.0%}, subject ink change {change:.1%}"
    assert drop >= MIN_BACKGROUND_DROP[pfm], report
    assert change <= MAX_SUBJECT_CHANGE, report
