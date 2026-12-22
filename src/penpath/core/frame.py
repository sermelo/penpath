"""Decorative frames drawn round the picture (``penpath convert --frame``).

A frame is laid out in paper millimetres, like text. The photo is first made
smaller by the frame's thickness and padding (:func:`paper_inside_frame`), so
the frame stays inside the paper margins and never runs over the drawing. The
drawing is then clipped to the frame's opening, which only changes frames whose
opening isn't a rectangle (``rounded``, ``oval``, ``arch``, ...).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, get_args

import numpy as np
from shapely import LineString, MultiLineString, Point, Polygon, box
from shapely.affinity import scale as scale_geometry

if TYPE_CHECKING:
    from penpath.core.models import Frame, Paper

Rect = tuple[float, float, float, float]

_ARC_SEGMENTS = 32
_MIN_OPENING_MM = 10.0
# How far a `sketch` line strays from straight, in millimetres.
_WOBBLE_MM = 0.4
# `size` when it is not given: corner size, band width, corner square or overshoot.
_DEFAULT_SIZE_MM = {
    "rounded": 8.0,
    "cut": 8.0,
    "notched": 8.0,
    "band": 4.0,
    "corners": 6.0,
    "sketch": 3.0,
}


@dataclass(frozen=True)
class PlacedFrame:
    """A frame laid out on the paper.

    Attributes
    ----------
    strokes_mm : list[LineString]
        The frame's lines in paper millimetres.
    opening_mm : Polygon
        Where the drawing may be: inside the frame, less the padding.
    """

    strokes_mm: list[LineString]
    opening_mm: Polygon


def frame_styles() -> list[str]:
    """Return the names of the built-in frame styles."""
    from penpath.core.models import FrameStyle

    return list(get_args(FrameStyle))


def parse_frame_spec(spec: str) -> Frame:
    """Parse ``STYLE[:key=value,...]``, for example ``band:size=5,lines=2``.

    Keys are the :class:`~penpath.core.models.Frame` fields, with or without
    ``_mm``.

    Raises
    ------
    ValueError
        If the style, a key or a value is not valid.
    """
    from pydantic import ValidationError

    from penpath.core.models import Frame

    style, _, options = spec.partition(":")
    style = style.strip()
    if style not in frame_styles():
        raise ValueError(f"unknown frame style '{style}'; use one of: {', '.join(frame_styles())}")
    names = {name.removesuffix("_mm"): name for name in Frame.model_fields if name != "style"}
    values: dict[str, object] = {"style": style}
    for entry in filter(None, (part.strip() for part in options.split(","))):
        key, equals, value = entry.partition("=")
        if not equals:
            raise ValueError(f"frame options need key=value, got '{entry}' in '{spec}'")
        name = names.get(key.strip().removesuffix("_mm"))
        if name is None:
            raise ValueError(
                f"unknown frame option '{key.strip()}'; use one of: {', '.join(sorted(names))}"
            )
        values[name] = value.strip()
    try:
        return Frame.model_validate(values)
    except ValidationError as error:
        first = error.errors()[0]
        raise ValueError(f"frame option '{first['loc'][0]}': {first['msg']}") from error


def _size(frame: Frame) -> float:
    """Return the style's size in millimetres: the frame's own, or its default."""
    return frame.size_mm if frame.size_mm is not None else _DEFAULT_SIZE_MM.get(frame.style, 0.0)


def _thickness(frame: Frame) -> float:
    """Return the distance from the frame's outer edge to its innermost line."""
    if frame.style == "sketch":  # passes over the same line, not concentric lines
        return _size(frame) + _WOBBLE_MM
    look = _size(frame) if frame.style in ("band", "corners") else 0.0
    return look + (frame.lines - 1) * frame.gap_mm


