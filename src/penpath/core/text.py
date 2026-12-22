"""Single-stroke text placed on the paper, using Hershey fonts.

The fonts are the 96 printable ASCII Hershey glyphs shipped with vpype (public
domain glyph data, MIT adaptation; see ``presets/fonts/README.md``). Every
stroke is a plain polyline, so the result plots without fills or font files.

Text is laid out in paper millimetres, independent of the image. A text item
is anchored at a corner or edge of the drawable area (or of the drawing's
ink), may instead give an explicit ``position``, and is finally clipped to the
paper margin so it can never plot outside the drawable area.
"""

from __future__ import annotations

import gzip
import json
import math
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from shapely import GeometryCollection, LineString, MultiLineString, clip_by_rect
from shapely.ops import unary_union

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from penpath.core.models import Paper, TextItem

_FONT_DIR = Path(__file__).resolve().parent.parent / "presets" / "fonts"
_FONT_ALIASES = {"gothic": "gothiceng"}
_MIN_GLYPH = 32
_GLYPH_COUNT = 96

AnchorH = Literal["left", "center", "right"]
AnchorV = Literal["top", "middle", "bottom"]


@cache
def _font_data(
    name: str,
) -> tuple[list[tuple[float, float, list[list[tuple[float, float]]]]], float]:
    """Load one font: glyph records and the full font's height in glyph units."""
    resolved = _FONT_ALIASES.get(name, name)
    path = _FONT_DIR / f"{resolved}.json.gz"
    if not path.is_file():
        available = ", ".join(font_names())
        raise ValueError(f"unknown text font '{name}'; use one of: {available}")
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        data = json.load(stream)
    glyphs: list[tuple[float, float, list[list[tuple[float, float]]]]] = []
    min_y = math.inf
    max_y = -math.inf
    for glyph in data["glyphs"]:
        lines = [[(float(point[0]), float(point[1])) for point in line] for line in glyph["lines"]]
        glyphs.append((float(glyph["lt"]), float(glyph["rt"]), lines))
        for line in lines:
            for _, y in line:
                min_y = min(min_y, y)
                max_y = max(max_y, y)
    return glyphs, max(max_y - min_y, 1.0)


def font_names() -> list[str]:
    """Return the available Hershey font names, including the ``gothic`` alias."""
    names = sorted(path.name.removesuffix(".json.gz") for path in _FONT_DIR.glob("*.json.gz"))
    return sorted([*names, *_FONT_ALIASES])


def parse_anchor(value: str) -> tuple[AnchorH, AnchorV]:
    """Parse ``horizontal,vertical`` (for example ``right,top``)."""
    parts = [part.strip().lower() for part in value.split(",")]
    if len(parts) != 2:
        raise ValueError(f"text anchor must be 'horizontal,vertical', got '{value}'")
    horizontal, vertical = parts
    if horizontal not in ("left", "center", "right"):
        raise ValueError(
            f"text anchor horizontal must be left, center or right, got '{horizontal}'"
        )
    if vertical not in ("top", "middle", "bottom"):
        raise ValueError(f"text anchor vertical must be top, middle or bottom, got '{vertical}'")
    return horizontal, vertical  # type: ignore[return-value]


