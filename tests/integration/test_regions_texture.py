"""Real-foliage check for regions auto texture styles (#296)."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest
from PIL import Image

from penpath.core.drawing.pfm_regions import RegionsSettings, regions_strokes

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
TREE = FIXTURES / "images" / "colour" / "christmas_tree.jpg"


@pytest.mark.slow
def test_public_domain_tree_foliage_classifies_as_grain(tmp_path: Path) -> None:
    """The CC0 Christmas tree foliage is fine isotropic texture, not flow."""
    debug = tmp_path / "tree.csv"
    with Image.open(TREE) as opened:
        image = opened.convert("L").resize((320, 404), Image.Resampling.LANCZOS)
    settings = RegionsSettings(colour=str(TREE), auto_style=True, debug_csv=str(debug))
    strokes = regions_strokes(image, settings, pixels_per_mm=2.0, pen_width_mm=0.4)
    assert strokes
    with debug.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    total = sum(float(row["area_mm2"]) for row in rows)
    grain = sum(float(row["area_mm2"]) for row in rows if row["texture"] == "grain")
    assert grain / total >= 0.20, f"grain share {grain / total:.2f}; classes: {rows}"
    assert all("broad_coherence" in row for row in rows)
