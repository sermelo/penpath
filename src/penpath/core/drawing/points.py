"""Small bright points (fairy lights, bokeh, catchlights) drawn as marks.

A bright point is a small local maximum of lightness, measured as its
white top-hat response: lightness minus a grey opening that removes structures
smaller than the largest point looked for. That finds lights on dark or mid
backgrounds and ignores large bright areas.

Each point gets a clean paper disc (all existing strokes are clipped out of it)
and a deliberate mark inside it: a tiny ring, a sparkle, or nothing. Catchlights
inside skin are left as clean paper by default. With a colour palette the mark
is drawn in the pen closest to the light's sampled colour.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage  # type: ignore[import-untyped]
from shapely import GeometryCollection, LineString, Point
from shapely.geometry import MultiLineString, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union
from skimage import color as skcolor
from skimage.feature import blob_log

from penpath.core.models import Pen, PointSettings

if TYPE_CHECKING:
    from collections.abc import Sequence

    from PIL import Image


def parse_points_spec(spec: str) -> PointSettings:
    """Parse ``key=value,...`` (for example ``mark=star,size=1.5,max=80``)."""
    values: dict[str, object] = {}
    fields = PointSettings.model_fields
    for raw_entry in spec.split(","):
        entry = raw_entry.strip()
        if not entry:
            continue
        if "=" not in entry:
            raise ValueError(f"points options need key=value, got '{entry}' in '{spec}'")
        key, value = entry.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key not in fields:
            raise ValueError(
                f"unknown points option '{key}'; use one of: {', '.join(sorted(fields))}"
            )
        values[key] = value
    try:
        return PointSettings.model_validate(values)
    except ValueError as error:
        raise ValueError(f"invalid --points value '{spec}': {error}") from error


@dataclass(frozen=True)
class BrightPoint:
    """One detected bright point in working-image pixels."""

    x: float
    y: float
    radius_px: float
    contrast: float
    color_rgb: tuple[float, float, float]
    in_skin: bool = False


def detect_points(
    image: Image.Image,
    settings: PointSettings,
    pixels_per_mm: float,
    skin: NDArray[np.bool_] | None = None,
) -> list[BrightPoint]:
    """Find up to ``settings.max`` small bright points in ``image``.

    Uses a multi-scale Laplacian of Gaussian search: bright blobs of about
    0.5 - 3.5 mm light up at their own scale. Each candidate is checked against
    the surrounding ring for ``settings.contrast``. Returns points strongest
    first, in working-image pixel coordinates.
    """
    rgb_img = image.convert("RGB")
    rgb = np.asarray(rgb_img, dtype=np.float64) / 255.0
    lightness = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    height, width = lightness.shape
    if height < 2 or width < 2:
        return []
    min_rad_px = max(0.5, settings.min_radius * pixels_per_mm)
    max_rad_px = max(min_rad_px + 0.5, settings.max_radius * pixels_per_mm)
    min_sigma = max(0.7, min_rad_px * 0.6)
    max_sigma = max(min_sigma + 0.5, max_rad_px * 1.4)
    blobs = blob_log(  # type: ignore[no-untyped-call]
        lightness,
        min_sigma=min_sigma,
        max_sigma=max_sigma,
        num_sigma=8,
        threshold=settings.contrast * 0.25,
        overlap=0.5,
    )
    if len(blobs) == 0:
        return []
    if skin is None and settings.catchlights:
        from penpath.core.image.skin import skin_mask

        skin = skin_mask(image)
    points: list[BrightPoint] = []
    for row, col, sigma in blobs:
        cy, cx = float(row), float(col)
        radius = float(sigma)
        if not (min_rad_px * 0.9 <= radius <= max_rad_px * 1.6):
            continue
        inner_r = max(1, round(max(0.7, radius * 0.7)))
        outer_r = max(inner_r + 1, round(radius * 3.0))
        y0, y1 = max(0, int(cy - outer_r)), min(height, int(cy + outer_r) + 1)
        x0, x1 = max(0, int(cx - outer_r)), min(width, int(cx + outer_r) + 1)
        yy, xx = np.mgrid[y0:y1, x0:x1]
        dist = np.hypot(yy - cy, xx - cx)
        patch = lightness[y0:y1, x0:x1]
        inner = patch[dist <= inner_r]
        ring = patch[(dist >= inner_r * 1.5) & (dist <= outer_r)]
        if inner.size == 0 or ring.size == 0:
            continue
        contrast = float(inner.mean() - np.median(ring))
        if contrast < settings.contrast or float(inner.max()) < 0.45:
            continue
        # A real light is darker on every side; a specular highlight on a
        # gradient or print is not. Sample a ring at eight directions.
        outer = max(2.0, radius * 2.5)
        angles = np.arange(8, dtype=np.float64) * (math.pi / 4.0)
        ring_r = np.clip(cy + outer * np.sin(angles), 0.0, height - 1.0)
        ring_c = np.clip(cx + outer * np.cos(angles), 0.0, width - 1.0)
        ring_dirs = ndimage.map_coordinates(lightness, [ring_r, ring_c], order=1, mode="nearest")
        darker = ring_dirs < float(inner.mean()) - settings.contrast * 0.35
        if int(darker.sum()) < 7:
            continue
        rgb_patch = rgb[y0:y1, x0:x1][dist <= inner_r]
        mean_rgb = rgb_patch.mean(axis=0)
        pixel_row = min(height - 1, max(0, round(cy)))
        pixel_col = min(width - 1, max(0, round(cx)))
        in_skin = bool(skin[pixel_row, pixel_col]) if skin is not None else False
        if in_skin and settings.catchlights and radius / pixels_per_mm > settings.catchlight_radius:
            continue
        points.append(
            BrightPoint(
                x=cx,
                y=cy,
                radius_px=radius,
                contrast=contrast,
                color_rgb=(float(mean_rgb[0]), float(mean_rgb[1]), float(mean_rgb[2])),
                in_skin=in_skin,
            )
        )
    points.sort(key=lambda point: point.contrast * point.radius_px, reverse=True)
    # Edge responses of a sharp disc can produce small-scale duplicates around
    # the real blob; keep the strongest candidate per neighbourhood.
    kept: list[BrightPoint] = []
    for point in points:
        if any(
            math.hypot(point.x - other.x, point.y - other.y)
            <= max(point.radius_px, other.radius_px) * 1.5
            for other in kept
        ):
            continue
        kept.append(point)
        if len(kept) >= settings.max:
            break
    return kept


def closest_pen_index(points: Sequence[BrightPoint], pens: Sequence[Pen]) -> int:
    """Index of the pen whose colour is closest to the mean point colour."""
    if len(pens) == 1:
        return 0
    from PIL import ImageColor

    def pen_lab(pen: Pen) -> NDArray[np.float64]:
        try:
            rgb = np.asarray(ImageColor.getrgb(pen.color)[:3], dtype=np.float64) / 255.0
        except ValueError:
            rgb = np.zeros(3)
        return np.asarray(skcolor.rgb2lab(rgb.reshape(1, 1, 3))[0, 0])

    if not points:
        return 0
    mean_rgb = np.mean([point.color_rgb for point in points], axis=0)
    light_lab = np.asarray(skcolor.rgb2lab(mean_rgb.reshape(1, 1, 3))[0, 0])
    distances = [float(np.linalg.norm(light_lab - pen_lab(pen))) for pen in pens]
    return int(np.argmin(distances))


def _extract_lines(geometry: BaseGeometry | None) -> list[LineString]:
    """Return all non-empty LineString parts of a shapely geometry."""
    if geometry is None or geometry.is_empty:
        return []
    if isinstance(geometry, LineString):
        return [geometry] if len(geometry.coords) >= 2 else []
    if isinstance(geometry, MultiLineString):
        return [line for line in geometry.geoms if len(line.coords) >= 2]
    if isinstance(geometry, GeometryCollection):
        lines: list[LineString] = []
        for part in geometry.geoms:
            lines.extend(_extract_lines(part))
        return lines
    return []


def paper_discs(points: Sequence[BrightPoint], pixels_per_mm: float) -> list[Polygon]:
    """Clean-paper discs around points, in working-image pixels."""
    return [
        Point(point.x, point.y).buffer(point.radius_px + 0.15 * pixels_per_mm) for point in points
    ]


def clip_around_points(
    strokes: Sequence[LineString],
    points: Sequence[BrightPoint],
    pixels_per_mm: float,
) -> list[LineString]:
    """Remove the part of every stroke that enters a point's clean paper disc."""
    if not points or not strokes:
        return list(strokes)
    blockers = unary_union(paper_discs(points, pixels_per_mm))
    clipped: list[LineString] = []
    for line in strokes:
        if line.is_empty:
            continue
        if not line.intersects(blockers):
            clipped.append(line)
            continue
        clipped.extend(_extract_lines(line.difference(blockers)))
    return clipped