def text_strokes(
    text: str,
    *,
    font: str = "futural",
    size_mm: float = 12.0,
    scale: float = 1.0,
    rotation_deg: float = 0.0,
) -> list[LineString]:
    """Render one line of single-stroke text, centred on the origin.

    Parameters
    ----------
    text : str
        Text to draw. Characters outside printable ASCII are skipped.
    font : str, optional
        Hershey font name (see :func:`font_names`). Default ``futural``.
    size_mm : float, optional
        Font height in millimetres. Default 12.
    scale : float, optional
        Extra scale factor, positive. Default 1.
    rotation_deg : float, optional
        Rotation in degrees, clockwise on the page. Default 0.

    Returns
    -------
    list[LineString]
        Glyph strokes in millimetres, with the text's bounding-box centre at
        ``(0, 0)``. Empty text gives an empty list.

    Raises
    ------
    ValueError
        If the font is unknown or a size/scale is not positive.
    """
    if size_mm <= 0:
        raise ValueError(f"text size must be positive, got {size_mm}")
    if scale <= 0:
        raise ValueError(f"text scale must be positive, got {scale}")
    glyphs, font_height = _font_data(font)
    if not text.strip():
        return []
    unit = size_mm * scale / font_height
    space_advance = glyphs[0][1] - glyphs[0][0]
    x = 0.0
    raw: list[list[tuple[float, float]]] = []
    for char in text:
        index = ord(char) - _MIN_GLYPH
        if not 0 <= index < _GLYPH_COUNT:
            index = 0 if char.isspace() else -1
        if index < 0:
            continue
        lt, rt, lines = glyphs[index]
        raw.extend([(px + x - lt, py) for px, py in line] for line in lines if len(line) >= 2)
        x += rt - lt
        if index == 0 and char != " ":
            x += space_advance
    if not raw:
        return []
    xs = [px for line in raw for px, _ in line]
    ys = [py for line in raw for _, py in line]
    cx = (min(xs) + max(xs)) / 2.0
    cy = (min(ys) + max(ys)) / 2.0
    angle = math.radians(rotation_deg)
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    strokes: list[LineString] = []
    for line in raw:
        points = []
        for px, py in line:
            lx, ly = (px - cx) * unit, (py - cy) * unit
            rx = lx * cos_a - ly * sin_a
            ry = lx * sin_a + ly * cos_a
            points.append((rx, ry))
        if len(points) >= 2:
            strokes.append(LineString(points))
    return strokes


def _transform(strokes: Iterable[LineString], dx: float, dy: float) -> list[LineString]:
    """Translate strokes in millimetres by ``(dx, dy)``."""
    return [
        LineString([(x + dx, y + dy) for x, y in line.coords])
        for line in strokes
        if not line.is_empty
    ]


def _bounds(strokes: Sequence[LineString]) -> tuple[float, float, float, float] | None:
    coords = [coord for line in strokes for coord in line.coords]
    if not coords:
        return None
    xs = [point[0] for point in coords]
    ys = [point[1] for point in coords]
    return min(xs), min(ys), max(xs), max(ys)


def text_anchor_mm(
    item: TextItem,
    paper: Paper,
    drawing_bounds_mm: tuple[float, float, float, float] | None = None,
) -> tuple[float, float]:
    """Return the page point ``(x_mm, y_mm)`` a text item is anchored at.

    ``item.position`` when it is set; else the matching point of the page's
    drawable rectangle, or of ``drawing_bounds_mm`` when ``item.relative_to ==
    "drawing"`` (falling back to the drawable rectangle without bounds).
    """
    if item.position is not None:
        return item.position
    if item.relative_to == "drawing" and drawing_bounds_mm is not None:
        x0, y0, x1, y1 = drawing_bounds_mm
    else:
        x0, y0 = paper.drawable_origin_mm
        x1, y1 = x0 + paper.drawable_width_mm, y0 + paper.drawable_height_mm
    inset = item.inset_mm
    x0, y0, x1, y1 = x0 + inset, y0 + inset, x1 - inset, y1 - inset
    if x1 < x0:
        x0 = x1 = (x0 + x1) / 2.0
    if y1 < y0:
        y0 = y1 = (y0 + y1) / 2.0
    horizontal, vertical = parse_anchor(item.at)
    ax = {"left": x0, "center": (x0 + x1) / 2.0, "right": x1}[horizontal]
    ay = {"top": y0, "middle": (y0 + y1) / 2.0, "bottom": y1}[vertical]
    return ax, ay


