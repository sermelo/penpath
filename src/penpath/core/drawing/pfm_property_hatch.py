"""Property Hatch PFM: hatch strokes from per-pixel target properties.

The "Learning Hatching" approach separates *what* to draw from *how* to draw
it: every pixel gets a hatching level (how many crossing families), a stroke
direction, a spacing, a length and an intensity, and strokes are then placed
to hit those targets. This PFM is the 2D, photo-only half of that idea. It
builds the property maps from the photo's tone and an optional depth map, and
uses the existing streamline tracer to lay down the strokes.

Depth is used in three ways, none of which need a 3D mesh:

* the near subject gets darker and the far background is faded out;
* a band around depth jumps (silhouettes) stops strokes, leaving the edge to
  a contour layer;
* the tangent of the smoothed depth slope is a second direction candidate in
  flat areas, where the photo's structure tensor has no clear direction.

Stroke lengths follow the local detail: long, calm strokes in flat areas and
short ones at edges and depth boundaries. All lengths are in millimetres on
paper; the caller passes the working-image scale.
"""

from __future__ import annotations

import math
import random
from typing import TYPE_CHECKING, cast

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, Field, model_validator
from scipy import ndimage  # type: ignore[import-untyped]
from shapely import LineString
from skimage.filters import gaussian

from penpath.core.drawing.flow_field import (
    OrientationField,
    StreamlineSettings,
    orientation_field,
    trace_streamlines,
)
from penpath.core.drawing.pfm_flow_hatch import family_spacing, link_lines
from penpath.core.image.depth import load_depth, subject_mask

if TYPE_CHECKING:
    from PIL import Image