def paper_inside_frame(paper: Paper, frame: Frame) -> Paper:
    """Return the paper with its margins widened to leave room for the frame.

    Raises
    ------
    ValueError
        If less than 10 mm would be left for the drawing in either direction.
    """
    inset = frame.margin_mm + _thickness(frame) + frame.padding_mm
    top, right, bottom, left = (side + inset for side in paper.margins_mm)
    inner = paper.model_copy(update={"margin_mm": (top, right, bottom, left)})
    if min(inner.drawable_width_mm, inner.drawable_height_mm) < _MIN_OPENING_MM:
        raise ValueError(
            f"frame '{frame.style}' leaves less than {_MIN_OPENING_MM:g} mm for the drawing on "
            f"{paper.width_mm:g}x{paper.height_mm:g} mm paper: use a thinner frame, a smaller "
            "margin or larger paper"
        )
    return inner


def _arc(cx: float, cy: float, radius: float, start: float, end: float) -> list[Point]:
    """Points of a circular arc, angles in degrees, clockwise on the page."""
    angles = np.radians(np.linspace(start, end, _ARC_SEGMENTS + 1))
    return [Point(cx + radius * math.cos(a), cy + radius * math.sin(a)) for a in angles]


def _outline(frame: Frame, rect: Rect) -> Polygon:
    """Return the frame's outer edge as a closed shape filling ``rect``."""
    x0, y0, x1, y1 = rect
    width, height = x1 - x0, y1 - y0
    size = min(_size(frame), width / 3, height / 3)
    if frame.style == "oval":
        circle = Point((x0 + x1) / 2, (y0 + y1) / 2).buffer(1.0, quad_segs=_ARC_SEGMENTS * 2)
        return scale_geometry(circle, width / 2, height / 2)
    if frame.style == "arch":
        # A round arch; on wide paper a flatter, elliptical one.
        rise = min(width / 2, height / 2)
        top = [
            (p.x, y0 + rise + (p.y - y0 - rise) * rise / (width / 2))
            for p in _arc((x0 + x1) / 2, y0 + rise, width / 2, 180, 360)
        ]
        return Polygon([(x0, y1), *top, (x1, y1)])
    if frame.style == "cut":
        return Polygon(
            [
                (x0 + size, y0),
                (x1 - size, y0),
                (x1, y0 + size),
                (x1, y1 - size),
                (x1 - size, y1),
                (x0 + size, y1),
                (x0, y1 - size),
                (x0, y0 + size),
            ]
        )
    if frame.style == "rounded":
        return Polygon(
            [
                *_arc(x0 + size, y0 + size, size, 180, 270),
                *_arc(x1 - size, y0 + size, size, 270, 360),
                *_arc(x1 - size, y1 - size, size, 0, 90),
                *_arc(x0 + size, y1 - size, size, 90, 180),
            ]
        )
    if frame.style == "notched":
        return Polygon(
            [
                *_arc(x0, y0, size, 90, 0),
                *_arc(x1, y0, size, 180, 90),
                *_arc(x1, y1, size, 270, 180),
                *_arc(x0, y1, size, 360, 270),
            ]
        )
    return box(*rect)


def _inside(shape: Polygon, distance: float) -> Polygon:
    """Return ``shape`` made smaller by ``distance`` all round, corners kept sharp."""
    if distance <= 0:
        return shape
    return shape.buffer(-distance, join_style="mitre", quad_segs=_ARC_SEGMENTS)


def _closed(shape: Polygon) -> LineString:
    """Return a shape's edge as one closed stroke."""
    return LineString(shape.exterior.coords)


def _band(outer: Polygon, inner: Polygon, spacing: float) -> list[LineString]:
    """Return the diagonal hatching between two rectangles."""
    x0, y0, x1, y1 = outer.bounds
    ring = outer.difference(inner)
    step = spacing * math.sqrt(2)
    height = y1 - y0
    strokes: list[LineString] = []
    for index in range(1, int((x1 - x0 + height) / step) + 1):
        start = x0 + index * step
        parts = LineString([(start, y0), (start - height, y1)]).intersection(ring)
        found = parts.geoms if isinstance(parts, MultiLineString) else [parts]
        strokes.extend(p for p in found if isinstance(p, LineString) and p.length > spacing / 2)
    return strokes


