"""Experiment #245: learned line-art models traced to pen strokes vs ``contour``.

Run by path, not through pytest:

    uv run python tests/benchmarks/exp245_line_art.py
    uv run python tests/benchmarks/exp245_line_art.py --photos santa owl

For each photo: the shipped ``contour`` PFM as baseline, then each line-art
model traced with :func:`penpath.core.drawing.pfm_line_art.line_art_strokes`
at the contour drawing's working resolution. Every candidate is evaluated
against the original photo and previewed; sheets and the results table land
in ``docs/images/exp245/``.
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import replace
from pathlib import Path

from PIL import Image, ImageDraw

from penpath.api import convert, evaluate, preview
from penpath.core.drawing.pfm_line_art import LineArtSettings, line_art_darkness, line_art_strokes
from penpath.core.geometry.pipeline import optimize

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "docs" / "images" / "exp245"
PHOTOS = {
    "santa": ROOT / "tests" / "fixtures" / "images" / "reference" / "santa.jpg",
    "face": ROOT / "tests" / "fixtures" / "images" / "reference" / "face.jpg",
    "owl": ROOT / "docs" / "images" / "sources" / "owl.jpg",
    "cat": ROOT / "docs" / "images" / "sources" / "cat.jpg",
}
VARIANTS: dict[str, LineArtSettings] = {
    "inf-contour": LineArtSettings(model="informative-contour", threshold=0.5),
    "inf-anime": LineArtSettings(model="informative-anime", threshold=0.35),
    "anime2sketch": LineArtSettings(model="anime2sketch", threshold=0.35),
    "u2net-portrait": LineArtSettings(model="u2net-portrait", threshold=0.5),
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
    """Run the line-art comparison and write sheets plus the results table."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--photos", nargs="*", default=list(PHOTOS), choices=list(PHOTOS))
    args = parser.parse_args()

    header = (
        "| photo | variant | likeness | edge | tone | strokes | travel mm | short segs | time |"
    )
    rows = [header]
    rows.append("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    notes: list[str] = []
    for name in args.photos:
        photo = PHOTOS[name]
        source = Image.open(photo)
        start = time.perf_counter()
        baseline = convert(
            photo, pfm="contour", settings={"seed": 42}, use_vpype=False, max_resolution_px=768
        )
        taken = time.perf_counter() - start
        result = evaluate(photo, baseline, coverage_warn_pct=0)
        rows.append(_row(name, "contour (baseline)", result, taken))
        tiles: list[tuple[str, Image.Image]] = [(f"original {name}", source)]
        preview_path = OUT_DIR / f"{name}_contour.png"
        preview(baseline, preview_path)
        tiles.append(("contour", Image.open(preview_path)))

        working = source.convert("RGB").resize(baseline.working_size_px, Image.Resampling.BICUBIC)
        pixels_per_mm = baseline.working_size_px[0] / baseline.image_placement.width
        pen_width = baseline.pens[0].width_mm
        for variant, settings in VARIANTS.items():
            start = time.perf_counter()
            model_start = time.perf_counter()
            darkness = line_art_darkness(working, settings.model)
            model_time = time.perf_counter() - model_start
            traced = line_art_strokes(working, settings, pixels_per_mm, pen_width)
            # Same geometry optimisation convert applies to the baseline,
            # otherwise travel is dominated by skeleton trace order.
            strokes = optimize(traced, baseline.paper)
            taken = time.perf_counter() - start
            drawing = replace(baseline, strokes_by_pen=[strokes])
            result = evaluate(photo, drawing, coverage_warn_pct=0)
            rows.append(_row(name, variant, result, taken))
            notes.append(f"{variant} inference on {name}: {model_time:.1f}s")
            if variant == "inf-contour":
                raw = Image.fromarray(((1.0 - darkness) * 255).astype("uint8"))
                tiles.append(("inf-contour raw", raw))
            preview_path = OUT_DIR / f"{name}_{variant}.png"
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
