"""Tests for the contour PFM (feature lines, shape outlines, silhouette)."""

from __future__ import annotations

import math
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw
from pydantic import ValidationError
from shapely import LineString

from penpath.core import ContourSettings, contour_strokes, load_image
from penpath.core.drawing import contour_strokes as drawing_contour_strokes
from penpath.core.drawing.pfm_contour import contour_strokes as module_contour_strokes
from penpath.core.image.resolution import apply_working_resolution, plan_working_resolution
from penpath.core.models import Paper
from penpath.presets.pfms import get_pfm_preset_settings

TEST_IMAGES = Path(__file__).resolve().parents[4] / "tests/fixtures/images"
REFERENCE_IMAGES = TEST_IMAGES / "reference"
COLOUR_IMAGES = TEST_IMAGES / "colour"
MAX_BORDER_RUN = 0.20
BORDER_TOLERANCE_PX = 1.5
A4 = Paper(name="a4", width_mm=210.0, height_mm=297.0)


def _image(gray: np.ndarray) -> Image.Image:
    """Build a fast greyscale PIL image from a uint8-compatible array."""
    return Image.fromarray(np.asarray(gray, dtype=np.uint8))


def _blank(value: int = 255) -> np.ndarray:
    return np.full((128, 128), value, dtype=np.uint8)


def _square() -> np.ndarray:
    image = Image.fromarray(_blank())
    ImageDraw.Draw(image).rectangle((20, 20, 100, 100), fill=0)
    return np.asarray(image)


def _disc() -> np.ndarray:
    image = Image.fromarray(_blank())
    ImageDraw.Draw(image).ellipse((20, 20, 100, 100), fill=0)
    return np.asarray(image)


def _grey_with_line() -> np.ndarray:
    """Mid-grey everywhere (no white paper), one thin dark diagonal line."""
    image = Image.fromarray(_blank(170))
    ImageDraw.Draw(image).line((20, 30, 108, 90), fill=20, width=2)
    return np.asarray(image)


def _grey_with_square() -> np.ndarray:
    """Mid-grey everywhere, a big dark square in the middle."""
    image = Image.fromarray(_blank(170))
    ImageDraw.Draw(image).rectangle((30, 30, 98, 98), fill=10)
    return np.asarray(image)


PX_PER_MM = 4.0
"""Working-image scale of the synthetic images: 128 px = 32 mm."""


def _draw(gray: np.ndarray | Image.Image, settings: ContourSettings | None = None) -> list:
    image = gray if isinstance(gray, Image.Image) else _image(gray)
    return contour_strokes(image, settings or ContourSettings(), PX_PER_MM, 0.3)


def _assert_clean(strokes: list[LineString], image: Image.Image) -> None:
    assert strokes
    width, height = image.size
    for stroke in strokes:
        assert isinstance(stroke, LineString)
        assert stroke.is_valid
        assert stroke.length > 0.0
        assert len(list(stroke.coords)) >= 2
        for x, y in stroke.coords:
            assert 0.0 <= x <= width - 1
            assert 0.0 <= y <= height - 1


def _border_run_fraction(stroke: LineString, width: float, height: float) -> dict[str, float]:
    """Share of each image edge followed by one stroke's segment lengths."""
    tolerance = BORDER_TOLERANCE_PX
    edges: dict[str, tuple[Callable[[float, float], bool], float]] = {
        "left": (lambda x, y: abs(x) <= tolerance, height - 1.0),
        "right": (lambda x, y: abs(x - width + 1.0) <= tolerance, height - 1.0),
        "top": (lambda x, y: abs(y) <= tolerance, width - 1.0),
        "bottom": (lambda x, y: abs(y - height + 1.0) <= tolerance, width - 1.0),
    }
    lengths = dict.fromkeys(edges, 0.0)
    for (x1, y1), (x2, y2) in pairwise(stroke.coords):
        for name, (near_edge, edge_length) in edges.items():
            if near_edge(x1, y1) and near_edge(x2, y2):
                lengths[name] += math.hypot(x2 - x1, y2 - y1) / edge_length
    return lengths


class TestContourSettings:
    def test_defaults(self) -> None:
        assert ContourSettings().model_dump() == {
            "lines": True,
            "line_scale": 0.3,
            "line_threshold": 0.005,
            "line_weak": 0.45,
            "line_join": 1.0,
            "line_min": 2.0,
            "busy": 0.0,
            "shape_levels": (0.55,),
            "shape_blur": 0.6,
            "shape_min": 25.0,
            "silhouette": True,
            "grid": 8.0,
            "seed": None,
        }

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("line_scale", 0.0),
            ("line_threshold", 0.0),
            ("line_weak", 1.0),
            ("line_join", -1.0),
            ("line_min", -1.0),
            ("busy", 1.1),
            ("shape_levels", (1.2,)),
            ("shape_levels", (0.0,)),
            ("shape_levels", tuple(0.1 * k for k in range(1, 10))),
            ("shape_blur", -0.1),
            ("shape_min", -1.0),
            ("grid", 1.0),
        ],
    )
    def test_out_of_range_values_are_rejected(self, field: str, value: object) -> None:
        with pytest.raises(ValidationError):
            ContourSettings(**{field: value})

    def test_shape_levels_are_sorted(self) -> None:
        assert ContourSettings(shape_levels=(0.7, 0.3)).shape_levels == (0.3, 0.7)


