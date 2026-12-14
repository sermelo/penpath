"""Tests for single-stroke text layout."""

from __future__ import annotations

from pathlib import Path

import pytest

from penpath.core.models import Paper, Project, TextItem
from penpath.core.project import load_yaml, save_yaml
from penpath.core.text import (
    font_names,
    parse_anchor,
    place_text,
    text_overlaps_ink,
    text_strokes,
)


def test_text_strokes_are_single_stroke_paths() -> None:
    strokes = text_strokes("Feliz Navidad", font="scripts", size_mm=12.0)
    assert strokes
    assert all(len(line.coords) >= 2 for line in strokes)
    xs = [x for line in strokes for x, _ in line.coords]
    assert max(xs) - min(xs) > 10.0


def test_text_strokes_empty_text_is_empty() -> None:
    assert text_strokes("   ") == []


def test_text_strokes_unknown_font_names_available_fonts() -> None:
    with pytest.raises(ValueError, match="futural"):
        text_strokes("hi", font="nope")


def test_text_fonts_include_gothic_alias() -> None:
    assert "futural" in font_names()
    assert "scripts" in font_names()
    assert "gothic" in font_names()


def test_parse_anchor_rejects_bad_values() -> None:
    assert parse_anchor("right,top") == ("right", "top")
    with pytest.raises(ValueError, match="horizontal,vertical"):
        parse_anchor("right")


def test_place_text_anchor_fits_the_page_margin() -> None:
    paper = Paper(name="a4", width_mm=210.0, height_mm=297.0, margin_mm=10.0)
    item = TextItem(text="Hey", size_mm=12.0, at="right,top")
    strokes = place_text(item, paper)
    xs = [x for line in strokes for x, _ in line.coords]
    ys = [y for line in strokes for _, y in line.coords]
    assert max(xs) <= 200.0 + 1e-6
    assert min(ys) >= 10.0 - 1e-6


def test_place_text_clips_to_the_paper_margin() -> None:
    paper = Paper(name="a4", width_mm=210.0, height_mm=297.0, margin_mm=10.0)
    item = TextItem(
        text="A very long caption that runs off the page",
        size_mm=20.0,
        at="center,middle",
        position=(5.0, 150.0),
    )
    strokes = place_text(item, paper)
    xs = [x for line in strokes for x, _ in line.coords]
    assert xs
    assert min(xs) >= 10.0 - 1e-6
    assert max(xs) <= 200.0 + 1e-6


def test_place_text_relative_to_drawing_bounds() -> None:
    paper = Paper(name="a4", width_mm=210.0, height_mm=297.0, margin_mm=10.0)
    item = TextItem(text="X", size_mm=10.0, at="left,top", relative_to="drawing")
    strokes = place_text(item, paper, drawing_bounds_mm=(50.0, 60.0, 100.0, 120.0))
    xs = [x for line in strokes for x, _ in line.coords]
    ys = [y for line in strokes for _, y in line.coords]
    assert min(xs) == pytest.approx(50.0, abs=1e-6)
    assert min(ys) == pytest.approx(60.0, abs=1e-6)


def test_place_text_stacks_repeated_lines_without_overlap() -> None:
    paper = Paper(name="a4", width_mm=210.0, height_mm=297.0, margin_mm=10.0)
    first = TextItem(
        text="Feliz Navidad",
        size_mm=12.0,
        at="right,top",
        line_index=0,
        line_count=2,
    )
    second = TextItem(
        text="2026",
        size_mm=12.0,
        at="right,top",
        line_index=1,
        line_count=2,
    )
    top = [y for line in place_text(first, paper) for _, y in line.coords]
    bottom = [y for line in place_text(second, paper) for _, y in line.coords]
    assert min(top) == pytest.approx(10.0, abs=1e-6)
    assert max(top) < min(bottom)
    assert min(bottom) - max(top) > 1.0
    top_x = [x for line in place_text(first, paper) for x, _ in line.coords]
    bottom_x = [x for line in place_text(second, paper) for x, _ in line.coords]
    assert max(top_x) == pytest.approx(200.0, abs=1e-6)
    assert max(bottom_x) == pytest.approx(200.0, abs=1e-6)


def test_text_overlaps_ink() -> None:
    from shapely import LineString

    ink = [LineString([(0, 0), (10, 0)])]
    assert text_overlaps_ink([LineString([(5, 0), (5, 5)])], ink)
    assert not text_overlaps_ink([LineString([(20, 20), (30, 20)])], ink)


def test_project_yaml_roundtrip_with_text(tmp_path: Path) -> None:
    project = Project.model_validate(
        {
            "image": {
                "path": "tests/fixtures/images/reference/circle.png",
                "filters": {"steps": []},
            },
            "paper": {"name": "a4", "width_mm": 210, "height_mm": 297, "margin_mm": 10},
            "pen": {"name": "fine", "width_mm": 0.3},
            "pfm": {"pfm_type": "sketch_lines"},
            "text": [
                {"text": "Feliz Navidad", "font": "scripts", "size_mm": 12, "at": "right,top"},
                {"text": "2026", "font": "futural", "size_mm": 9, "at": "center,bottom"},
            ],
            "output_path": tmp_path / "out.svg",
        }
    )
    path = tmp_path / "project.yaml"
    save_yaml(project, path)
    loaded = load_yaml(path)
    assert [item.text for item in loaded.text] == ["Feliz Navidad", "2026"]
    assert loaded.text[0].font == "scripts"
