"""Experiment #250: erase objects with LaMa, then draw.

Run by path, not through pytest:

    uv run python tests/benchmarks/exp250_lama_erase.py

Per case: erase a hand-drawn mask region (helmet, edge strip,
mountain, branch), then draw both the original and the erased photo
with ``pen_and_ink`` and compare — the question is whether the fill
hatches cleanly or shows as a patch. Sheets and the results table
land in ``docs/images/exp250/``.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from penpath.api import convert, evaluate, preview
from penpath.core.image.inpaint import erase_objects

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "docs" / "images" / "exp250"
REF = ROOT / "tests" / "fixtures" / "images" / "reference"
SRC = ROOT / "docs" / "images" / "sources"

# (photo, label, mask fractions (x0, y0, x1, y1), shape)
CASES: list[tuple[Path, str, tuple[float, float, float, float], str]] = [
    (REF / "face.jpg", "erase helmet", (0.06, 0.60, 0.42, 0.97), "ellipse"),
    (REF / "santa.jpg", "erase right edge strip", (0.88, 0.0, 1.0, 1.0), "box"),
    (REF / "photo.jpg", "erase mountain peak", (0.15, 0.36, 0.35, 0.58), "ellipse"),
    (SRC / "owl.jpg", "erase left branch", (0.0, 0.60, 0.30, 0.80), "box"),
]


def _make_mask(
    size: tuple[int, int], box: tuple[float, float, float, float], shape: str
) -> Image.Image:
    mask = Image.new("L", size, 0)
    draw = ImageDraw.Draw(mask)
    x0, y0, x1, y1 = (box[0] * size[0], box[1] * size[1], box[2] * size[0], box[3] * size[1])
    if shape == "ellipse":
        draw.ellipse([x0, y0, x1, y1], fill=255)
    else:
        draw.rectangle([x0, y0, x1, y1], fill=255)
    return mask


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


def _row(case: str, variant: str, result: object, taken: float) -> str:
    cost = result.machine_cost["total"]  # type: ignore[attr-defined]
    return (
        f"| {case} | {variant} | {result.likeness:.3f} | {result.edge_likeness:.3f} "  # type: ignore[attr-defined]
        f"| {result.tone_likeness:.3f} | {cost['num_strokes']} "
        f"| {cost['pen_up_travel_mm']:.0f} | {cost['num_short_segments']} | {taken:.1f}s |"
    )


def main() -> None:
    """Run erase-then-draw cases and write sheets plus the results table."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=int, nargs="*", default=list(range(len(CASES))))
    args = parser.parse_args()

    header = (
        "| case | drawing vs its own photo | likeness | edge | tone | strokes "
        "| travel | short | time |"
    )
    rows = [header, "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    notes: list[str] = []
    with tempfile.TemporaryDirectory(prefix="penpath-exp250-") as tmp:
        for index in args.cases:
            photo, label, box, shape = CASES[index]
            case = f"{photo.stem}: {label}"
            source = Image.open(photo).convert("RGB")
            mask = _make_mask(source.size, box, shape)
            marked = source.copy()
            overlay = np.asarray(marked).astype(float)
            selected = np.asarray(mask) > 0
            overlay[selected] = overlay[selected] * 0.4 + np.array([153.0, 0.0, 0.0])
            tiles: list[tuple[str, Image.Image]] = [
                (f"original {photo.stem}", source),
                ("mask", Image.fromarray(overlay.astype("uint8"))),
            ]
            start = time.perf_counter()
            erased = erase_objects(source, mask)
            notes.append(f"erase on {case}: {time.perf_counter() - start:.1f}s")
            tiles.append(("erased", erased))
            erased_path = Path(tmp) / f"{photo.stem}_erased.png"
            erased.save(erased_path)

            for variant, target in (("original", photo), ("erased", erased_path)):
                start = time.perf_counter()
                drawing = convert(
                    target,
                    pfm="pen_and_ink",
                    settings={"seed": 42},
                    use_vpype=False,
                    max_resolution_px=768,
                )
                taken = time.perf_counter() - start
                result = evaluate(target, drawing, coverage_warn_pct=0)
                rows.append(_row(case, variant, result, taken))
                preview_path = OUT_DIR / f"{photo.stem}_{variant}.png"
                preview(drawing, preview_path)
                tiles.append((variant, Image.open(preview_path)))
            _tile(tiles, OUT_DIR / f"{photo.stem}_sheet.png")
            sys.stderr.write(f"{case}: done\n")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report = "\n".join([*rows, "", *[f"- {note}" for note in notes], ""])
    (OUT_DIR / "results.md").write_text(report, encoding="utf-8")
    sys.stderr.write(report)


if __name__ == "__main__":
    main()
