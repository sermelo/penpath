"""Experiment #247 follow-up: quantify XDoG face noise vs landmark contours.

Run by path, not through pytest — needs mediapipe next to penpath (see
``exp247_mediapipe_face.py``). It does not change the drawing; it quantifies
the issue's premise "feature lines guided by landmarks (eye and lip contours
kept whole, noise inside the face dropped)": the landmark eye/lip/brow
contours are 5 complete polylines, while the XDoG feature lines inside the
face oval are many short fragments. Wiring the landmark-guided replacement
into ``pen_and_ink`` is follow-up work; this measures whether the premise
holds. Results land in ``docs/images/exp247/``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage  # type: ignore[import-untyped]
from shapely import LineString
from skimage.draw import polygon as fill_polygon  # type: ignore[import-untyped]

from penpath.core.drawing.common import darkness_map
from penpath.core.drawing.feature_lines import path_length, skeleton_paths, xdog_mask
from penpath.core.image.mediapipe_face import face_landmarks, feature_contours
from penpath.core.image.smooth import guided_smooth

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "docs" / "images" / "exp247"
PHOTOS = {
    "santa": ROOT / "tests" / "fixtures" / "images" / "reference" / "santa.jpg",
    "face": ROOT / "tests" / "fixtures" / "images" / "reference" / "face.jpg",
}
_FACE_OVAL = [
    10,
    338,
    297,
    332,
    284,
    251,
    389,
    356,
    454,
    323,
    361,
    288,
    397,
    365,
    379,
    378,
    400,
    377,
    152,
    148,
    176,
    149,
    150,
    136,
    172,
    58,
    132,
    93,
    234,
    127,
    162,
    21,
    54,
    103,
    67,
    109,
]
_GRID = 8  # pixels per mm, matching pen_and_ink's default


def _face_mask(landmarks: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Boolean mask of the face oval (filled polygon, dilated a little)."""
    oval = landmarks[_FACE_OVAL, :2]
    rows, cols = fill_polygon(oval[:, 1], oval[:, 0], shape=(size[1], size[0]))
    mask = np.zeros((size[1], size[0]), dtype=bool)
    mask[rows, cols] = True
    return ndimage.binary_dilation(mask, iterations=max(1, _GRID))  # type: ignore[no-untyped-call]


def main() -> None:
    """Measure XDoG face fragmentation and write a results table."""
    header = (
        "| photo | inside-face XDoG fragments | landmark contours | XDoG length | contour length |"
    )
    rows = [header, "|---|---:|---:|---:|---:|"]
    for name, photo in PHOTOS.items():
        source = Image.open(photo).convert("RGB")
        faces = face_landmarks(source)
        if not faces:
            sys.stderr.write(f"{name}: no face\n")
            continue
        landmarks = faces[0]
        contours = feature_contours(landmarks)
        face = _face_mask(landmarks, source.size)

        grid_scale = 0.5
        width, height = (round(source.size[0] * grid_scale), round(source.size[1] * grid_scale))
        gray = source.convert("L").resize((width, height), Image.Resampling.BICUBIC)
        darkness = darkness_map(gray)
        guided = guided_smooth(darkness, radius=max(1, round(0.6 * _GRID)), eps=0.004)
        sigma = 0.22 * _GRID
        ink = xdog_mask(1.0 - guided, sigma, 0.006, 0.45)
        paths = skeleton_paths(ink)
        small_face = Image.fromarray((face * 255).astype(np.uint8)).resize(
            (width, height), Image.Resampling.NEAREST
        )
        face_small = np.asarray(small_face) > 127

        inside = []
        for path in paths:
            indices = tuple(np.clip(path.T.round().astype(int), 0, None))
            if float(face_small[indices].mean()) > 0.5:
                inside.append(path)
        inside_length = sum(path_length(p) for p in inside)
        contour_length = sum(float(LineString(c[:, ::-1]).length) for c in contours)
        rows.append(
            f"| {name} | {len(inside)} | {len(contours)} "
            f"| {inside_length:.0f} | {contour_length:.0f} |"
        )
        sys.stderr.write(
            f"{name}: {len(inside)} inside-face XDoG fragments, {len(contours)} contours\n"
        )

        xdog_img = np.zeros((height, width), dtype=np.uint8)
        for path in inside:
            indices = tuple(np.clip(path.T.round().astype(int), 0, None))
            xdog_img[indices] = 255
        contour_img = np.zeros((height, width), dtype=np.uint8)
        for contour in contours:
            canvas = Image.new("L", (width, height), 0)
            points = (contour[:, ::-1] * grid_scale).astype(int)
            ImageDraw.Draw(canvas).line([tuple(q) for q in points], fill=255, width=2)
            contour_img |= np.asarray(canvas) > 0
        sheet = Image.new("RGB", (2 * width, height), (255, 255, 255))
        sheet.paste(Image.fromarray(xdog_img, "L").convert("RGB"), (0, 0))
        contour_rgb = Image.fromarray((contour_img * 255).astype(np.uint8), "L").convert("RGB")
        sheet.paste(contour_rgb, (width, 0))
        sheet.save(OUT_DIR / f"{name}_face_lines.png")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report = "\n".join([*rows, ""])
    (OUT_DIR / "face_lines_results.md").write_text(report, encoding="utf-8")
    sys.stderr.write(report)


if __name__ == "__main__":
    main()