class TestContourStrokes:
    def test_public_exports_point_to_same_function(self) -> None:
        assert contour_strokes is drawing_contour_strokes is module_contour_strokes

    def test_blank_and_empty_images_return_no_strokes(self) -> None:
        assert _draw(_blank()) == []
        assert _draw(Image.new("L", (0, 0), 255)) == []

    def test_bad_scale_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="pixels_per_mm"):
            contour_strokes(_image(_square()), ContourSettings(), 0.0, 0.3)

    @pytest.mark.parametrize("shape", [_square, _disc])
    def test_a_dark_shape_on_paper_gets_its_silhouette(
        self, shape: Callable[[], np.ndarray]
    ) -> None:
        strokes = _draw(shape())
        _assert_clean(strokes, _image(shape()))
        longest = max(strokes, key=lambda line: line.length)
        assert longest.length == pytest.approx(math.pi * 80 if shape is _disc else 4 * 80, rel=0.1)
        assert _draw(shape(), ContourSettings(silhouette=False, shape_levels=())) == []

    def test_a_thin_dark_line_becomes_one_feature_line(self) -> None:
        strokes = _draw(_grey_with_line())
        _assert_clean(strokes, _image(_grey_with_line()))
        assert len(strokes) == 1
        assert strokes[0].length == pytest.approx(math.hypot(88, 60), rel=0.15)
        assert _draw(_grey_with_line(), ContourSettings(lines=False)) == []

    def test_line_min_drops_short_lines(self) -> None:
        assert _draw(_grey_with_line(), ContourSettings(line_min=40.0)) == []

    def test_a_dark_area_gets_its_shape_outline(self) -> None:
        settings = ContourSettings(lines=False)
        strokes = _draw(_grey_with_square(), settings)
        assert len(strokes) == 1
        assert strokes[0].length == pytest.approx(4 * 68, rel=0.15)
        assert _draw(_grey_with_square(), settings.model_copy(update={"shape_levels": ()})) == []
        big = settings.model_copy(update={"shape_min": 400.0})  # the square is 17 x 17 mm
        assert _draw(_grey_with_square(), big) == []

    def test_an_all_dark_image_draws_no_border_rectangle(self) -> None:
        assert _draw(_blank(0)) == []

    def test_output_is_deterministic_and_ignores_seed(self) -> None:
        first = _draw(_disc(), ContourSettings(seed=1))
        second = _draw(_disc(), ContourSettings(seed=7))
        assert [line.coords[:] for line in first] == [line.coords[:] for line in second]

    @pytest.mark.parametrize("name", ["face.jpg", "photo.jpg"])
    def test_reference_images_give_valid_in_bounds_strokes(self, name: str) -> None:
        image = load_image(REFERENCE_IMAGES / name)
        _assert_clean(contour_strokes(image, ContourSettings(), 2.0, 0.3), image)


@pytest.mark.parametrize(
    "path",
    [
        REFERENCE_IMAGES / "photo.jpg",
        REFERENCE_IMAGES / "face.jpg",
        COLOUR_IMAGES / "christmas_tree.jpg",
    ],
)
@pytest.mark.parametrize("preset", ["default", "contour_portrait", "contour_silhouette"])
def test_no_stroke_follows_the_image_border(path: Path, preset: str) -> None:
    """A contour preset never draws a rectangle along the image edge (LUC-170)."""
    if preset == "default":
        settings = ContourSettings()
    else:
        preset_settings = get_pfm_preset_settings(preset)
        assert isinstance(preset_settings, ContourSettings)
        settings = preset_settings

    source = load_image(path)
    resolution = plan_working_resolution(source.size, A4, pen_width_mm=0.3, max_longest_px=512)
    working = apply_working_resolution(source, resolution)
    width, height = working.size
    strokes = contour_strokes(working, settings, width / 190.0, 0.3)
    _assert_clean(strokes, working)

    failures: list[str] = []
    for number, stroke in enumerate(strokes):
        for edge, fraction in _border_run_fraction(stroke, width, height).items():
            if fraction > MAX_BORDER_RUN:
                failures.append(f"stroke {number} follows {edge} for {fraction:.0%}")
    assert not failures, f"{path.name}/{preset}: " + "; ".join(failures[:5])
