"""Tests for the Triangles PFM (a Delaunay mesh over darkness-weighted dots)."""

from __future__ import annotations

import itertools

import numpy as np
import pytest
from PIL import Image, ImageDraw
from shapely import LineString, Polygon

from penpath.core.drawing.pfm_triangles import (
    TrianglesSettings,
    chain_edges,
    mesh_edges,
    triangles_strokes,
)
from penpath.core.drawing.registry import get_pfm, list_pfms

PX_PER_MM = 4.0


def _disc(size: int = 160) -> Image.Image:
    image = Image.new("L", (size, size), 255)
    ImageDraw.Draw(image).ellipse((40, 40, size - 40, size - 40), fill=0)
    return image


def _draw(image: Image.Image, **overrides: object) -> list[LineString]:
    settings = TrianglesSettings(seed=3, **overrides)  # type: ignore[arg-type]
    return triangles_strokes(image, settings, PX_PER_MM, 0.3)


def _segments(strokes: list[LineString]) -> set[tuple[tuple[float, float], ...]]:
    found = set()
    for stroke in strokes:
        coords = [tuple(map(float, xy)) for xy in stroke.coords]
        found.update(tuple(sorted((a, b))) for a, b in itertools.pairwise(coords))  # type: ignore[arg-type]
    return found


def test_registered_with_its_settings() -> None:
    assert "triangles" in list_pfms()
    fn, settings_model = get_pfm("triangles")
    assert fn is triangles_strokes
    assert settings_model is TrianglesSettings


def test_dark_areas_get_smaller_triangles() -> None:
    """Ink per area inside the black disc is far higher than on the white paper."""
    strokes = _draw(_disc(), point_spacing=1.0)
    disc = Polygon(
        [(80 + 40 * np.cos(t), 80 + 40 * np.sin(t)) for t in np.linspace(0, 2 * np.pi, 64)]
    )
    inside = sum(stroke.intersection(disc).length for stroke in strokes)
    total = sum(stroke.length for stroke in strokes)
    inside_density = inside / disc.area
    outside_density = (total - inside) / (160 * 160 - disc.area)
    assert inside_density > 3 * outside_density


def test_same_seed_gives_the_same_drawing() -> None:
    first = [list(s.coords) for s in _draw(_disc())]
    second = [list(s.coords) for s in _draw(_disc())]
    assert first == second


def test_strokes_stay_inside_the_image() -> None:
    for stroke in _draw(_disc()):
        xs, ys = np.asarray(stroke.coords).T
        assert xs.min() >= 0.0 and ys.min() >= 0.0
        assert xs.max() <= 159.0 and ys.max() <= 159.0


def test_border_dots_draw_a_straight_page_edge() -> None:
    """With the border on, the mesh's outline is the image rectangle."""
    strokes = _draw(_disc())
    xs = np.concatenate([np.asarray(s.coords)[:, 0] for s in strokes])
    assert xs.min() == 0.0
    assert xs.max() == 159.0


def test_white_page_without_density_or_border_is_empty() -> None:
    white = Image.new("L", (80, 80), 255)
    assert _draw(white, min_density=0.0, border=False) == []


def test_chain_edges_draws_every_edge_exactly_once() -> None:
    rng = np.random.default_rng(1)
    points = rng.uniform(0, 100, size=(300, 2))
    edges = mesh_edges(points)
    paths = chain_edges(points, edges)
    drawn = [tuple(sorted((a, b))) for path in paths for a, b in itertools.pairwise(path)]
    assert len(drawn) == len(edges)
    assert set(drawn) == {tuple(edge) for edge in edges.tolist()}
    # Chaining makes far fewer strokes than one per edge.
    assert len(paths) < len(edges) / 3


def test_points_on_one_line_are_joined_in_order() -> None:
    """A one-pixel-wide image has no triangles (#397: Qhull raised)."""
    points = np.array([[0.0, 3.0], [0.0, 0.0], [0.0, 1.0], [0.0, 2.0]])
    assert mesh_edges(points).tolist() == [[0, 3], [1, 2], [2, 3]]


def test_mesh_edges_needs_three_points() -> None:
    assert mesh_edges(np.array([[0.0, 0.0], [1.0, 1.0]])).shape == (0, 2)


def test_strokes_are_the_mesh_edges() -> None:
    """No edge is drawn twice across strokes."""
    strokes = _draw(_disc())
    count = sum(len(stroke.coords) - 1 for stroke in strokes)
    assert count == len(_segments(strokes))


@pytest.mark.parametrize(
    ("field", "value"),
    [("point_spacing", 0.0), ("tone_gamma", 0.0), ("min_density", 1.5), ("max_points", 10)],
)
def test_settings_are_validated(field: str, value: float) -> None:
    with pytest.raises(ValueError):
        TrianglesSettings(**{field: value})  # type: ignore[arg-type]


def test_rejects_a_bad_scale() -> None:
    with pytest.raises(ValueError):
        triangles_strokes(_disc(), TrianglesSettings(), 0.0, 0.3)
