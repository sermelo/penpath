"""Experiment #246: MobileSAM prompt masks vs the automatic cut-out subjects.

Run by path, not through pytest:

    uv run python tests/benchmarks/exp246_mobilesam.py

For each case it encodes once with MobileSAM, answers the prompts, and
compares against ``subject_mask`` (people / any) by IoU and by eye
(sheets in ``docs/images/exp246/``). The astronaut photo gets separate
person and helmet prompts, a combined prompt, and a negative point on
the moon — the cases automatic cut-out gets wrong.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from penpath.core.image.cutout import subject_mask
from penpath.core.image.sam_segment import PromptSegmenter

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "docs" / "images" / "exp246"
REF = ROOT / "tests" / "fixtures" / "images" / "reference"
SRC = ROOT / "docs" / "images" / "sources"

# (photo, label, [(fx, fy, label-or-None)], box fractions or None)
CASES: list[
    tuple[Path, str, list[tuple[float, float, int]], tuple[float, float, float, float] | None]
] = [
    (REF / "face.jpg", "astronaut person", [(0.55, 0.50, 1)], None),
    (REF / "face.jpg", "astronaut helmet", [(0.22, 0.84, 1)], None),
    (REF / "face.jpg", "astronaut person+helmet", [(0.55, 0.50, 1), (0.22, 0.84, 1)], None),
    (REF / "face.jpg", "astronaut person, moon negative", [(0.55, 0.50, 1), (0.15, 0.25, 0)], None),
    (REF / "santa.jpg", "santa face", [(0.53, 0.38, 1)], None),
    (SRC / "owl.jpg", "owl point", [(0.45, 0.55, 1)], None),
    (SRC / "owl.jpg", "owl box", [], (0.16, 0.06, 0.78, 0.98)),
    (SRC / "cat.jpg", "cat head", [(0.48, 0.45, 1)], None),
    (REF / "photo.jpg", "mountain point", [(0.25, 0.48, 1)], None),
]


def _iou(a_bool: np.ndarray, b_soft: np.ndarray) -> float:
    a = np.asarray(a_bool, dtype=bool)
    b = np.asarray(b_soft) > 0.5
    union = int((a | b).sum())
    return float((a & b).sum() / union) if union else 1.0


def _overlay(image: Image.Image, mask_bool: np.ndarray) -> Image.Image:
    array = np.asarray(image.convert("RGB")).astype(float)
    selected = np.asarray(mask_bool, dtype=bool)
    array[~selected] = array[~selected] * 0.25 + 191.0
    return Image.fromarray(array.astype("uint8"))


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


def main() -> None:
    """Run all prompt cases and write sheets plus the results table."""
    rows = ["| photo | case | score | mask % | IoU vs people | IoU vs any | encode s | decode s |"]
    rows.append("|---|---|---:|---:|---:|---:|---:|---:|")
    segmenter = PromptSegmenter()
    cutout_cache: dict[tuple[Path, str], object] = {}
    sheet_for: dict[Path, list[tuple[str, Image.Image]]] = {}

    def cutout(photo: Path, subject: str) -> object:
        key = (photo, subject)
        if key not in cutout_cache:
            cutout_cache[key] = subject_mask(Image.open(photo), subject)  # type: ignore[arg-type]
        return cutout_cache[key]

    for photo, label, fractions, box_frac in CASES:
        image = Image.open(photo).convert("RGB")
        width, height = image.size
        points = [(fx * width, fy * height) for fx, fy, _ in fractions]
        labels = [value for _, _, value in fractions]
        box = (
            None
            if box_frac is None
            else tuple(f * s for f, s in zip(box_frac, (width, height, width, height), strict=True))
        )  # type: ignore[assignment]
        start = time.perf_counter()
        segmenter.encode(image)
        encode_s = time.perf_counter() - start
        start = time.perf_counter()
        masks, scores = segmenter.masks(points or None, labels or None, box)
        decode_s = time.perf_counter() - start
        best = masks[int(scores.argmax())]

        people = cutout(photo, "people")
        any_mask = cutout(photo, "any")
        case_row = (
            f"| {photo.name} | {label} | {float(scores.max()):.3f} "
            f"| {100 * float(best.mean()):.1f} | {_iou(best, people):.3f} "
            f"| {_iou(best, any_mask):.3f} | {encode_s:.2f} | {decode_s:.2f} |"
        )
        rows.append(case_row)
        sys.stderr.write(f"{photo.name}/{label}: score {float(scores.max()):.3f}\n")

        if photo not in sheet_for:
            dotted = image.copy()
            draw = ImageDraw.Draw(dotted)
            for (_fx, _fy, value), (px, py) in zip(fractions, points, strict=True):
                color = (255, 0, 0) if value else (0, 0, 255)
                draw.ellipse([px - 9, py - 9, px + 9, py + 9], outline=color, width=4)
            sheet_for[photo] = [(f"original {photo.stem}", dotted)]
            sheet_for[photo].append(
                ("cutout people", _overlay(image, __import__("numpy").asarray(people) > 0.5))
            )
            sheet_for[photo].append(
                ("cutout any", _overlay(image, __import__("numpy").asarray(any_mask) > 0.5))
            )
        sheet_for[photo].append((label, _overlay(image, best)))

    for photo, tiles in sheet_for.items():
        _tile(tiles, OUT_DIR / f"{photo.stem}_sheet.png")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report = "\n".join([*rows, ""])
    (OUT_DIR / "results.md").write_text(report, encoding="utf-8")
    sys.stderr.write(report)


if __name__ == "__main__":
    main()
