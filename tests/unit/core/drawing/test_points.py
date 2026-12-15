"""Tests for small bright point detection and marks."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest
from click.testing import CliRunner
from PIL import Image, ImageDraw
from shapely import LineString

from penpath.cli.main import main
from penpath.core.drawing.points import (
    BrightPoint,
    PointSettings,
    apply_points,
    clip_around_points,
    closest_pen_index,
    detect_points,
    parse_points_spec,
    point_marks,
)
from penpath.core.models import Pen


def _lights() -> Image.Image:
    image = Image.new("RGB", (240, 200), (35, 35, 45))
    draw = ImageDraw.Draw(image)
    draw.ellipse((38, 48, 46, 56), fill=(255, 230, 120))
    draw.ellipse((108, 78, 118, 88), fill=(255, 255, 255))
    draw.ellipse((188, 138, 196, 146), fill=(255, 180, 80))
    return image


def test_detect_points_finds_bright_lights() -> None:
    points = detect_points(_lights(), PointSettings(max=10), pixels_per_mm=5.0)
    assert len(points) == 3
    assert all(0.5 <= point.radius_px / 5.0 <= 2.0 for point in points)
    assert all(point.contrast >= 0.25 for point in points)


def test_detect_points_respects_contrast_and_max() -> None:
    flat = Image.new("RGB", (120, 120), (100, 100, 100))
    assert detect_points(flat, PointSettings(), pixels_per_mm=5.0) == []
    points = detect_points(_lights(), PointSettings(max=1, contrast=0.1), pixels_per_mm=5.0)
    assert len(points) == 1


def test_parse_points_spec_validates_keys() -> None:
    settings = parse_points_spec("mark=ring,size=2,max=30,contrast=0.4")
    assert settings.mark == "ring"
    assert settings.size == 2.0
    assert settings.max == 30
    with pytest.raises(ValueError, match="unknown points option"):
        parse_points_spec("nope=1")
    with pytest.raises(ValueError, match="key=value"):
        parse_points_spec("star")


def test_point_marks_styles() -> None:
    point = BrightPoint(50.0, 50.0, 5.0, 0.6, (1.0, 0.9, 0.5))
    ring = point_marks([point], PointSettings(mark="ring", size=1.5), 5.0)
    assert len(ring) == 1
    star = point_marks([point], PointSettings(mark="star", size=1.5), 5.0)
    assert len(star) == 8
    assert point_marks([point], PointSettings(mark="none"), 5.0) == []


def test_catchlight_in_skin_is_clean_paper_only() -> None:
    point = BrightPoint(50.0, 50.0, 5.0, 0.8, (1.0, 1.0, 1.0), in_skin=True)
    assert point_marks([point], PointSettings(mark="star", catchlights=True), 5.0) == []
    assert point_marks([point], PointSettings(mark="star", catchlights=False), 5.0)


def test_clip_around_points_removes_the_paper_disc() -> None:
    point = BrightPoint(50.0, 50.0, 3.0, 0.8, (1.0, 1.0, 1.0))
    line = LineString([(20.0, 50.0), (80.0, 50.0)])
    clipped = clip_around_points([line], [point], 5.0)
    assert len(clipped) == 2
    for part in clipped:
        for x, y in part.coords:
            distance = np.hypot(x - point.x, y - point.y)
            assert distance >= point.radius_px + 0.15 * 5.0 - 1e-6


def test_marks_go_to_closest_palette_pen() -> None:
    point = BrightPoint(50.0, 50.0, 4.0, 0.8, (1.0, 0.85, 0.1))
    pens = [
        Pen(name="red", width_mm=0.3, color="#CC0000"),
        Pen(name="yellow", width_mm=0.3, color="#F2C200"),
        Pen(name="blue", width_mm=0.3, color="#1C3FC4"),
    ]
    assert closest_pen_index([point], pens) == 1
    lines = [[], [], []]
    cleaned, _key, found = apply_points(
        lines, [], _lights(), PointSettings(max=10), pens, pixels_per_mm=5.0
    )
    assert len(found) == 3
    assert all(len(cleaned[i]) == 0 for i in (0, 2))
    assert len(cleaned[1]) == 3 * 8


def test_convert_points_flag_and_unchanged_without_flag(tmp_path: Path) -> None:
    source = tmp_path / "lights.png"
    _lights().save(source)
    runner = CliRunner()
    plain = tmp_path / "plain.svg"
    marked = tmp_path / "marked.svg"
    args = [
        "convert",
        str(source),
        "--max-resolution",
        "240",
        "--pfm",
        "hatch",
        "--no-vpype",
        "--no-auto-equalize",
        "--no-auto-orient",
    ]
    assert runner.invoke(main, [*args, str(plain)]).exit_code == 0
    result = runner.invoke(main, [*args, "--points", "mark=ring,size=1.5,max=20", str(marked)])
    assert result.exit_code == 0, result.output
    assert "Bright points: 3 marked" in result.output
    assert plain.read_bytes() != marked.read_bytes()
    bad = runner.invoke(main, [*args, "--points", "nope=1", str(marked)])
    assert bad.exit_code == 2
    assert "--points" in bad.output
    root = ET.parse(marked).getroot()
    assert any("layer" in element.get("id", "") for element in root.iter())


def test_large_skin_highlight_is_dropped_and_tiny_catchlight_kept() -> None:
    image = Image.new("RGB", (240, 200), (170, 130, 105))
    draw = ImageDraw.Draw(image)
    draw.ellipse((30, 80, 38, 88), fill=(255, 240, 220))  # ~0.8 mm radius catchlight
    draw.ellipse((150, 60, 166, 76), fill=(255, 255, 255))  # ~1.6 mm highlight
    skin = np.ones((200, 240), dtype=bool)
    points = detect_points(
        image, PointSettings(max=10, catchlights=True, catchlight_radius=1.0), 5.0, skin=skin
    )
    assert len(points) == 1
    assert points[0].radius_px / 5.0 <= 1.0
    assert points[0].in_skin
    assert point_marks(points, PointSettings(mark="star", catchlights=True), 5.0) == []


def test_faint_light_print_is_rejected_by_minimum_contrast() -> None:
    image = Image.new("RGB", (160, 120), (90, 90, 95))
    draw = ImageDraw.Draw(image)
    draw.ellipse((70, 50, 82, 62), fill=(130, 130, 135))  # ~0.17 contrast
    assert detect_points(image, PointSettings(), 5.0) == []
    found = detect_points(image, PointSettings(contrast=0.1), 5.0)
    assert len(found) == 1


def test_points_are_ranked_by_contrast_times_size_for_max() -> None:
    image = Image.new("RGB", (260, 200), (30, 30, 35))
    draw = ImageDraw.Draw(image)
    draw.ellipse((30, 50, 40, 60), fill=(180, 180, 180))
    draw.ellipse((150, 50, 168, 68), fill=(255, 255, 255))
    points = detect_points(image, PointSettings(max=1), 5.0)
    assert len(points) == 1
    assert points[0].x > 100.0
