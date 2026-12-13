"""Experiment #248: VOC-region styles vs single-style baselines.

Run by path, not through pytest:

    uv run python tests/benchmarks/exp248_semantic_regions.py

Per photo: ``pen_and_ink`` baseline (public convert), then a region
variant — person/animal regions drawn with ``pen_and_ink``, other
non-background classes with ``hatch``, background left as paper — built
by running each PFM on a white-masked copy at the baseline's working
resolution and merging + optimising the strokes. Sheets (original,
label map, baseline, region variant) and the results table land in
``docs/images/exp248/``.
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from penpath.api import convert, evaluate, preview
from penpath.core.drawing.pfm_hatch import HatchSettings, hatch_strokes
from penpath.core.drawing.pfm_pen_and_ink import PenAndInkSettings, pen_and_ink_strokes
from penpath.core.geometry.pipeline import optimize
from penpath.core.image.semantic_segment import VOC_CLASSES, semantic_labels

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "docs" / "images" / "exp248"
PHOTOS = {
    "face": ROOT / "tests" / "fixtures" / "images" / "reference" / "face.jpg",
    "santa": ROOT / "tests" / "fixtures" / "images" / "reference" / "santa.jpg",
    "cat": ROOT / "docs" / "images" / "sources" / "cat.jpg",
    "cathedral": ROOT / "docs" / "images" / "sources" / "cathedral.jpg",
    "photo": ROOT / "tests" / "fixtures" / "images" / "reference" / "photo.jpg",
}
FOREGROUND = [
    VOC_CLASSES.index(name) for name in ("person", "cat", "dog", "bird", "cow", "horse", "sheep")
]
_PALETTE = [(i * 67 % 255, i * 113 % 255, i * 149 % 255) for i in range(21)]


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


def _label_sheet(labels: np.ndarray) -> Image.Image:
    """Colourised label map with a legend of the classes present."""
    colour = np.zeros((*labels.shape, 3), dtype=np.uint8)
    for index, rgb in enumerate(_PALETTE):
        colour[labels == index] = rgb
    image = Image.fromarray(colour)
    present = [VOC_CLASSES[i] for i in range(21) if (labels == i).any()]
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, 260, 14 * len(present) + 4], fill=(255, 255, 255))
    for row, name in enumerate(present):
        draw.text((4, 4 + 14 * row), name, fill=(0, 0, 0))
    return image


def _masked(image: Image.Image, keep: np.ndarray) -> Image.Image:
    """The photo with everything outside ``keep`` painted paper-white."""
    array = np.asarray(image.convert("RGB")).copy()
    array[~keep] = 255
    return Image.fromarray(array)


def _row(photo: str, variant: str, result: object, taken: float) -> str:
    cost = result.machine_cost["total"]  # type: ignore[attr-defined]
    return (
        f"| {photo} | {variant} | {result.likeness:.3f} | {result.edge_likeness:.3f} "  # type: ignore[attr-defined]
        f"| {result.tone_likeness:.3f} | {cost['num_strokes']} "
        f"| {cost['pen_up_travel_mm']:.0f} | {cost['num_short_segments']} | {taken:.1f}s |"
    )


def main() -> None:
    """Run baseline vs region-variant comparisons and write sheets."""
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
            photo,
            pfm="pen_and_ink",
            settings={"seed": 42},
            use_vpype=False,
            max_resolution_px=768,
        )
        taken = time.perf_counter() - start
        result = evaluate(photo, baseline, coverage_warn_pct=0)
        rows.append(_row(name, "pen_and_ink", result, taken))

        working = source.convert("RGB").resize(baseline.working_size_px, Image.Resampling.BICUBIC)
        pixels_per_mm = baseline.working_size_px[0] / baseline.image_placement.width
        pen_width = baseline.pens[0].width_mm
        start = time.perf_counter()
        labels = semantic_labels(working, "lraspp")
        label_time = time.perf_counter() - start
        notes.append(f"labels on {name}: {label_time:.2f}s")

        foreground = np.isin(labels, FOREGROUND)
        other = (labels != 0) & ~foreground
        tiles: list[tuple[str, Image.Image]] = [
            (f"original {name}", source),
            ("labels", _label_sheet(labels)),
        ]
        preview_path = OUT_DIR / f"{name}_baseline.png"
        preview(baseline, preview_path)
        tiles.append(("pen_and_ink", Image.open(preview_path)))

        if not foreground.any() and not other.any():
            notes.append(f"{name}: all-background labels — region variant would be blank")
            sys.stderr.write(f"{name}: degenerate all-background labels\n")
            _tile(tiles, OUT_DIR / f"{name}_sheet.png")
            continue
        start = time.perf_counter()
        strokes = []
        if foreground.any():
            strokes += pen_and_ink_strokes(
                _masked(working, foreground),
                PenAndInkSettings(seed=42),
                pixels_per_mm,
                pen_width,
            )
        if other.any():
            strokes += hatch_strokes(
                _masked(working, other), HatchSettings(seed=42), pixels_per_mm, pen_width
            )
        merged = optimize(strokes, baseline.paper)
        taken = time.perf_counter() - start
        drawing = replace(baseline, strokes_by_pen=[merged])
        result = evaluate(photo, drawing, coverage_warn_pct=0)
        rows.append(_row(name, "regions-v1", result, taken))
        preview_path = OUT_DIR / f"{name}_regions.png"
        preview(drawing, preview_path)
        tiles.append(("regions-v1", Image.open(preview_path)))
        _tile(tiles, OUT_DIR / f"{name}_sheet.png")
        sys.stderr.write(f"{name}: regions {taken:.1f}s\n")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report = "\n".join([*rows, "", *[f"- {note}" for note in notes], ""])
    (OUT_DIR / "results.md").write_text(report, encoding="utf-8")
    sys.stderr.write(report)


if __name__ == "__main__":
    main()