class PropertyHatchSettings(BaseModel):
    """Settings for the Property Hatch PFM.

    Parameters
    ----------
    spacing : float
        Densest distance between lines of one family, in millimetres
        (greater than 0, never below the pen width). Default 0.8.
    max_spacing : float
        Widest distance between lines of one family; tones lighter than one
        line at this spacing stay paper. Default 2.0.
    family_angles : tuple[float, ...]
        Hatching directions relative to the property direction, in degrees;
        1 to 4 families, used from light to dark. Default ``(0, 60, 120)``.
    min_tone : float
        Darkness below which nothing is drawn (0 - 1). Default 0.06.
    tone_blur : float
        Gaussian blur of the tone map in millimetres (0 - 10). Default 0.7.
    tone_gamma : float
        Exponent on target darkness before choosing spacing (> 0); below 1
        darkens mid tones. Default 1.0.
    depth : str
        Depth map of the same photo (near = white). Empty means no depth:
        tone and image directions only. Default "".
    depth_boost : float
        How much near depth darkens the target tone (0 - 1). Default 0.25.
    background_tone : float
        Fraction of the photo tone kept in the far background (0 - 1); 0
        leaves it as paper. Default 0.15.
    edge_width : float
        Width in millimetres of the no-hatch band around depth jumps
        (>= 0). Default 0.7.
    edge_strength : float
        Normalised depth-gradient magnitude counted as a depth jump
        (> 0). Default 0.06.
    depth_direction : float
        How much the depth-slope tangent replaces the image direction where
        the image has no clear direction (0 - 1). Default 0.6.
    direction_blur : float
        Structure-tensor smoothing in millimetres (> 0). Default 1.5.
    coherence_min : float
        Image coherence from which the photo's own direction is trusted
        (0 - 1). Default 0.25.
    fill : float
        Reach in millimetres over which clear directions enter flat areas
        (0 - 100); 0 turns the fill off. Default 6.0.
    default_angle : float
        Direction where neither the image nor the depth gives one, in degrees
        (-360 - 360). Default 45.0.
    short_length : float
        Stroke length in busy areas, in millimetres (> 0). Default 10.0.
    long_length : float
        Stroke length in flat areas, in millimetres (> 0). Default 60.0.
    min_length : float
        Shortest stroke kept, in millimetres (>= 0). Default 1.5.
    test_ratio : float
        Line separation test (0.2 - 1). Default 0.75.
    step : float
        Tracing step in millimetres (> 0). Default 0.25.
    max_turn : float
        Largest direction change per millimetre in degrees (1 - 180).
        Default 60.0.
    link_ends : bool
        Chain nearby line ends through areas that a later family covers
        anyway. Default True.
    link_distance : float
        Longest connector for ``link_ends``, in millimetres (>= 0). Default 2.0.
    seed : int | None
        Seed for the fallback seeds; ``None`` is 0. Default None.
    """

    spacing: float = Field(default=0.8, gt=0.0)
    max_spacing: float = Field(default=2.0, gt=0.0)
    family_angles: tuple[float, ...] = (0.0, 60.0, 120.0)
    min_tone: float = Field(default=0.06, ge=0.0, le=1.0)
    tone_blur: float = Field(default=0.7, ge=0.0, le=10.0)
    tone_gamma: float = Field(default=1.0, gt=0.0)
    depth: str = ""
    depth_boost: float = Field(default=0.25, ge=0.0, le=1.0)
    background_tone: float = Field(default=0.15, ge=0.0, le=1.0)
    edge_width: float = Field(default=0.7, ge=0.0)
    edge_strength: float = Field(default=0.06, gt=0.0)
    depth_direction: float = Field(default=0.6, ge=0.0, le=1.0)
    direction_blur: float = Field(default=1.5, gt=0.0)
    coherence_min: float = Field(default=0.25, ge=0.0, le=1.0)
    fill: float = Field(default=6.0, ge=0.0, le=100.0)
    default_angle: float = Field(default=45.0, ge=-360.0, le=360.0)
    short_length: float = Field(default=10.0, gt=0.0)
    long_length: float = Field(default=60.0, gt=0.0)
    min_length: float = Field(default=1.5, ge=0.0)
    test_ratio: float = Field(default=0.75, ge=0.2, le=1.0)
    step: float = Field(default=0.25, gt=0.0)
    max_turn: float = Field(default=60.0, ge=1.0, le=180.0)
    link_ends: bool = True
    link_distance: float = Field(default=2.0, ge=0.0)
    seed: int | None = None

    @model_validator(mode="after")
    def _check_settings(self) -> PropertyHatchSettings:
        if self.max_spacing < self.spacing:
            raise ValueError("max_spacing must be at least spacing")
        if not 1 <= len(self.family_angles) <= 4:
            raise ValueError("family_angles needs 1 to 4 angles")
        if any(not -360.0 <= a <= 360.0 for a in self.family_angles):
            raise ValueError("family_angles must be within [-360, 360] degrees")
        if self.long_length < self.short_length:
            raise ValueError("long_length must be at least short_length")
        return self


def _blur(values: NDArray[np.float64], sigma_px: float) -> NDArray[np.float64]:
    result = gaussian(values, sigma=sigma_px, preserve_range=True)  # type: ignore[no-untyped-call]
    return np.asarray(result, dtype=np.float64)