def layout_text(
    item: TextItem,
    paper: Paper,
    drawing_bounds_mm: tuple[float, float, float, float] | None = None,
) -> list[LineString]:
    """Place one text item at its anchor, without clipping it to the drawable area."""
    local = text_strokes(
        item.text,
        font=item.font,
        size_mm=item.size_mm,
        scale=item.scale,
        rotation_deg=item.rotation_deg,
    )
    bounds = _bounds(local)
    if bounds is None:
        return []
    ax, ay = text_anchor_mm(item, paper, drawing_bounds_mm)
    min_x, min_y, max_x, max_y = bounds
    horizontal, vertical = parse_anchor(item.at)
    dx = ax - {"left": min_x, "center": (min_x + max_x) / 2.0, "right": max_x}[horizontal]
    count = max(1, item.line_count)
    index = min(max(0, item.line_index), count - 1)
    step = item.line_spacing * item.size_mm
    height = max_y - min_y
    if vertical == "top":
        dy = ay + index * step - min_y
    elif vertical == "bottom":
        dy = ay - (count - 1 - index) * step - max_y
    else:
        group_height = (count - 1) * step + height
        group_top = ay - group_height / 2.0
        dy = group_top + index * step - min_y
    return _transform(local, dx, dy)


def place_text(
    item: TextItem,
    paper: Paper,
    drawing_bounds_mm: tuple[float, float, float, float] | None = None,
) -> list[LineString]:
    """Place one text item on the paper and clip it to the drawable area.

    The anchor point is :func:`text_anchor_mm`'s.
    """
    origin_x, origin_y = paper.drawable_origin_mm
    return clip_to_rect(
        layout_text(item, paper, drawing_bounds_mm),
        origin_x,
        origin_y,
        origin_x + paper.drawable_width_mm,
        origin_y + paper.drawable_height_mm,
    )


def clip_to_rect(
    strokes: Iterable[LineString], x0: float, y0: float, x1: float, y1: float
) -> list[LineString]:
    """Clip strokes to a millimetre rectangle, keeping non-empty lines."""
    clipped: list[LineString] = []
    for line in strokes:
        if line.is_empty:
            continue
        result = clip_by_rect(line, x0, y0, x1, y1)
        if result.is_empty:
            continue
        parts: Iterable[LineString]
        if isinstance(result, LineString):
            parts = [result]
        elif isinstance(result, MultiLineString):
            parts = list(result.geoms)
        elif isinstance(result, GeometryCollection):
            parts = [part for part in result.geoms if isinstance(part, LineString)]
        else:
            parts = []
        clipped.extend(part for part in parts if len(part.coords) >= 2)
    return clipped


def text_overlaps_ink(
    text_strokes_mm: Sequence[LineString],
    ink_mm: Sequence[LineString],
    clearance_mm: float = 1.0,
) -> bool:
    """Whether any text stroke touches or is within ``clearance_mm`` of drawing ink."""
    if not text_strokes_mm or not ink_mm:
        return False
    ink = unary_union([line for line in ink_mm if not line.is_empty])
    if ink.is_empty:
        return False
    for stroke in text_strokes_mm:
        if stroke.is_empty:
            continue
        if stroke.intersects(ink):
            return True
        if clearance_mm > 0.0 and stroke.distance(ink) <= clearance_mm:
            return True
    return False


@dataclass(frozen=True)
class PlacedText:
    """One text item laid out on the paper."""

    item: TextItem
    strokes_mm: list[LineString]


def layout_text_items(
    items: Sequence[TextItem],
    paper: Paper,
    drawing_bounds_mm: tuple[float, float, float, float] | None = None,
) -> list[PlacedText]:
    """Lay out every text item in order."""
    return [PlacedText(item, place_text(item, paper, drawing_bounds_mm)) for item in items]


__all__ = [
    "PlacedText",
    "clip_to_rect",
    "font_names",
    "layout_text",
    "layout_text_items",
    "parse_anchor",
    "place_text",
    "text_anchor_mm",
    "text_overlaps_ink",
    "text_strokes",
]
