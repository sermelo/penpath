"""Draw the before/after pictures of the GUI's settings help (#433).

Each picture in ``src/penpath/gui/assets/help`` shows one part of a free-licence
photo (docs/images/sources) drawn twice, with the two values that the setting's
``compare`` entry gives in ``help_text.yaml``. Run from the repository root (about
half a minute)::

    python scripts/help_pictures.py [GROUP.SETTING ...]
"""

from __future__ import annotations

import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import penpath  # ruff: ignore[module-import-not-at-top-of-file]
from penpath.core.preview import preview  # ruff: ignore[module-import-not-at-top-of-file]
from penpath.gui.help_text import all_help, picture_file  # ruff: ignore[module-import-not-at-top-of-file]

PHOTOS = ROOT / "docs" / "images" / "sources"
OWL = ("owl.jpg", (150, 20, 430, 300))
CAT = ("cat.jpg", (150, 150, 650, 650))
GIRL = ("girl_with_a_pearl_earring.jpg", (250, 220, 710, 680))
SIDE_MM, HALF_PX, GAP_PX = 50, 350, 20

# The part of a photo that shows the setting best, and settings the two drawings share.
SCENES: dict[str, tuple[tuple[str, tuple[int, int, int, int]], dict[str, Any]]] = {
    "contour.line_threshold": (CAT, {}),
    "edge_sketch.busy": (OWL, {}),
    "flow_hatch.direction_blur": (OWL, {}),
    "flow_hatch.tone_gamma": (OWL, {}),
    "hatch.join_runs": (OWL, {"spacing": 1.2}),
    "hatch.spacing": (OWL, {}),
    "pen_and_ink.skin_share": (GIRL, {"skin": "auto"}),
    "stipple.dot_density": (OWL, {}),
    "stipple.jitter": (OWL, {}),
    "triangles.relax_iterations": (CAT, {}),
    "tsp.point_spacing": (CAT, {}),
}


def draw(name: str) -> str:
    """Draw one picture and return its name and size."""
    group, setting = name.split(".")
    (photo, box), shared = SCENES[name]
    halves = []
    with tempfile.TemporaryDirectory() as folder:
        part = Path(folder) / "part.png"
        with Image.open(PHOTOS / photo) as image:
            image.convert("RGB").crop(box).resize((500, 500)).save(part)
        for number, value in enumerate(all_help()[group][setting].compare):
            svg = Path(folder) / f"{number}.svg"
            settings = {"seed": 1, **shared, setting: value}
            paper = f"{SIDE_MM}x{SIDE_MM},0"
            penpath.convert(
                part, pfm=group, paper=paper, settings=settings, output=svg, use_vpype=False
            )
            png = preview(svg, svg.with_suffix(".png"), px_per_mm=28)
            with Image.open(png) as big:
                size = (HALF_PX, HALF_PX)
                halves.append(big.convert("L").resize(size, Image.Resampling.LANCZOS))
    pair = Image.new("L", (2 * HALF_PX + GAP_PX, HALF_PX), 255)
    pair.paste(halves[0], (0, 0))
    pair.paste(halves[1], (HALF_PX + GAP_PX, 0))
    out = picture_file(name)
    out.parent.mkdir(parents=True, exist_ok=True)
    pair.quantize(8, dither=Image.Dither.NONE).save(out, optimize=True)
    return f"{name}  {out.stat().st_size // 1024} KB"


def main() -> int:
    """Draw the pictures named on the command line, or all of them."""
    names = sys.argv[1:] or list(SCENES)
    with ProcessPoolExecutor(3) as pool:
        for line in pool.map(draw, names):
            print(line, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
