"""Experiment #245 follow-up: threshold sweep and hatch-under for line art.

Run by path, not through pytest:

    uv run python tests/benchmarks/exp245_sweep.py

Sweeps the trace threshold for Informative Drawings (contour style) and
tries a light hatch underneath, against the contour PFM baseline. This
checks whether the earlier "viable" verdict (which used a single
threshold) survives tuning. Sheets and the table land in
``docs/images/exp245/``.
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import replace
from pathlib import Path

from PIL import Image, ImageDraw

from penpath.api import convert, evaluate, preview
from penpath.core.drawing.pfm_hatch import HatchSettings, hatch_strokes
from penpath.core.drawing.pfm_line_art import LineArtSettings, line_art_strokes
from penpath.core.geometry.pipeline import optimize

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "docs" / "images" / "exp245"
PHOTOS = {
    "santa": ROOT / "tests" / "fixtures" / "images" / "reference" / "santa.jpg",
    "face": ROOT / "tests" / "fixtures" / "images" / "reference" / "face.jpg",
    "owl": ROOT / "docs" / "images" / "sources" / "owl.jpg",
    "cat": ROOT / "docs" / "images" / "sources" / "cat.jpg",
}
THRESHOLDS = [0.3, 0.4, 0.5, 0.6, 0.7]


def _tile(images: list[tuple[str, Image.Image]], path: Path) -> None:
    height = 240
    tiles = []
    for label, image in images:
        tile = image.convert("RGB").copy()
        tile.thumbnail((height, height))
        canvas = Image.new("RGB", (tile.width, height + 18), (255, 255, 0))
        canvas.paste(tile, (0, 18))
        ImageDraw.Draw(canvas).text((4, 4), label, fill=(0, 0, 0))
        tiles.append(canvas)
    sheet = Image.new("RGB", (sum(t.width for t in tiles), height + 18), (255, 255, 255))
    x = 0
    for tile in tiles:
        sheet.paste(tile, (x, 0))
        x += tile.width
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(path)


def _row(photo: str, variant: str, result: object, taken: float) -> str:
    cost = result.machine_cost["total"]  # type: ignore[attr-defined]
    return (
        f"| {photo} | {variant} | {result.likeness:.3f} | {result.edge_likeness:.3f} "  # type: ignore[attr-defined]
        f"| {result.tone_likeness:.3f} | {cost['num_strokes']} "
        f"| {cost['pen_up_travel_mm']:.0f} | {cost['num_short_segments']} | {taken:.1f}s |"
    )


def main() -> None:
    """Sweep thresholds, then test hatch-under at the best threshold."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--photos", nargs="*", default=list(PHOTOS), choices=list(PHOTOS))
    args = parser.parse_args()

    header = (
        "| photo | variant | likeness | edge | tone | strokes | travel mm | short segs | time |"
    )
    rows = [header, "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for name in args.photos:
        photo = PHOTOS[name]
        source = Image.open(photo).convert("RGB")
        start = time.perf_counter()
        baseline = convert(
            photo, pfm="contour", settings={"seed": 42}, use_vpype=False, max_resolution_px=768
        )
        taken = time.perf_counter() - start
        result = evaluate(photo, baseline, coverage_warn_pct=0)
        rows.append(_row(name, "contour", result, taken))
        tiles: list[tuple[str, Image.Image]] = [(f"original {name}", source)]
        preview_path = OUT_DIR / f"{name}_contour.png"
        preview(baseline, preview_path)
        tiles.append(("contour", Image.open(preview_path)))

        working = source.resize(baseline.working_size_px, Image.Resampling.BICUBIC)
        ppm = baseline.working_size_px[0] / baseline.image_placement.width
        pen_width = baseline.pens[0].width_mm
        best: tuple[float, object] | None = None
        for threshold in THRESHOLDS:
            settings = LineArtSettings(model="informative-contour", threshold=threshold)
            start = time.perf_counter()
            strokes = line_art_strokes(working, settings, ppm, pen_width)
            drawing = replace(baseline, strokes_by_pen=[optimize(strokes, baseline.paper)])
            taken = time.perf_counter() - start
            result = evaluate(photo, drawing, coverage_warn_pct=0)
            rows.append(_row(name, f"inf@{threshold}", result, taken))
            if best is None or result.likeness > best[0]:
                best = (result.likeness, drawing)
            sys.stderr.write(f"{name}/inf@{threshold}: {result.likeness:.3f}\n")
        # best threshold, with a light hatch underneath
        hatch = hatch_strokes(working, HatchSettings(seed=42), ppm, pen_width)
        combined = [*hatch, *best[1].strokes_by_pen[0]]  # type: ignore[attr-defined]
        drawing = replace(baseline, strokes_by_pen=[optimize(combined, baseline.paper)])
        result = evaluate(photo, drawing, coverage_warn_pct=0)
        rows.append(_row(name, "hatch+inf", result, 0.0))
        preview_path = OUT_DIR / f"{name}_hatch_inf.png"
        preview(drawing, preview_path)
        tiles.append(("hatch+inf", Image.open(preview_path)))
        preview_path = OUT_DIR / f"{name}_best_inf.png"
        preview(best[1], preview_path)
        tiles.append(("best inf", Image.open(preview_path)))
        _tile(tiles, OUT_DIR / f"{name}_sweep_sheet.png")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report = "\n".join([*rows, ""])
    (OUT_DIR / "sweep_results.md").write_text(report, encoding="utf-8")
    sys.stderr.write(report)


if __name__ == "__main__":
    main()
