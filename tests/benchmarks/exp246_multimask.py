"""Experiment #246 follow-up: multi-mask candidates resolve granularity.

Run by path, not through pytest:

    uv run python tests/benchmarks/exp246_multimask.py

For each photo it shows the candidate masks the standard-protocol decoder
returns (whole/part/subpart), and compares the single-mask (AnyLabeling)
selection against picking the multi-mask candidate with the best IoU.
Sheets and the table land in ``docs/images/exp246/``.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from penpath.core.image.sam_multimask import prompt_masks
from penpath.core.image.sam_segment import PromptSegmenter

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "docs" / "images" / "exp246"
PHOTOS: dict[str, tuple[Path, tuple[float, float]]] = {
    "santa": (ROOT / "tests" / "fixtures" / "images" / "reference" / "santa.jpg", (0.53, 0.38)),
    "face": (ROOT / "tests" / "fixtures" / "images" / "reference" / "face.jpg", (0.55, 0.50)),
    "owl": (ROOT / "docs" / "images" / "sources" / "owl.jpg", (0.45, 0.55)),
    "cat": (ROOT / "docs" / "images" / "sources" / "cat.jpg", (0.48, 0.45)),
}


def _tile(images: list[tuple[str, Image.Image]], path: Path) -> None:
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


def _overlay(image: Image.Image, mask: np.ndarray) -> Image.Image:
    array = np.asarray(image.convert("RGB")).astype(float)
    array[~mask] = array[~mask] * 0.25 + 191.0
    return Image.fromarray(array.astype("uint8"))


def main() -> None:
    """Show candidate masks per photo and write sheets plus the table."""
    rows = ["| photo | candidates (frac / IoU) | single-mask frac | best multi frac |"]
    rows.append("|---|---|---|---|")
    segmenter = PromptSegmenter()
    for name, (photo, (fx, fy)) in PHOTOS.items():
        source = Image.open(photo).convert("RGB")
        width, height = source.size
        point = [(fx * width, fy * height)]
        start = time.perf_counter()
        masks, scores = prompt_masks(source, point)
        multi_time = time.perf_counter() - start
        segmenter.encode(source)
        single = segmenter.mask(point)
        candidate_text = ", ".join(
            f"{100 * float(m.mean()):.0f}%/{s:.2f}" for m, s in zip(masks, scores, strict=True)
        )
        rows.append(
            f"| {name} | {candidate_text} | {100 * float(single.mean()):.0f}% "
            f"| {100 * float(masks[int(scores.argmax())].mean()):.0f}% |"
        )
        tiles: list[tuple[str, Image.Image]] = [(f"original {name}", source)]
        for index, mask in enumerate(masks):
            tiles.append((f"multi[{index}] {scores[index]:.2f}", _overlay(source, mask)))
        tiles.append(("single", _overlay(source, single)))
        _tile(tiles, OUT_DIR / f"{name}_multimask_sheet.png")
        sys.stderr.write(f"{name}: {len(masks)} candidates in {multi_time:.2f}s\n")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report = "\n".join([*rows, ""])
    (OUT_DIR / "multimask_results.md").write_text(report, encoding="utf-8")
    sys.stderr.write(report)


if __name__ == "__main__":
    main()
