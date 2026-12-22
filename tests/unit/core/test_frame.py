"""Decorative frames (#319): geometry, spec parsing and how convert uses them."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image
from shapely import LineString, MultiLineString, box
from shapely.ops import unary_union

from penpath.core.convert import Drawing, draw_project
from penpath.core.drawing.pfm_hatch import HatchSettings
from penpath.core.frame import (
    frame_styles,
    paper_inside_frame,
    parse_frame_spec,
    place_frame,
)
from penpath.core.image.pipeline import FilterPipeline
from penpath.core.models import Frame, ImageRef, Paper, Pen, Project, TextItem, make_pfm_settings
from penpath.core.project import load_yaml, save_yaml

_PAPER = Paper(name="card", width_mm=100, height_mm=80, margin_mm=5)
_DRAWABLE = box(5, 5, 95, 75)


def _project(tmp_path: Path, **update: object) -> Project:
    """A dark 60x40 px picture hatched on the 100x80 mm paper."""
    photo = tmp_path / "photo.png"
    Image.new("RGB", (60, 40), "#303030").save(photo)
    return Project(
        image=ImageRef(path=photo, filters=FilterPipeline(), auto_equalize=False),
        paper=_PAPER,
        pen=Pen(name="fine", width_mm=0.3),
        pfm=make_pfm_settings("hatch", HatchSettings()),
        output_path=tmp_path / "out.svg",
        **update,  # type: ignore[arg-type]
    )


def _drawn_mm(drawing: Drawing) -> list[LineString]:
    """The picture's strokes (without frame and text) in paper millimetres."""
    spot = drawing.image_placement
    width, height = drawing.working_size_px
    return [
        LineString(
            [
                (spot.x + x * spot.width / width, spot.y + y * spot.height / height)
                for x, y in s.coords
            ]
        )
        for strokes in drawing.strokes_by_pen
        for s in strokes
    ]


def _extras(drawing: Drawing) -> list[LineString]:
    return [s for strokes in drawing.text_strokes_by_pen for s in strokes]


@pytest.mark.parametrize("lines", [1, 3])
@pytest.mark.parametrize("style", frame_styles())
def test_every_style_stays_in_the_margins_and_off_the_picture(style: str, lines: int) -> None:
    frame = Frame.model_validate({"style": style, "lines": lines})
    inner = paper_inside_frame(_PAPER, frame)
    x, y = inner.drawable_origin_mm
    picture = (x, y, x + inner.drawable_width_mm, y + inner.drawable_height_mm)

    placed = place_frame(frame, _PAPER, picture)

    ink = unary_union(placed.strokes_mm)
    assert _DRAWABLE.buffer(1e-6).covers(ink)
    # The padding (2 mm) stays blank, less the wobble of a hand-drawn line.
    slack = 0.5 if style == "sketch" else 0.05
    assert placed.opening_mm.distance(ink) >= frame.padding_mm - slack
    assert box(*picture).buffer(1e-6).covers(placed.opening_mm)


@pytest.mark.parametrize("style", [s for s in frame_styles() if s != "sketch"])
def test_no_line_is_drawn_twice(style: str) -> None:
    """Drawing over a line doubles its ink, so shared edges are drawn once."""
    placed = place_frame(Frame.model_validate({"style": style, "lines": 2}), _PAPER)
    total = sum(line.length for line in placed.strokes_mm)
    assert unary_union(placed.strokes_mm).length == pytest.approx(total)


def test_lines_are_concentric_at_the_gap() -> None:
    first, second = place_frame(Frame(lines=2, gap_mm=3), _PAPER).strokes_mm
    assert first.distance(second) == pytest.approx(3)
    assert first.is_closed
    assert second.is_closed


def test_a_frame_goes_round_the_picture_or_the_page() -> None:
    picture = (30.0, 20.0, 70.0, 60.0)
    (near,) = place_frame(Frame(), _PAPER, picture).strokes_mm
    (far,) = place_frame(Frame(around="page"), _PAPER, picture).strokes_mm
    assert near.bounds == pytest.approx((28, 18, 72, 62))
    assert far.bounds == pytest.approx(_DRAWABLE.bounds)


def test_margin_moves_the_frame_in() -> None:
    (line,) = place_frame(Frame(margin_mm=4), _PAPER).strokes_mm
    assert line.bounds == pytest.approx((9, 9, 91, 71))


