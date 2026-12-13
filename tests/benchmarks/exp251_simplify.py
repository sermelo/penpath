"""Experiment #251: AnimeGANv2 simplify vs the plain kuwahara/bilateral filters.

Run by path, not through pytest:

    uv run python tests/benchmarks/exp251_simplify.py

Per photo: ``hatch`` drawings of the original, of the photo after the
existing ``kuwahara`` and ``bilateral`` filters, and after AnimeGANv2
(shinkai/paprika) stylisation — all evaluated against the original
photo. The issue's gate: a model only wins if it clearly beats the
plain filters. Sheets and the results table land in
``docs/images/exp251/``.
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
from penpath.core.drawing.pfm_pen_and_ink import PenAndInkSettings, pen_and_ink_strokes
from penpath.core.geometry.pipeline import optimize
from penpath.core.image.filters import bilateral, kuwahara
from penpath.core.image.stylize import stylize

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "docs" / "images" / "exp251"
PHOTOS = {
    "santa": ROOT / "tests" / "fixtures" / "images" / "reference" / "santa.jpg",
    "cat": ROOT / "docs" / "images" / "sources" / "cat.jpg",
    "owl": ROOT / "docs" / "images" / "sources" / "owl.jpg",
    "cathedral": ROOT / "docs" / "images" / "sources" / "cathedral.jpg",
}


def _tile(images: list[tuple[str, Image.Image]], path: Path) -> None:
    """Write a labelled horizontal sheet of same-height tiles."""
    height = 280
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
    """Run simplify-vs-filters comparisons and write sheets plus the table."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--photos", nargs="*", default=list(PHOTOS), choices=list(PHOTOS))
    args = parser.parse_args()

    header = (
        "| photo | variant | likeness | edge | tone | strokes | travel mm | short segs | time |"
    )
    rows = [header, "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    notes: list[str] = []
    for name in args.photos:
        photo = PHOTOS[name]
        source = Image.open(photo)
        start = time.perf_counter()
        baseline = convert(
            photo, pfm="hatch", settings={"seed": 42}, use_vpype=False, max_resolution_px=768
        )
        taken = time.perf_counter() - start
        result = evaluate(photo, baseline, coverage_warn_pct=0)
        rows.append(_row(name, "hatch original", result, taken))
        tiles: list[tuple[str, Image.Image]] = [(f"original {name}", source)]
        preview_path = OUT_DIR / f"{name}_hatch-original.png"
        preview(baseline, preview_path)
        tiles.append(("hatch original", Image.open(preview_path)))

        working = source.convert("RGB").resize(baseline.working_size_px, Image.Resampling.BICUBIC)
        pixels_per_mm = baseline.working_size_px[0] / baseline.image_placement.width
        pen_width = baseline.pens[0].width_mm
        variants: dict[str, Image.Image] = {"kuwahara": kuwahara(working)}
        variants["bilateral"] = bilateral(working)
        for style in ("shinkai", "paprika"):
            start = time.perf_counter()
            variants[style] = stylize(working, style)
            notes.append(f"{style} stylize on {name}: {time.perf_counter() - start:.1f}s")
        for variant, prepared in variants.items():
            start = time.perf_counter()
            strokes = hatch_strokes(
                prepared.convert("RGB"), HatchSettings(seed=42), pixels_per_mm, pen_width
            )
            taken = time.perf_counter() - start
            drawing = replace(baseline, strokes_by_pen=[optimize(strokes, baseline.paper)])
            result = evaluate(photo, drawing, coverage_warn_pct=0)
            rows.append(_row(name, f"hatch+{variant}", result, taken))
            preview_path = OUT_DIR / f"{name}_hatch-{variant}.png"
            preview(drawing, preview_path)
            tiles.append((f"hatch+{variant}", Image.open(preview_path)))
        if name == "owl":
            for variant, prepared in (("original", working), ("shinkai", variants["shinkai"])):
                start = time.perf_counter()
                strokes = pen_and_ink_strokes(
                    prepared.convert("RGB"),
                    PenAndInkSettings(seed=42),
                    pixels_per_mm,
                    pen_width,
                )
                taken = time.perf_counter() - start
                drawing = replace(baseline, strokes_by_pen=[optimize(strokes, baseline.paper)])
                result = evaluate(photo, drawing, coverage_warn_pct=0)
                rows.append(_row(name, f"pen_and_ink {variant}", result, taken))
        _tile(tiles, OUT_DIR / f"{name}_sheet.png")
        sys.stderr.write(f"{name}: done\n")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report = "\n".join([*rows, "", *[f"- {note}" for note in notes], ""])
    (OUT_DIR / "results.md").write_text(report, encoding="utf-8")
    sys.stderr.write(report)


if __name__ == "__main__":
    main()
