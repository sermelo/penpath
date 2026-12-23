"""Property-based tests: any drawing that fits gives G-code that is safe and draws it (#397).

Hypothesis makes drawings (one to three pen layers of random polylines, with
dots, repeated points, straight runs and very short strokes) on random pages
that fit each built-in profile, and :mod:`gcode_safety` replays the G-code:
machine travel, pen height, ink exactly where the drawing is, a pause per pen,
pen up at the end. Pages are placed at random named spots and fitted as
``penpath gcode`` fits them.
"""

from __future__ import annotations

import pytest

hypothesis = pytest.importorskip("hypothesis")

from hypothesis import given, settings  # ruff: ignore[module-import-not-at-top-of-file]
from hypothesis import strategies as st  # ruff: ignore[module-import-not-at-top-of-file]

from gcode_safety import check_plot  # ruff: ignore[module-import-not-at-top-of-file]
from penpath.core import build_gcode, load_profile  # ruff: ignore[module-import-not-at-top-of-file]
from penpath.core.output.gcode import (  # ruff: ignore[module-import-not-at-top-of-file]
    GcodeLayer,
    fit_layers_to_drawable,
    lead_in_mm,
    place_page,
    usable_area,
)

PROFILES = ("generic", "aquila", "marlin_pen", "servo", "laser_grbl", "vplotter")
PENS = ("black", "red", "blue")
PLACES = ("center", "front-right", "front-left", "back-right", "back-left")


def _usable_size(name: str) -> tuple[float, float]:
    (xmin, ymin), (xmax, ymax) = usable_area(load_profile(name))
    return (xmax - xmin, ymax - ymin)


@st.composite
def drawings(draw: st.DrawFn, profile: str) -> tuple[tuple[float, float], list[GcodeLayer]]:
    """A page that fits ``profile`` and one to three layers of strokes on it."""
    max_w, max_h = _usable_size(profile)
    lead = lead_in_mm(load_profile(profile)) or 0.0
    # Room for a ramp's lead-in and lead-out on both sides: such a page never scales.
    width = draw(st.floats(10.0, min(max_w - 2 * lead - 0.01, 300.0)))
    height = draw(st.floats(10.0, min(max_h - 2 * lead - 0.01, 300.0)))
    coord_x = st.floats(0.0, width, allow_nan=False)
    coord_y = st.floats(0.0, height, allow_nan=False)
    point = st.tuples(coord_x, coord_y).map(lambda p: (round(p[0], 3), round(p[1], 3)))

    @st.composite
    def polyline(draw_line: st.DrawFn) -> list[tuple[float, float]]:
        kind = draw_line(st.sampled_from(["random", "dot", "short", "repeat", "straight"]))
        start = draw_line(point)
        if kind == "dot":
            return [start]
        if kind == "short":  # shorter than the landing ramp
            dx = draw_line(st.floats(-0.8, 0.8))
            end = (min(max(start[0] + dx, 0.0), width), start[1])
            return [start, (round(end[0], 3), end[1])]
        if kind == "repeat":
            other = draw_line(point)
            return [start, start, other, other]
        if kind == "straight":
            end = draw_line(point)
            middle = (round((start[0] + end[0]) / 2, 3), round((start[1] + end[1]) / 2, 3))
            return [start, middle, end]
        return [start, *draw_line(st.lists(point, min_size=1, max_size=6))]

    layer_count = draw(st.integers(1, 3))
    layers = [
        GcodeLayer(PENS[i], draw(st.lists(polyline(), min_size=1, max_size=8)))
        for i in range(layer_count)
    ]
    return (width, height), layers


@pytest.mark.parametrize("profile_name", PROFILES)
@settings(max_examples=max(60, settings().max_examples))  # cheap: no drawing to make
@given(data=st.data())
def test_any_fitting_drawing_plots_safely_and_exactly(
    profile_name: str, data: st.DataObject
) -> None:
    page, layers = data.draw(drawings(profile_name))
    place = data.draw(st.sampled_from(PLACES))
    profile = load_profile(profile_name)
    placement = place_page(profile, page, place=place)
    # As `penpath gcode` does by default: a stroke on the page's edge, with the
    # page at the edge of the usable area, has its ramp lead-in outside it, so
    # the drawing is shifted (never scaled: the page fits).
    fitted = fit_layers_to_drawable(layers, profile, page, placement=placement)
    assert fitted.scale == 1.0
    text = build_gcode(fitted.layers, profile, page, placement)
    problems = check_plot(text, profile, fitted.layers, page, inside_page=not fitted.changed)
    assert problems == [], "\n".join(problems[:10])
