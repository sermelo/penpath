"""Experiment #244: learned edge responses vs XDoG, replace *and* combine.

Run by path, not through pytest:

    uv run python tests/benchmarks/exp244_learned_edges.py
    uv run python tests/benchmarks/exp244_learned_edges.py --photos santa owl

For each photo, ``pen_and_ink`` is drawn with XDoG (baseline), TEED,
DexiNed, and TEED/XDoG combined; ``contour`` with XDoG, TEED and DexiNed.
Every drawing is evaluated against the original, previews are tiled into a
sheet, and the results table lands in ``docs/images/exp244/``. DexiNed needs
its self-export in the model cache (``tests/benchmarks/export244_dexined.py``).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw

from penpath.api import convert, evaluate, preview

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "docs" / "images" / "exp244"
PHOTOS = {
    "santa": ROOT / "tests" / "fixtures" / "images" / "reference" / "santa.jpg",
    "face": ROOT / "tests" / "fixtures" / "images" / "reference" / "face.jpg",
    "owl": ROOT / "docs" / "images" / "sources" / "owl.jpg",
    "cat": ROOT / "docs" / "images" / "sources" / "cat.jpg",
    "cathedral": ROOT / "docs" / "images" / "sources" / "cathedral.jpg",
}
PEN_AND_INK_VARIANTS: dict[str, dict[str, object]] = {
    "p&i xdog": {"seed": 42},
    "p&i teed": {"seed": 42, "edge_model": "teed", "edge_threshold": 0.4},
    "p&i dexined": {"seed": 42, "edge_model": "dexined", "edge_threshold": 0.5},
    "p&i teed+xdog": {
        "seed": 42,
        "edge_model": "teed",
        "edge_threshold": 0.4,
        "combine_edges": True,
    },
    "p&i dexined+xdog": {
        "seed": 42,
        "edge_model": "dexined",
        "edge_threshold": 0.5,
        "combine_edges": True,
    },
}
CONTOUR_VARIANTS: dict[str, dict[str, object]] = {
    "contour xdog": {"seed": 42},
    "contour teed": {"seed": 42, "edge_model": "teed", "edge_threshold": 0.4},
    "contour dexined": {"seed": 42, "edge_model": "dexined", "edge_threshold": 0.5},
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
    """Run replace-and-combine comparisons and write sheets plus the table."""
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
        tiles: list[tuple[str, Image.Image]] = [(f"original {name}", source)]
        for variant, settings in PEN_AND_INK_VARIANTS.items():
            start = time.perf_counter()
            drawing = convert(
                photo, pfm="pen_and_ink", settings=settings, use_vpype=False, max_resolution_px=768
            )
            taken = time.perf_counter() - start
            result = evaluate(photo, drawing, coverage_warn_pct=0)
            rows.append(_row(name, variant, result, taken))
            preview_path = OUT_DIR / f"{name}_{variant.replace(' ', '_').replace('&', 'and')}.png"
            preview(drawing, preview_path)
            tiles.append((variant, Image.open(preview_path)))
            sys.stderr.write(f"{name}/{variant}: {taken:.1f}s\n")
        for variant, settings in CONTOUR_VARIANTS.items():
            start = time.perf_counter()
            drawing = convert(
                photo, pfm="contour", settings=settings, use_vpype=False, max_resolution_px=768
            )
            taken = time.perf_counter() - start
            result = evaluate(photo, drawing, coverage_warn_pct=0)
            rows.append(_row(name, variant, result, taken))
            preview_path = OUT_DIR / f"{name}_{variant.replace(' ', '_')}.png"
            preview(drawing, preview_path)
            tiles.append((variant, Image.open(preview_path)))
            sys.stderr.write(f"{name}/{variant}: {taken:.1f}s\n")
        _tile(tiles, OUT_DIR / f"{name}_sheet.png")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report = "\n".join([*rows, "", *[f"- {note}" for note in notes], ""])
    (OUT_DIR / "results.md").write_text(report, encoding="utf-8")
    sys.stderr.write(report)


if __name__ == "__main__":
    main()
