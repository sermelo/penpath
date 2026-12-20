"""Property-based tests: every style copes with any picture and page (#397).

Hypothesis makes small pictures (4 to 96 pixels a side; grey, colour or with
transparency; flat, noise, gradient, checker, all white, all black) and pages
(20 to 150 mm, margins up to a quarter of the page), and runs every PFM on
them. For each run:

- it finishes without an error;
- every stroke lies inside the page's margins;
- the same seed gives the same SVG, byte for byte;
- the G-code for the Aquila (fitted as ``penpath gcode`` fits it) passes the
  safety checks of :mod:`gcode_safety` and draws exactly the SVG's strokes.

PR CI runs a fixed set of examples (the ``ci`` profile in ``tests/conftest.py``);
the nightly workflow runs many random ones (``HYPOTHESIS_PROFILE=nightly``).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

hypothesis = pytest.importorskip("hypothesis")

from hypothesis import given  # ruff: ignore[module-import-not-at-top-of-file]
from hypothesis import strategies as st  # ruff: ignore[module-import-not-at-top-of-file]
from PIL import Image  # ruff: ignore[module-import-not-at-top-of-file]

from gcode_safety import check_plot  # ruff: ignore[module-import-not-at-top-of-file]
from penpath import api  # ruff: ignore[module-import-not-at-top-of-file]
from penpath.core import build_gcode, load_profile, parse_svg_layers  # ruff: ignore[module-import-not-at-top-of-file]
from penpath.core.drawing.registry import list_pfms  # ruff: ignore[module-import-not-at-top-of-file]
from penpath.core.output.gcode import fit_layers_to_drawable, place_page  # ruff: ignore[module-import-not-at-top-of-file]

EDGE_TOLERANCE_MM = 0.05
PATTERNS = ("flat", "noise", "gradient", "checker", "white", "black")


@st.composite
def pictures(draw: st.DrawFn) -> Image.Image:
    """A small picture in L, RGB or RGBA with one of :data:`PATTERNS`."""
    # From 4 px: one-pixel-wide pictures have their own test below, and tiny ones
    # make the coverage calibration very slow (#401).
    width = draw(st.integers(4, 96))
    height = draw(st.integers(4, 96))
    mode = draw(st.sampled_from(["L", "RGB", "RGBA"]))
    pattern = draw(st.sampled_from(PATTERNS))
    seed = draw(st.integers(0, 2**16))
    rng = np.random.default_rng(seed)
    channels = {"L": 1, "RGB": 3, "RGBA": 4}[mode]
    shape = (height, width, channels)
    if pattern == "flat":
        pixels = np.broadcast_to(rng.integers(0, 256, channels, dtype=np.uint8), shape).copy()
    elif pattern == "noise":
        pixels = rng.integers(0, 256, shape, dtype=np.uint8)
    elif pattern == "gradient":
        ramp = np.linspace(0, 255, width, dtype=np.float64)[None, :, None]
        pixels = np.broadcast_to(ramp, shape).astype(np.uint8).copy()
    elif pattern == "checker":
        cell = max(1, min(width, height) // 4)
        yy, xx = np.indices((height, width))
        board = (((yy // cell) + (xx // cell)) % 2 * 255).astype(np.uint8)
        pixels = np.repeat(board[:, :, None], channels, axis=2)
    else:
        pixels = np.full(shape, 255 if pattern == "white" else 0, dtype=np.uint8)
    if mode == "RGBA":
        pixels[:, :, 3] = rng.choice(np.array([0, 128, 255], dtype=np.uint8), (height, width))
    return Image.fromarray(pixels[:, :, 0] if mode == "L" else pixels)


@st.composite
def pages(draw: st.DrawFn) -> tuple[float, float, float]:
    width = draw(st.integers(20, 150))
    height = draw(st.integers(20, 150))
    margin = draw(st.integers(0, min(width, height) // 4))
    return float(width), float(height), float(margin)


def _strokes_outside(svg: Path, width: float, height: float, margin: float) -> list[str]:
    low_x, low_y = margin - EDGE_TOLERANCE_MM, margin - EDGE_TOLERANCE_MM
    high_x, high_y = width - margin + EDGE_TOLERANCE_MM, height - margin + EDGE_TOLERANCE_MM
    outside = []
    for layer in parse_svg_layers(svg):
        for line in layer.polylines:
            for x, y in line:
                if not (low_x <= x <= high_x and low_y <= y <= high_y):
                    outside.append(f"{layer.pen}: ({x:.3f}, {y:.3f})")
                    break
    return outside


@pytest.mark.parametrize("pfm", list_pfms())
@given(picture=pictures(), page=pages(), seed=st.integers(0, 1000))
def test_every_style_draws_any_picture_inside_the_page_reproducibly_and_safely(
    pfm: str,
    picture: Image.Image,
    page: tuple[float, float, float],
    seed: int,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    folder = tmp_path_factory.mktemp(pfm)
    photo = folder / "picture.png"
    picture.save(photo)
    width, height, margin = page
    paper = f"{width:g}x{height:g},{margin:g}"
    svgs = []
    for run in ("a", "b"):
        svg = folder / f"{run}.svg"
        api.convert(
            photo, pfm=pfm, paper=paper, settings={"seed": seed}, output=svg, use_vpype=False
        )
        svgs.append(svg)
    assert svgs[0].read_bytes() == svgs[1].read_bytes(), "the same seed gave another drawing"

    outside = _strokes_outside(svgs[0], width, height, margin)
    assert outside == [], f"strokes outside the margins: {outside[:5]}"

    layers = [layer for layer in parse_svg_layers(svgs[0]) if layer.polylines]
    if not layers:
        return
    profile = load_profile("aquila")
    placement = place_page(profile, (width, height))
    fitted = fit_layers_to_drawable(layers, profile, (width, height), placement=placement)
    text = build_gcode(fitted.layers, profile, (width, height), placement)
    (folder / "a.gcode").write_text(text, encoding="utf-8")
    problems = check_plot(
        text, profile, fitted.layers, (width, height), inside_page=not fitted.changed
    )
    assert problems == [], f"files in {folder}\n" + "\n".join(problems[:10])


# patch_hatch takes about a minute on 1 x 1 px (#401): nightly only.
_TINY_PFMS = [
    pytest.param(pfm, marks=pytest.mark.slow) if pfm == "patch_hatch" else pfm
    for pfm in list_pfms()
]


@pytest.mark.parametrize("pfm", _TINY_PFMS)
@pytest.mark.parametrize("size", [(1, 1), (1, 40), (40, 1)])
def test_every_style_copes_with_a_one_pixel_wide_picture(
    pfm: str, size: tuple[int, int], tmp_path: Path
) -> None:
    """Found by the property test above: relief and triangles raised (#397)."""
    photo = tmp_path / "line.png"
    Image.new("L", size, 0).save(photo)
    api.convert(photo, pfm=pfm, paper="20x20,0", output=tmp_path / "out.svg", use_vpype=False)
    assert (tmp_path / "out.svg").is_file()
