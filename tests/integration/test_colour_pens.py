"""``--colour-pen``: a pen for the part of the photo near its colour."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from click.testing import CliRunner
from PIL import Image
from shapely.geometry import LineString, box

from penpath.cli.main import main
from penpath.core.drawing.pfm_hatch import HatchSettings
from penpath.core.image.pipeline import FilterPipeline
from penpath.core.models import ColourPen, ImageRef, Paper, Pen, Project, make_pfm_settings
from penpath.core.project import load_yaml, save_yaml
from penpath.core.svg_parse import parse_svg_strokes

_INK = "{http://www.inkscape.org/namespaces/inkscape}"


def _photo(tmp_path: Path) -> Path:
    """Dark blue page with a red square in the left half (x 20-60 mm, y 30-90 mm)."""
    pixels = np.zeros((120, 160, 3), dtype=np.uint8)
    pixels[:] = (40, 60, 120)
    pixels[30:90, 20:60] = (210, 20, 40)
    path = tmp_path / "photo.png"
    Image.fromarray(pixels).save(path)
    return path


def _two_colour_photo(tmp_path: Path) -> Path:
    """Dark blue page with a red square left (x 20-60) and a green one right (x 100-140)."""
    pixels = np.zeros((120, 160, 3), dtype=np.uint8)
    pixels[:] = (40, 60, 120)
    pixels[30:90, 20:60] = (210, 20, 40)
    pixels[30:90, 100:140] = (20, 150, 40)
    path = tmp_path / "two_colours.png"
    Image.fromarray(pixels).save(path)
    return path


def _rect_mask(tmp_path: Path, name: str, x0: int, y0: int, x1: int, y1: int) -> Path:
    mask = np.zeros((120, 160), dtype=np.uint8)
    mask[y0:y1, x0:x1] = 255
    path = tmp_path / name
    Image.fromarray(mask).save(path)
    return path


def _convert(tmp_path: Path, *extra: str, photo: Path | None = None) -> tuple[Path, str]:
    output = tmp_path / "out.svg"
    source = _photo(tmp_path) if photo is None else photo
    result = CliRunner().invoke(
        main,
        [
            "convert", str(source), "-o", str(output), "--no-vpype",
            "--no-auto-equalize", "--paper", "160x120", "--margin", "0",
            "--pfm", "hatch", "-s", "seed=1", *extra,
        ],
        env={"XDG_CONFIG_HOME": str(tmp_path / "config")},
    )  # fmt: skip
    return output, result.output if result.exit_code == 0 else f"FAILED {result.output}"


def _stroke_lengths(
    svg: Path, layer: str, bounds: tuple[float, float, float, float]
) -> tuple[float, float]:
    region = box(*bounds).buffer(2.0)
    inside = outside = 0.0
    for stroke in parse_svg_strokes(svg, layer=layer):
        if stroke.pen_up or len(stroke.polyline) < 2:
            continue
        line = LineString(stroke.polyline)
        part = line.intersection(region).length
        inside += part
        outside += line.length - part
    return inside, outside


def _inside_outside(svg: Path, layer: str) -> tuple[float, float]:
    return _stroke_lengths(svg, layer, (20.0, 30.0, 60.0, 90.0))


def _labels(svg: Path) -> list[str]:
    return [
        str(g.get(f"{_INK}label"))
        for g in ET.parse(svg).getroot().iter("{http://www.w3.org/2000/svg}g")
        if g.get(f"{_INK}groupmode") == "layer"
    ]


def test_colour_pen_draws_the_red_square_as_its_own_layer(tmp_path: Path) -> None:
    svg, output = _convert(tmp_path, "--colour-pen", "0.4,#E4002B@protect=none")
    assert not output.startswith("FAILED"), output
    assert "Colour region '0.4-#E4002B'" in output
    assert set(_labels(svg)) == {"fine", "0.4-#E4002B"}
    red_in, red_out = _inside_outside(svg, "0.4-#E4002B")
    main_in, main_out = _inside_outside(svg, "fine")
    assert red_in > 0.0
    assert red_out < 0.02 * red_in  # the red pen stays on the square
    assert main_out > 0.0
    assert main_in < 0.1 * main_out  # the main pen leaves the square to the red pen


def test_colour_pen_without_a_match_leaves_an_empty_layer(tmp_path: Path) -> None:
    svg, output = _convert(tmp_path, "--colour-pen", "0.4,#00963E@protect=none")
    assert not output.startswith("FAILED"), output
    assert "0.0 % of the picture" in output
    assert _inside_outside(svg, "fine")[0] > 0.0


def test_colour_pen_mask_moves_strokes_from_the_mask_not_the_colour(tmp_path: Path) -> None:
    mask = _rect_mask(tmp_path, "region.png", 100, 30, 140, 90)
    svg, output = _convert(tmp_path, "--colour-pen", f"0.4,#00963E@mask={mask}")
    assert not output.startswith("FAILED"), output
    assert "Colour region '0.4-#00963E'" in output
    assert set(_labels(svg)) == {"fine", "0.4-#00963E"}
    bounds = (100.0, 30.0, 140.0, 90.0)
    green_in, green_out = _stroke_lengths(svg, "0.4-#00963E", bounds)
    main_in, main_out = _stroke_lengths(svg, "fine", bounds)
    assert green_in > 0.0  # the photo has no green: only the mask brings strokes here
    assert green_out < 0.02 * green_in
    assert main_out > 0.0
    assert main_in < 0.1 * main_out


def test_two_colour_pens_with_a_background_pen_take_from_every_layer(tmp_path: Path) -> None:
    subject = _rect_mask(tmp_path, "subject.png", 0, 0, 80, 120)
    svg, output = _convert(
        tmp_path,
        "--background-pen",
        "0.4,#8a8a8a",
        "--background-subject",
        str(subject),
        "--colour-pen",
        "0.4,#E4002B@protect=none",
        "--colour-pen",
        "0.4,#00963E@protect=none",
        photo=_two_colour_photo(tmp_path),
    )
    assert not output.startswith("FAILED"), output
    red_message = "Colour region '0.4-#E4002B'"
    green_message = "Colour region '0.4-#00963E'"
    assert red_message in output and green_message in output
    assert output.index(red_message) < output.index(green_message)  # input order
    assert _labels(svg) == ["0.4-#8a8a8a", "0.4-#00963E", "0.4-#E4002B", "fine"]
    red = (20.0, 30.0, 60.0, 90.0)
    green = (100.0, 30.0, 140.0, 90.0)
    red_in, red_out = _stroke_lengths(svg, "0.4-#E4002B", red)
    green_in, green_out = _stroke_lengths(svg, "0.4-#00963E", green)
    assert red_in > 0.0 and red_out < 0.02 * red_in
    assert green_in > 0.0 and green_out < 0.02 * green_in
    assert _stroke_lengths(svg, "0.4-#E4002B", green)[0] == 0.0
    assert _stroke_lengths(svg, "0.4-#00963E", red)[0] == 0.0
    back_green_in, back_green_out = _stroke_lengths(svg, "0.4-#8a8a8a", green)
    assert back_green_out > 0.0
    assert back_green_in < 0.1 * back_green_out  # the green square left the background pen
    main_red_in, main_red_out = _stroke_lengths(svg, "fine", red)
    assert main_red_in < 0.1 * main_red_out  # the red square left the main pen


def test_colour_pens_first_match_wins_and_duplicate_layers_get_names(tmp_path: Path) -> None:
    svg, output = _convert(
        tmp_path,
        "--colour-pen",
        "0.4,#E4002B@protect=none",
        "--colour-pen",
        "0.4,#E4002B@protect=none",
    )
    assert not output.startswith("FAILED"), output
    assert "Colour region '0.4-#E4002B':" in output
    assert "Colour region '0.4-#E4002B_colour': 0.0 % of the picture" in output
    assert "Layer '0.4-#E4002B_colour': 0 strokes" in output
    assert set(_labels(svg)) == {"fine", "0.4-#E4002B"}
    red_in, red_out = _inside_outside(svg, "0.4-#E4002B")
    assert red_in > 0.0 and red_out < 0.02 * red_in
    assert _inside_outside(svg, "fine")[1] > 0.0


def test_colour_pen_with_a_grey_pen_needs_a_hue(tmp_path: Path) -> None:
    _, output = _convert(tmp_path, "--colour-pen", "0.4,#000000")
    assert output.startswith("FAILED")
    assert "hue=DEGREES" in output


def test_colour_pen_bad_option_is_a_usage_error(tmp_path: Path) -> None:
    _, output = _convert(tmp_path, "--colour-pen", "0.4,#E4002B@shade=3")
    assert output.startswith("FAILED")
    assert "--colour-pen" in output
    assert "unknown colour pen option" in output


def test_colour_pen_is_refused_with_a_palette(tmp_path: Path) -> None:
    _, output = _convert(tmp_path, "--palette", "stabilo_88", "--colour-pen", "0.4,#E4002B")
    assert output.startswith("FAILED")
    assert "one pen" in output


def test_colour_pens_round_trip_through_a_project_file(tmp_path: Path) -> None:
    red = ColourPen(pen=Pen(name="red", width_mm=0.4, color="#E4002B"), min_chroma=50.0)
    project = Project(
        image=ImageRef(path=_photo(tmp_path), filters=FilterPipeline()),
        paper=Paper(name="A4", width_mm=210, height_mm=297),
        pen=Pen(name="blue", width_mm=0.4, color="#1E3A8A"),
        colour_pens=[red],
        pfm=make_pfm_settings("hatch", HatchSettings()),
        output_path=tmp_path / "out.svg",
    )
    path = tmp_path / "project.yaml"
    save_yaml(project, path)
    assert "colour_pens:" in path.read_text()
    assert load_yaml(path).colour_pens == [red]


def test_palette_flag_is_refused_for_a_project_with_colour_pens(tmp_path: Path) -> None:
    red = ColourPen(pen=Pen(name="red", width_mm=0.4, color="#E4002B"))
    photo = _photo(tmp_path)
    project = Project(
        image=ImageRef(path=photo, filters=FilterPipeline()),
        paper=Paper(name="A4", width_mm=210, height_mm=297),
        pen=Pen(name="blue", width_mm=0.4, color="#1E3A8A"),
        colour_pens=[red],
        pfm=make_pfm_settings("hatch", HatchSettings()),
        output_path=tmp_path / "out.svg",
    )
    path = tmp_path / "project.yaml"
    save_yaml(project, path)
    result = CliRunner().invoke(
        main,
        [
            "convert", str(photo), "--project", str(path),
            "--palette", "stabilo_88", "--no-vpype", "-q",
        ],
        env={"XDG_CONFIG_HOME": str(tmp_path / "config")},
    )  # fmt: skip
    assert result.exit_code == 2
    assert "--palette" in result.output
    assert "colour_pens" in result.output
    assert "Conversion failed" not in result.output


def test_palette_flag_is_refused_for_a_project_with_a_background_pen(tmp_path: Path) -> None:
    photo = _photo(tmp_path)
    project = Project(
        image=ImageRef(path=photo, filters=FilterPipeline()),
        paper=Paper(name="A4", width_mm=210, height_mm=297),
        pen=Pen(name="blue", width_mm=0.4, color="#1E3A8A"),
        background_pen=Pen(name="grey", width_mm=0.4, color="#8a8a8a"),
        pfm=make_pfm_settings("hatch", HatchSettings()),
        output_path=tmp_path / "out.svg",
    )
    path = tmp_path / "project.yaml"
    save_yaml(project, path)
    result = CliRunner().invoke(
        main,
        [
            "convert", str(photo), "--project", str(path),
            "--palette", "stabilo_88", "--no-vpype", "-q",
        ],
        env={"XDG_CONFIG_HOME": str(tmp_path / "config")},
    )  # fmt: skip
    assert result.exit_code == 2
    assert "--palette" in result.output
    assert "background_pen" in result.output
    assert "Conversion failed" not in result.output


def test_skin_feature_lines_stay_in_the_main_pen_with_a_background_pen(tmp_path: Path) -> None:
    face = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference" / "face.jpg"
    counts = {}
    for flag in ("--skin-lines", "--no-skin-lines"):
        output = tmp_path / f"{flag}.svg"
        result = CliRunner().invoke(
            main,
            [
                "convert", str(face), "-o", str(output), "--no-vpype", "-q",
                "--paper", "100x100", "--pfm", "hatch", "--skin", "auto", flag,
                "--background-pen", "0.3,#8a8a8a",
                "--background-subject", str(_half_mask(tmp_path)),
            ],
            env={"XDG_CONFIG_HOME": str(tmp_path / "config")},
        )  # fmt: skip
        assert result.exit_code == 0, result.output
        counts[flag] = sum(1 for s in parse_svg_strokes(output, layer="fine") if not s.pen_up)
    assert counts["--skin-lines"] > counts["--no-skin-lines"]


def _half_mask(tmp_path: Path) -> Path:
    path = tmp_path / "subject.png"
    mask = np.full((100, 100), 255, dtype=np.uint8)
    mask[:, 90:] = 0
    Image.fromarray(mask).save(path)
    return path