def test_sketch_depends_on_the_seed_only() -> None:
    def coords(seed: int) -> list[object]:
        frame = Frame(style="sketch", seed=seed)
        return [list(s.coords) for s in place_frame(frame, _PAPER).strokes_mm]

    assert coords(1) == coords(1)
    assert coords(1) != coords(2)


def test_a_frame_that_leaves_no_room_is_refused() -> None:
    with pytest.raises(ValueError, match="leaves less than 10 mm"):
        paper_inside_frame(_PAPER, Frame(style="band", size_mm=40))


def test_spec_takes_short_and_full_names() -> None:
    frame = parse_frame_spec("rounded:lines=2, gap=2.5,size_mm=6,around=page")
    assert (frame.style, frame.lines, frame.gap_mm) == ("rounded", 2, 2.5)
    assert (frame.size_mm, frame.around) == (6, "page")
    assert parse_frame_spec("plain") == Frame()


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ("wavy", "unknown frame style 'wavy'; use one of: plain"),
        ("plain:lines", "need key=value"),
        ("plain:colour=red", "unknown frame option 'colour'; use one of: around"),
        ("plain:lines=0", "frame option 'lines'"),
        ("plain:gap=wide", "frame option 'gap_mm'"),
    ],
)
def test_a_bad_spec_says_what_to_fix(spec: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_frame_spec(spec)


def test_convert_fits_the_picture_inside(tmp_path: Path) -> None:
    plain = draw_project(_project(tmp_path))
    framed = draw_project(_project(tmp_path, frame=Frame(lines=2)))

    assert framed.paper == _PAPER, "the page keeps its own margins"
    assert framed.image_placement.width < plain.image_placement.width
    frame_ink = unary_union(_extras(framed))
    assert unary_union(_drawn_mm(framed)).distance(frame_ink) > 1.9
    assert _DRAWABLE.buffer(1e-6).covers(frame_ink)


def test_convert_clips_the_drawing_to_an_oval(tmp_path: Path) -> None:
    drawing = draw_project(_project(tmp_path, frame=Frame(style="oval")))
    edge = _extras(drawing)[0]
    ink = unary_union(_drawn_mm(drawing))
    assert box(*edge.bounds).contains(ink)
    assert ink.distance(edge) > 1.9
    spot = drawing.image_placement
    assert not ink.intersects(box(spot.x, spot.y, spot.x + 3, spot.y + 3))


def test_frame_pen_gets_its_own_layer(tmp_path: Path) -> None:
    own = draw_project(_project(tmp_path, frame=Frame(pen="0.5,#ff0000")))
    assert [pen.name for pen in own.pens] == ["fine", "0.5-#ff0000"]
    assert own.pens[1].color.lower() == "#ff0000"
    assert not own.strokes_by_pen[1]
    assert own.text_strokes_by_pen[1]
    shared = draw_project(_project(tmp_path, frame=Frame()))
    assert [pen.name for pen in shared.pens] == ["fine"]


def test_a_text_knockout_opens_the_frame(tmp_path: Path) -> None:
    text = TextItem(text="Hi", at="center,bottom", inset_mm=0, size_mm=6, knockout_mm=1.5)
    project = _project(tmp_path, frame=Frame(around="page"), text=[text])
    drawing = draw_project(project)
    letters = [s for s in _extras(drawing) if s.length < 30]
    frame = [s for s in _extras(drawing) if s.length >= 30]
    assert letters
    assert unary_union(frame).distance(unary_union(letters)) >= 1.45


def test_the_project_file_keeps_the_frame(tmp_path: Path) -> None:
    frame = Frame(style="arch", lines=2, pen="red")
    save_yaml(_project(tmp_path, frame=frame), tmp_path / "p.yaml")
    assert load_yaml(tmp_path / "p.yaml").frame == frame
    save_yaml(_project(tmp_path), tmp_path / "q.yaml")
    assert "frame" not in (tmp_path / "q.yaml").read_text(encoding="utf-8")


def test_corner_square_lines_reach_the_edge() -> None:
    strokes = place_frame(Frame(style="corners", size_mm=6), _PAPER).strokes_mm
    assert len(strokes) == 5
    assert MultiLineString(strokes[1:]).bounds == pytest.approx(strokes[0].bounds)
