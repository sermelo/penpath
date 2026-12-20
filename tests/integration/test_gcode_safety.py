"""Real drawings through ``penpath gcode`` are safe on every built-in machine (#397).

Each drawing (stipple dots, hatch, flow lines, one long TSP line, a palette
with several pens) is converted with vpype, as a user would, then turned into
G-code for every built-in profile with the public API, with and without a
frame. :mod:`gcode_safety` replays the G-code and checks machine travel, pen
height, a pause per pen, the pen up at the end, ink inside the page and ink
that is exactly the SVG's strokes. The checked-in golden G-code is checked too.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from gcode_safety import check_plot
from penpath import api
from penpath.core import get_svg_paper_size, load_profile, parse_svg_layers
from penpath.core.output.gcode import FrameSpec, fit_layers_to_drawable
from penpath.core.profiles import list_profiles

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
REFERENCE = FIXTURES / "images" / "reference"
PROFILES = sorted(list_profiles())
FRAME_MARGIN_MM = 4.0

DRAWINGS = {
    "stipple": ("santa.jpg", {"pfm": "stipple", "settings": {"seed": 1}}),
    "hatch": ("face.jpg", {"pfm": "hatch"}),
    "flow_hatch": ("photo.jpg", {"pfm": "flow_hatch", "settings": {"seed": 1}}),
    "tsp": ("santa.jpg", {"pfm": "tsp", "settings": {"seed": 1}}),
    "palette": ("santa.jpg", {"pfm": "hatch", "palette": "stabilo_88"}),
}


@pytest.fixture(scope="module", params=sorted(DRAWINGS))
def drawing(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One SVG per drawing, made once for all profiles."""
    name = request.param
    photo, options = DRAWINGS[name]
    svg = tmp_path_factory.mktemp(name) / f"{name}.svg"
    api.convert(
        REFERENCE / photo,
        paper="100x100,5",
        output=svg,
        use_vpype=shutil.which("vpype") is not None,
        **options,  # type: ignore[arg-type]
    )
    return svg


@pytest.mark.parametrize("framed", [False, True], ids=["no_frame", "frame"])
@pytest.mark.parametrize("profile_name", PROFILES)
def test_real_drawings_plot_safely_and_exactly(
    drawing: Path, profile_name: str, framed: bool
) -> None:
    profile = load_profile(profile_name)
    page = get_svg_paper_size(drawing)
    assert page is not None
    result = api.gcode(drawing, profile=profile_name, frame=framed, frame_margin_mm=FRAME_MARGIN_MM)
    layers = [layer for layer in parse_svg_layers(drawing) if layer.polylines]
    frame = FrameSpec(margin_mm=FRAME_MARGIN_MM) if framed else None
    fitted = fit_layers_to_drawable(layers, profile, page, placement=result.placement, frame=frame)
    problems = check_plot(
        result.text,
        profile,
        fitted.layers,
        page,
        inside_page=not fitted.changed,
        frame=fitted.frame.points(page) if fitted.frame is not None else None,
    )
    assert problems == [], "\n".join(problems[:10])


@pytest.mark.parametrize("golden", sorted((FIXTURES / "golden" / "gcode").glob("*.gcode")))
def test_golden_gcode_is_safe(golden: Path) -> None:
    text = golden.read_text(encoding="utf-8")
    header = text.splitlines()[0]
    # The Aquila reference script's output has no penpath header.
    name = header.split("profile=", 1)[1].split()[0] if "profile=" in header else "aquila"
    profiles = FIXTURES / "profiles" / f"{name}.yaml"
    profile = load_profile(name, profiles_path=profiles if profiles.is_file() else None)
    assert check_plot(text, profile) == []
