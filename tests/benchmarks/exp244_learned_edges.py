"""Experiment #244: learned edge responses (TEED) vs XDoG in ``pen_and_ink``.

Run by path, not through pytest:

    uv run python tests/benchmarks/exp244_learned_edges.py
    uv run python tests/benchmarks/exp244_learned_edges.py --photos santa owl

For each photo it converts with the shipped ``pen_and_ink`` defaults (seed 42)
once with XDoG feature lines and once with TEED (``edge_model="teed"``),
evaluates both drawings against the original, times the TEED inference
alone, and writes a side-by-side preview sheet plus a results table under
``docs/images/exp244/``. DexiNed is attempted once and its failure recorded:
the OpenCV-zoo ONNX export is block-quantized QDQ, which onnxruntime's CPU
provider rejects.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw

from penpath.api import convert, evaluate, preview
from penpath.core.drawing.learned_edges import learned_edge_response
from penpath.core.image.depth_model import ModelError

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "docs" / "images" / "exp244"
PHOTOS = {
    "santa": ROOT / "tests" / "fixtures" / "images" / "reference" / "santa.jpg",
    "face": ROOT / "tests" / "fixtures" / "images" / "reference" / "face.jpg",
    "owl": ROOT / "docs" / "images" / "sources" / "owl.jpg",
    "cat": ROOT / "docs" / "images" / "sources" / "cat.jpg",
    "cathedral": ROOT / "docs" / "images" / "sources" / "cathedral.jpg",
}
VARIANTS: dict[str, dict[str, object]] = {
    "xdog": {"seed": 42},
    "teed": {"seed": 42, "edge_model": "teed", "edge_threshold": 0.4},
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


def main() -> None:
    """Run the XDoG-vs-TEED comparison and write sheets plus the results table."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--photos", nargs="*", default=list(PHOTOS), choices=list(PHOTOS))
    args = parser.parse_args()

    rows = ["| photo | variant | likeness | edge | tone | strokes | travel mm | short segs |"]
    rows.append("|---|---|---:|---:|---:|---:|---:|---:|")
    notes: list[str] = []
    for name in args.photos:
        photo = PHOTOS[name]
        source = Image.open(photo)
        teed_time = None
        try:
            start = time.perf_counter()
            learned_edge_response(source, "teed")
            teed_time = time.perf_counter() - start
        except Exception as error:  # ruff: ignore[blind-except] - recorded in the report
            notes.append(f"TEED response failed on {name}: {error}")
        tiles: list[tuple[str, Image.Image]] = [(f"original {name}", source)]
        for variant, settings in VARIANTS.items():
            start = time.perf_counter()
            drawing = convert(
                photo,
                pfm="pen_and_ink",
                settings=settings,
                use_vpype=False,
                max_resolution_px=768,
            )
            taken = time.perf_counter() - start
            result = evaluate(photo, drawing, coverage_warn_pct=0)
            cost = result.machine_cost["total"]
            rows.append(
                f"| {name} | {variant} | {result.likeness:.3f} | {result.edge_likeness:.3f} "
                f"| {result.tone_likeness:.3f} | {cost['num_strokes']} "
                f"| {cost['pen_up_travel_mm']:.0f} | {cost['num_short_segments']} |"
            )
            preview_path = OUT_DIR / f"{name}_{variant}.png"
            preview(drawing, preview_path)
            tiles.append((variant, Image.open(preview_path)))
            sys.stderr.write(f"{name}/{variant}: convert {taken:.1f}s\n")
        if teed_time is not None:
            notes.append(f"TEED inference on {name}: {teed_time:.2f}s at {source.size}")
        _tile(tiles, OUT_DIR / f"{name}_sheet.png")

    try:
        learned_edge_response(Image.open(PHOTOS["santa"]), "dexined")
        notes.append("DexiNed ran unexpectedly on onnxruntime.")
    except ModelError as error:
        notes.append(f"DexiNed unavailable: {error}")
    except Exception as error:  # ruff: ignore[blind-except] - recorded in the report
        notes.append(f"DexiNed failed with {type(error).__name__}: {error}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report = "\n".join([*rows, "", *[f"- {note}" for note in notes], ""])
    (OUT_DIR / "results.md").write_text(report, encoding="utf-8")
    sys.stderr.write(report)


if __name__ == "__main__":
    main()