def _corners(rect: Rect, size: float) -> list[LineString]:
    """Return a rectangle and four lines that cross into a square at each corner."""
    x0, y0, x1, y1 = rect
    size = min(size, (x1 - x0) / 3, (y1 - y0) / 3)
    return [
        _closed(box(*rect)),
        LineString([(x0, y0 + size), (x1, y0 + size)]),
        LineString([(x1 - size, y0), (x1 - size, y1)]),
        LineString([(x1, y1 - size), (x0, y1 - size)]),
        LineString([(x0 + size, y1), (x0 + size, y0)]),
    ]


def _sketch(rect: Rect, overshoot: float, passes: int, seed: int) -> list[LineString]:
    """Return four slightly wavy lines per pass that cross at the corners."""
    rng = np.random.default_rng(seed)
    x0, y0, x1, y1 = rect
    inset = overshoot + _WOBBLE_MM
    left, top, right, bottom = x0 + inset, y0 + inset, x1 - inset, y1 - inset
    strokes: list[LineString] = []
    for _ in range(passes):
        for horizontal, across, start, end in (
            (True, top, left, right),
            (False, right, top, bottom),
            (True, bottom, right, left),
            (False, left, bottom, top),
        ):
            direction = math.copysign(1.0, end - start)
            first = start - direction * overshoot * rng.uniform(0.3, 1.0)
            last = end + direction * overshoot * rng.uniform(0.3, 1.0)
            along = np.linspace(first, last, max(8, int(abs(last - first) / 2)))
            t = np.linspace(0.0, 1.0, along.size)
            wave = np.zeros_like(t)
            for cycles, weight in ((0.7, 1.0), (1.9, 2.0), (4.3, 5.0)):
                wave += np.sin(2 * math.pi * (cycles * t + rng.uniform())) / weight
            off = across + _WOBBLE_MM * wave / 1.7
            points = zip(along, off, strict=True) if horizontal else zip(off, along, strict=True)
            strokes.append(LineString([(float(x), float(y)) for x, y in points]))
    return strokes


def place_frame(frame: Frame, paper: Paper, picture_mm: Rect | None = None) -> PlacedFrame:
    """Lay the frame out on the paper.

    Parameters
    ----------
    frame : Frame
        The frame's style and settings.
    paper : Paper
        The real paper, with its own margins (not :func:`paper_inside_frame`'s).
    picture_mm : tuple[float, float, float, float] | None, optional
        The picture's rectangle ``(x0, y0, x1, y1)`` on the page, for a frame
        round the picture. ``None`` puts the frame round the whole drawable area.

    Returns
    -------
    PlacedFrame
        The frame's strokes and the opening the drawing has to stay in.
    """
    inner = paper_inside_frame(paper, frame)
    x0, y0 = inner.drawable_origin_mm
    area = (x0, y0, x0 + inner.drawable_width_mm, y0 + inner.drawable_height_mm)
    if frame.around == "picture" and picture_mm is not None:
        # A picture placed at its own size (fit=none) can be larger than the area.
        area = (
            max(area[0], picture_mm[0]),
            max(area[1], picture_mm[1]),
            min(area[2], picture_mm[2]),
            min(area[3], picture_mm[3]),
        )
    out = _thickness(frame) + frame.padding_mm
    rect = (area[0] - out, area[1] - out, area[2] + out, area[3] + out)
    if frame.style == "sketch":
        strokes = _sketch(rect, _size(frame), frame.lines, frame.seed)
        return PlacedFrame(strokes, box(*area))
    outline = _outline(frame, rect)
    strokes = []
    start = 0.0
    if frame.style == "corners":
        start = _size(frame)
        strokes = _corners(rect, start)
    else:
        strokes.append(_closed(outline))
    if frame.style == "band":
        start = _size(frame)
        inner_edge = _inside(outline, start)
        strokes += [*_band(outline, inner_edge, frame.gap_mm), _closed(inner_edge)]
    strokes += [
        _closed(_inside(outline, start + index * frame.gap_mm)) for index in range(1, frame.lines)
    ]
    return PlacedFrame(strokes, _inside(outline, out))


__all__ = ["PlacedFrame", "frame_styles", "paper_inside_frame", "parse_frame_spec", "place_frame"]
