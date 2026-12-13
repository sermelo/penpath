"""Experiment #248 (follow-up): per-region styles — the right baselines.

Run by path, not through pytest:

    uv run python tests/benchmarks/exp248_regions_compare.py

Compares three ways to get per-region treatment, plus a single-style
reference, all evaluated against the original photo:

- ``pen_and_ink`` — single style everywhere (reference).
- ``regions`` — the shipped colour-segmentation PFM (#240).
- ``semantic-v1`` — VOC labels: person/animal ``pen_and_ink``, other
  classes ``hatch``, background paper (#248 experiment).
- ``mobile-sam`` — a point prompt on the subject selects it (``pen_and_ink``),
  background paper (#246 module, copied in for this comparison).

Sheets and the table land in ``docs/images/exp248/``.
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
from penpath.core.image.sam_segment import PromptSegmenter
from penpath.core.image.semantic_segment import VOC_CLASSES, semantic_labels

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "docs" / "images" / "exp248"
PHOTOS: dict[str, tuple[Path, tuple[float, float]]] = {
    "santa": (ROOT / "tests" / "fixtures" / "images" / "reference" / "santa.jpg", (0.53, 0.38)),
    "face": (ROOT / "tests" / "fixtures" / "images" / "reference" / "face.jpg", (0.55, 0.50)),
    "owl": (ROOT / "docs" / "images" / "sources" / "owl.jpg", (0.45, 0.55)),
    "cat": (ROOT / "docs" / "images" / "sources" / "cat.jpg", (0.48, 0.45)),
    "cathedral": (ROOT / "docs" / "images" / "sources" / "cathedral.jpg", (0.5, 0.6)),
    "photo": (ROOT / "tests" / "fixtures" / "images" / "reference" / "photo.jpg", (0.25, 0.48)),
}
_FG_NAMES = ("person", "cat", "dog", "bird", "cow", "horse", "sheep")
FOREGROUND = [VOC_CLASSES.index(name) for name in _FG_NAMES]


def _tile(images: list[tuple[str, Image.Image]], path: Path) -> None:
    """Write a labelled horizontal sheet of same-height tiles."""
    height = 260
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


def _masked(image: Image.Image, keep: np.ndarray) -> Image.Image:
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


def _draw_from_strokes(photo: Path, base: object, strokes: list[object]) -> object:
    merged = optimize(strokes, base.paper)  # type: ignore[attr-defined]
    return replace(base, strokes_by_pen=[merged])


def main() -> None:
    """Compare per-region approaches and write sheets plus the table."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--photos", nargs="*", default=list(PHOTOS), choices=list(PHOTOS))
    args = parser.parse_args()

    header = (
        "| photo | variant | likeness | edge | tone | strokes | travel mm | short segs | time |"
    )
    rows = [header, "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    notes: list[str] = []
    segmenter = PromptSegmenter()
    for name in args.photos:
        photo, (fx, fy) = PHOTOS[name]
        source = Image.open(photo).convert("RGB")
        tiles: list[tuple[str, Image.Image]] = [(f"original {name}", source)]

        start = time.perf_counter()
        baseline = convert(
            photo, pfm="pen_and_ink", settings={"seed": 42}, use_vpype=False, max_resolution_px=768
        )
        taken = time.perf_counter() - start
        result = evaluate(photo, baseline, coverage_warn_pct=0)
        rows.append(_row(name, "pen_and_ink", result, taken))
        preview_path = OUT_DIR / f"{name}_penandink.png"
        preview(baseline, preview_path)
        tiles.append(("pen_and_ink", Image.open(preview_path)))

        start = time.perf_counter()
        regions = convert(
            photo, pfm="regions", settings={"seed": 42}, use_vpype=False, max_resolution_px=768
        )
        taken = time.perf_counter() - start
        result = evaluate(photo, regions, coverage_warn_pct=0)
        rows.append(_row(name, "regions (existing)", result, taken))
        preview_path = OUT_DIR / f"{name}_regions.png"
        preview(regions, preview_path)
        tiles.append(("regions", Image.open(preview_path)))

        working = source.resize(baseline.working_size_px, Image.Resampling.BICUBIC)
        ppm = baseline.working_size_px[0] / baseline.image_placement.width
        pen_width = baseline.pens[0].width_mm
        start = time.perf_counter()
        labels = semantic_labels(working, "lraspp")
        label_time = time.perf_counter() - start
        notes.append(f"labels on {name}: {label_time:.2f}s")
        foreground = np.isin(labels, FOREGROUND)
        other = (labels != 0) & ~foreground
        if foreground.any() or other.any():
            strokes: list[object] = []
            if foreground.any():
                strokes += pen_and_ink_strokes(
                    _masked(working, foreground), PenAndInkSettings(seed=42), ppm, pen_width
                )
            if other.any():
                strokes += hatch_strokes(
                    _masked(working, other), HatchSettings(seed=42), ppm, pen_width
                )
            start = time.perf_counter()
            drawing = _draw_from_strokes(photo, baseline, strokes)
            taken = time.perf_counter() - start
            result = evaluate(photo, drawing, coverage_warn_pct=0)
            rows.append(_row(name, "semantic-v1", result, taken))
            preview_path = OUT_DIR / f"{name}_semantic.png"
            preview(drawing, preview_path)
            tiles.append(("semantic-v1", Image.open(preview_path)))
        else:
            notes.append(f"{name}: all-background VOC labels (no semantic-v1)")

        width, height = source.size
        point = [(fx * width, fy * height)]
        start = time.perf_counter()
        segmenter.encode(source)
        subject_mask = segmenter.mask(point)
        taken = time.perf_counter() - start
        notes.append(
            f"mobile-sam on {name}: {taken:.2f}s (subject {100 * float(subject_mask.mean()):.0f}%)"
        )
        small = Image.fromarray((subject_mask * 255).astype(np.uint8)).resize(
            baseline.working_size_px, Image.Resampling.NEAREST
        )
        subject = np.asarray(small) > 127
        strokes = pen_and_ink_strokes(
            _masked(working, subject), PenAndInkSettings(seed=42), ppm, pen_width
        )
        drawing = _draw_from_strokes(photo, baseline, strokes)
        result = evaluate(photo, drawing, coverage_warn_pct=0)
        rows.append(_row(name, "mobile-sam", result, taken))
        preview_path = OUT_DIR / f"{name}_mobilesam.png"
        preview(drawing, preview_path)
        tiles.append(("mobile-sam", Image.open(preview_path)))
        _tile(tiles, OUT_DIR / f"{name}_sheet.png")
        sys.stderr.write(f"{name}: done\n")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report = "\n".join([*rows, "", *[f"- {note}" for note in notes], ""])
    (OUT_DIR / "results.md").write_text(report, encoding="utf-8")
    sys.stderr.write(report)


if __name__ == "__main__":
    main()