def depth_properties(
    depth: NDArray[np.float64], settings: PropertyHatchSettings, pixels_per_mm: float
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """Turn a depth map into tone gain, an edge band and a direction field.

    Returns
    -------
    tuple of numpy.ndarray
        ``(near, edge_fade, tangent_angle)``. ``near`` is the soft subject mask;
        ``edge_fade`` is 0 at a depth jump and 1 away from it; ``tangent_angle``
        runs along lines of equal depth, in radians in ``[0, pi)``.
    """
    near = subject_mask(depth)
    smooth = _blur(depth, max(1.0, settings.direction_blur * pixels_per_mm))
    grad_y, grad_x = np.gradient(smooth)
    magnitude = np.hypot(grad_x, grad_y)
    strong = magnitude >= settings.edge_strength
    distance = ndimage.distance_transform_edt(~strong)
    width_px = max(settings.edge_width * pixels_per_mm, 1.0)
    # No seeds at all inside the band; outside it the spacing ramps back up so
    # the edge does not turn into a hard rectangular cut-out.
    edge_fade = np.clip((distance - width_px) / (0.25 * width_px), 0.0, 1.0)
    tx, ty = -grad_y, grad_x
    tangent = np.mod(np.arctan2(ty, tx), math.pi)
    return near, edge_fade, tangent


def property_direction(
    image_field: OrientationField,
    tangent: NDArray[np.float64],
    amount: NDArray[np.float64],
    default_angle: float,
) -> OrientationField:
    """Blend two direction fields by confidence, using doubled angles."""
    height, width = image_field.angle.shape
    if float(amount.max()) <= 0.0:
        return image_field
    c = (1.0 - amount) * np.cos(2.0 * image_field.angle) + amount * np.cos(2.0 * tangent)
    s = (1.0 - amount) * np.sin(2.0 * image_field.angle) + amount * np.sin(2.0 * tangent)
    weak = np.hypot(c, s) < 1e-9
    if weak.any():
        c = np.where(weak, math.cos(2.0 * default_angle), c)
        s = np.where(weak, math.sin(2.0 * default_angle), s)
    angle = np.mod(0.5 * np.arctan2(s, c), math.pi)
    if angle.shape != (height, width):  # pragma: no cover - defensive
        raise ValueError("direction fields must match in shape")
    return OrientationField(
        angle=angle, coherence=image_field.coherence, confidence=image_field.confidence
    )


def with_angle_offset(settings: PropertyHatchSettings, degrees: float) -> PropertyHatchSettings:
    """Copy of ``settings`` with every hatch direction turned by ``degrees``.

    Palette layers use this so their strokes do not sit exactly on top of one
    another; both the family angles and the fallback direction turn.
    """
    return settings.model_copy(
        update={
            "family_angles": tuple((a + degrees) % 360.0 for a in settings.family_angles),
            "default_angle": (settings.default_angle + degrees) % 360.0,
        }
    )


def _clip_by_length(
    lines: list[NDArray[np.float64]], lengths_px: NDArray[np.float64], min_length_px: float
) -> list[NDArray[np.float64]]:
    """Split traced lines where they exceed the local length target."""
    pieces: list[NDArray[np.float64]] = []
    height, width = lengths_px.shape
    for line in lines:
        start = 0
        travelled = 0.0
        for index in range(1, len(line)):
            ax, ay = line[index - 1]
            bx, by = line[index]
            travelled += math.hypot(float(bx - ax), float(by - ay))
            col = min(width - 1, max(0, int(bx + 0.5)))
            row = min(height - 1, max(0, int(by + 0.5)))
            limit = max(float(lengths_px[row, col]), min_length_px)
            if travelled >= limit and index - start > 1:
                piece = line[start : index + 1]
                if float(np.hypot(*np.diff(piece, axis=0).T).sum()) >= min_length_px:
                    pieces.append(piece)
                start = index
                travelled = 0.0
        tail = line[start:]
        if len(tail) > 1 and float(np.hypot(*np.diff(tail, axis=0).T).sum()) >= min_length_px:
            pieces.append(tail)
    return pieces


def property_hatch_strokes(
    image: Image.Image,
    settings: PropertyHatchSettings,
    pixels_per_mm: float,
    pen_width_mm: float,
) -> list[LineString]:
    """Draw hatch strokes whose density, direction and length follow properties.

    Parameters
    ----------
    image : PIL.Image.Image
        Input photo (any mode, converted to greyscale).
    settings : PropertyHatchSettings
        Algorithm configuration, in millimetres on paper.
    pixels_per_mm : float
        Working-image pixels per paper millimetre. Must be positive.
    pen_width_mm : float
        Pen tip width in millimetres. Must be positive.

    Returns
    -------
    list[LineString]
        Strokes in image pixel coordinates, family by family, light to dark.
    """
    if not math.isfinite(pixels_per_mm) or pixels_per_mm <= 0.0:
        raise ValueError("pixels_per_mm must be a positive number")
    if not math.isfinite(pen_width_mm) or pen_width_mm <= 0.0:
        raise ValueError("pen_width_mm must be a positive number")
    gray = image.convert("L") if image.mode != "L" else image
    darkness = 1.0 - np.asarray(gray, dtype=np.float64) / 255.0
    height, width = darkness.shape
    if height < 2 or width < 2 or float(darkness.max()) <= settings.min_tone:
        return []

    tone = (
        _blur(darkness, settings.tone_blur * pixels_per_mm)
        if settings.tone_blur > 0.0
        else darkness
    )
    tangent = np.zeros_like(tone)
    near = np.ones_like(tone)
    edge_fade = np.ones_like(tone)
    if settings.depth:
        depth = load_depth(settings.depth, image.size)
        near, edge_fade, tangent = depth_properties(depth, settings, pixels_per_mm)
        tone = tone * (1.0 + settings.depth_boost * depth)
        tone = tone * (settings.background_tone + (1.0 - settings.background_tone) * near)
    tone = np.clip(tone, 0.0, 1.0)
    if not math.isclose(settings.tone_gamma, 1.0):
        tone = tone**settings.tone_gamma

    families = len(settings.family_angles)
    count, spacing_mm = family_spacing(
        tone,
        families,
        settings.spacing,
        settings.max_spacing,
        pen_width_mm,
        settings.min_tone,
    )
    if not (count > 0).any():
        return []
    spacing_px = spacing_mm * pixels_per_mm * edge_fade

    field = orientation_field(
        darkness,
        max(0.5, settings.direction_blur * pixels_per_mm),
        fill_sigma_px=settings.fill * pixels_per_mm if settings.fill > 0.0 else None,
        coherence_min=settings.coherence_min,
        default_angle=math.radians(settings.default_angle),
    )
    if settings.depth and settings.depth_direction > 0.0:
        weak = 1.0 - np.clip(field.confidence, 0.0, 1.0)
        amount = settings.depth_direction * weak * near * edge_fade
        field = property_direction(field, tangent, amount, math.radians(settings.default_angle))

    # Length property: calm in flat areas, short where the image or depth is busy.
    busy = np.clip(field.coherence * (0.5 + 0.5 * tone) + (1.0 - edge_fade) * 0.5, 0.0, 1.0)
    lengths_px = (
        settings.long_length * (1.0 - busy) + settings.short_length * busy
    ) * pixels_per_mm
    min_length_px = settings.min_length * pixels_per_mm
    step_px = max(0.1, settings.step * pixels_per_mm)
    rng = random.Random(settings.seed if settings.seed is not None else 0)
    strokes: list[LineString] = []
    for index, angle in enumerate(settings.family_angles):
        family_px = np.where(count > index, spacing_px, 0.0)
        active = np.flatnonzero(family_px.ravel() > 0.0)
        if active.size == 0:
            continue
        keys = [(float(family_px.flat[i]), rng.random()) for i in active.tolist()]
        order = np.asarray(
            [i for _, i in sorted(zip(keys, active.tolist(), strict=True))], dtype=np.int64
        )
        lines = trace_streamlines(
            field,
            family_px,
            StreamlineSettings(
                step_px=step_px,
                test_ratio=settings.test_ratio,
                max_turn=math.radians(min(179.0, settings.max_turn * settings.step)),
                min_length_px=min_length_px,
                angle_offset=math.radians(angle),
            ),
            seed_order=order,
        )
        lines = _clip_by_length(lines, lengths_px, min_length_px)
        if settings.link_ends:
            last = index + 1 >= families
            lines = link_lines(
                lines,
                count,
                families if last else index + 2,
                settings.link_distance * pixels_per_mm * (0.5 if last else 1.0),
            )
        for line in lines:
            stroke = cast(LineString, LineString(line).simplify(0.2))
            if stroke.length > 0.0:
                strokes.append(stroke)
    return strokes


__all__ = [
    "PropertyHatchSettings",
    "depth_properties",
    "property_direction",
    "property_hatch_strokes",
    "with_angle_offset",
]
