r"""Experiment #247: MediaPipe skin/landmarks vs penpath's colour heuristics.

Run by path, not through pytest — needs mediapipe next to penpath:

    uv venv .venv-mp --python 3.14
    VIRTUAL_ENV=.venv-mp uv pip install --python .venv-mp/bin/python \\
        -e ".[ml]" mediapipe
    .venv-mp/bin/python tests/benchmarks/exp247_mediapipe_face.py

Per portrait: skin-mask agreement (colour ``skin=auto`` vs selfie
multiclass skin), then ``pen_and_ink`` drawings with skin=auto, with
the MediaPipe skin mask, and with landmark eye/lip/brow contours
added on top of the baseline. Sheets and the table land in
``docs/images/exp247/``.
"""

from __future__ import annotations

import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from shapely import LineString

from penpath.api import convert, evaluate, preview
from penpath.core.geometry.pipeline import optimize
from penpath.core.image.mediapipe_face import (
    face_landmarks,
    feature_contours,
    selfie_labels,
    skin_from_selfie,
)
from penpath.core.image.skin import skin_mask

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "docs" / "images" / "exp247"
PHOTOS = {
    "santa": (
        ROOT / "tests" / "fixtures" / "images" / "reference" / "santa.jpg",
        (0.28, 0.10, 0.72, 0.42),
    ),
    "face": (
        ROOT / "tests" / "fixtures" / "images" / "reference" / "face.jpg",
        (0.30, 0.16, 0.62, 0.45),
    ),
}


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


def _overlay(image: Image.Image, keep: np.ndarray) -> Image.Image:
    array = np.asarray(image.convert("RGB")).astype(float)
    array[~keep] = array[~keep] * 0.25 + 191.0
    return Image.fromarray(array.astype("uint8"))


def _crop(image: Image.Image, frac: tuple[float, float, float, float]) -> Image.Image:
    width, height = image.size
    box = (int(frac[0] * width), int(frac[1] * height), int(frac[2] * width), int(frac[3] * height))
    return image.crop(box)


def _row(photo: str, variant: str, result: object, taken: float) -> str:
    cost = result.machine_cost["total"]  # type: ignore[attr-defined]
    return (
        f"| {photo} | {variant} | {result.likeness:.3f} | {result.edge_likeness:.3f} "  # type: ignore[attr-defined]
        f"| {result.tone_likeness:.3f} | {cost['num_strokes']} "
        f"| {cost['pen_up_travel_mm']:.0f} | {cost['num_short_segments']} | {taken:.1f}s |"
    )


def main() -> None:
    """Run skin/landmark comparisons and write sheets plus the table."""
    rows = [
        "| photo | variant | likeness | edge | tone | strokes | travel mm | short segs | time |"
    ]
    rows.append("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    notes: list[str] = []
    with tempfile.TemporaryDirectory(prefix="penpath-exp247-") as tmp:
        for name, (photo, crop_frac) in PHOTOS.items():
            source = Image.open(photo).convert("RGB")
            width, height = source.size
            start = time.perf_counter()
            labels = selfie_labels(source)
            seg_time = time.perf_counter() - start
            start = time.perf_counter()
            faces = face_landmarks(source)
            face_time = time.perf_counter() - start
            notes.append(
                f"{name}: selfie {seg_time:.2f}s, landmarks {face_time:.2f}s, faces={len(faces)}"
            )

            auto_skin = skin_mask(source)
            mp_skin = skin_from_selfie(labels)
            union = int((auto_skin | mp_skin).sum())
            iou = float((auto_skin & mp_skin).sum() / union) if union else 1.0
            notes.append(
                f"{name}: skin agreement IoU {iou:.3f} "
                f"(auto {100 * float(auto_skin.mean()):.1f}%, "
                f"mediapipe {100 * float(mp_skin.mean()):.1f}%)"
            )
            tiles: list[tuple[str, Image.Image]] = [
                (f"original {name}", source),
                ("skin=auto", _overlay(source, auto_skin)),
                ("skin mediapipe", _overlay(source, mp_skin)),
            ]
            mp_mask_path = Path(tmp) / f"{name}_mp_skin.png"
            Image.fromarray((mp_skin * 255).astype(np.uint8)).save(mp_mask_path)

            drawings: dict[str, object] = {}
            for variant, settings in (
                ("skin=auto", {"seed": 42, "skin": "auto"}),
                ("skin=mediapipe", {"seed": 42, "skin": str(mp_mask_path)}),
            ):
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
                rows.append(_row(name, variant, result, taken))
                drawings[variant] = drawing
                preview_path = OUT_DIR / f"{name}_{variant.replace('=', '')}.png"
                preview(drawing, preview_path)
                tiles.append((variant, Image.open(preview_path)))

            if faces:
                baseline = drawings["skin=auto"]
                scale_x = baseline.working_size_px[0] / width  # type: ignore[attr-defined]
                scale_y = baseline.working_size_px[1] / height  # type: ignore[attr-defined]
                contour_strokes = []
                for loop in feature_contours(faces[0]):
                    scaled = [(x * scale_x, y * scale_y) for x, y in loop]
                    contour_strokes.append(LineString(scaled))
                merged = optimize([*baseline.strokes_by_pen[0], *contour_strokes], baseline.paper)  # type: ignore[attr-defined]
                with_contours = replace(baseline, strokes_by_pen=[merged])
                start = time.perf_counter()
                result = evaluate(photo, with_contours, coverage_warn_pct=0)
                rows.append(_row(name, "skin=auto + contours", result, time.perf_counter() - start))
                preview_path = OUT_DIR / f"{name}_contours.png"
                preview(with_contours, preview_path)
                tiles.extend(
                    (
                        ("skin=auto + contours", Image.open(preview_path)),
                        (
                            "crop base",
                            _crop(Image.open(OUT_DIR / f"{name}_skinauto.png"), crop_frac),
                        ),
                        ("crop +contours", _crop(Image.open(preview_path), crop_frac)),
                    )
                )
            _tile(tiles, OUT_DIR / f"{name}_sheet.png")
            sys.stderr.write(f"{name}: done\n")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report = "\n".join([*rows, "", *[f"- {note}" for note in notes], ""])
    (OUT_DIR / "results.md").write_text(report, encoding="utf-8")
    sys.stderr.write(report)


if __name__ == "__main__":
    main()