def point_marks(
    points: Sequence[BrightPoint],
    settings: PointSettings,
    pixels_per_mm: float,
) -> list[LineString]:
    """Mark strokes for the points, inside their clean paper discs."""
    if settings.mark == "none":
        return []
    size_px = settings.size * pixels_per_mm
    strokes: list[LineString] = []
    for point in points:
        if point.in_skin and settings.catchlights:
            continue
        cx, cy = point.x, point.y
        if settings.mark == "ring":
            radius = max(0.35 * size_px, 0.5)
            steps = 16
            coords = [
                (
                    cx + radius * math.cos(2.0 * math.pi * step / steps),
                    cy + radius * math.sin(2.0 * math.pi * step / steps),
                )
                for step in range(steps + 1)
            ]
            strokes.append(LineString(coords))
        else:
            outer = max(0.75 * size_px, 0.6)
            inner = max(0.15 * size_px, 0.1)
            for step in range(4):
                angle = math.pi * step / 2.0
                strokes.append(
                    LineString(
                        [
                            (cx + inner * math.cos(angle), cy + inner * math.sin(angle)),
                            (cx + outer * math.cos(angle), cy + outer * math.sin(angle)),
                        ]
                    )
                )
            for step in range(4):
                angle = math.pi * step / 2.0 + math.pi / 4.0
                strokes.append(
                    LineString(
                        [
                            (cx + inner * math.cos(angle), cy + inner * math.sin(angle)),
                            (
                                cx + 0.55 * outer * math.cos(angle),
                                cy + 0.55 * outer * math.sin(angle),
                            ),
                        ]
                    )
                )
    return strokes


def apply_points(
    lines_by_pen: list[list[LineString]],
    key_lines: list[LineString],
    image: Image.Image,
    settings: PointSettings,
    pens: Sequence[Pen],
    pixels_per_mm: float,
) -> tuple[list[list[LineString]], list[LineString], list[BrightPoint]]:
    """Detect points, clean their paper discs and add marks to the chosen pen."""
    points = detect_points(image, settings, pixels_per_mm)
    if not points:
        return lines_by_pen, key_lines, []
    cleaned = [clip_around_points(lines, points, pixels_per_mm) for lines in lines_by_pen]
    cleaned_key = clip_around_points(key_lines, points, pixels_per_mm)
    marks = point_marks(points, settings, pixels_per_mm)
    if marks:
        pen_index = closest_pen_index(points, pens)
        cleaned[pen_index] = [*cleaned[pen_index], *marks]
    return cleaned, cleaned_key, points


__all__ = [
    "BrightPoint",
    "PointSettings",
    "apply_points",
    "clip_around_points",
    "closest_pen_index",
    "detect_points",
    "parse_points_spec",
    "point_marks",
]
