"""Flow Hatch PFM: curved cross-hatching that follows the image's own directions.

Hand-drawn hatching bends with the form. This PFM reads a direction per pixel
from the image's structure tensor (strokes run along edges and shading
contours, see :mod:`penpath.core.drawing.flow_field`), fills flat areas from the
clear directions around them, and traces evenly spaced curved lines
(streamlines) along that field.

Tone comes from line density and crossing families, worked out from the pen
width ``w``: one family of lines ``s`` apart covers ``w / s`` of the paper, and
``m`` crossing families cover ``1 - (1 - w / s) ** m``. For each pixel the
smallest number of families that can reach its darkness at the densest
``spacing`` is used, and the spacing of those families is set so the coverage
matches the darkness. Family ``k`` therefore turns on once ``k - 1`` families
at the densest spacing are no longer dark enough. Family directions are the
field direction plus ``family_angles``; tones too light for one family at
``max_spacing`` stay paper.

Lengths are in millimetres on paper; the caller passes the working-image scale.
"""

from __future__ import annotations

import math
import random
from dataclasses import replace
from typing import TYPE_CHECKING, cast

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, Field, field_validator, model_validator
from shapely import LineString
from skimage.filters import gaussian

from penpath.core.cancel import check_cancelled
from penpath.core.drawing.common import check_scale, darkness_map
from penpath.core.drawing.flow_field import (
    OrientationField,
    StreamlineSettings,
    orientation_field,
    trace_streamlines,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from PIL import Image

_MIN_TONE = 0.06
"""Darkness ``1 - L/255`` below which the paper stays blank."""

PALETTE_ANGLE_STEP_DEG = 30.0
"""Degrees added to ``default_angle`` for each successive palette pen."""


class FlowHatchSettings(BaseModel):
    """Settings for the Flow Hatch PFM (curved cross-hatching along the image).

    All lengths are in millimetres on paper. The image scale and pen width are
    passed to :func:`flow_hatch_strokes`.

    Parameters
    ----------
    spacing : float
        Densest distance between lines of one family, in millimetres
        (greater than 0, never below the pen width). Default 0.8.
    max_spacing : float
        Widest distance between lines of one family, in millimetres; tones too
        light to be drawn at this spacing stay paper. Default 1.5 (darkness
        below ``pen_width / 1.5`` stays paper, which keeps light areas calm).
    family_angles : tuple[float, ...]
        Direction of each family relative to the field, in degrees within
        [-360, 360]; 1 to 4 families, used from light to dark. Default
        ``(0, 90, 45)``: lines along the form, crossing lines, then a
        diagonal family for the deepest shadows.
    tone_gamma : float
        Tone curve exponent (greater than 0) applied to darkness before
        choosing spacing: below 1 darkens mid-tones, above 1 lightens them.
        Default 1.0.
    tone_blur : float
        Gaussian blur of the tone in millimetres before choosing spacing
        (0 - 10). Default 0.5.
    direction_blur : float
        Smoothing of the direction field in millimetres (greater than 0);
        larger values follow only the big shapes. Default 1.5.
    fill : float
        Reach in millimetres over which clear directions are carried into flat
        areas (0 - 100); 0 turns the fill off and flat areas use
        ``default_angle``. Default 6.0.
    default_angle : float
        Direction in degrees for areas with no clear direction nearby
        (-360 - 360). Default 45.0.
    test_ratio : float
        A line stops when it comes closer than this fraction of the local
        spacing to another line of its family (0.2 - 1). Higher values stop
        converging lines sooner, so busy areas don't over-ink. Default 0.75.
    step : float
        Tracing step in millimetres (greater than 0). Default 0.25.
    max_turn : float
        Largest direction change per millimetre, in degrees (1 - 180); lines
        stop at sharper bends. Default 60.0.
    min_length : float
        Shortest line kept, in millimetres (>= 0). Default 1.5.
    max_length : float
        Longest line in millimetres; 0 means no limit (>= 0). Default 0.
    link_ends : bool
        Chain the lines of a family into longer strokes where the pen-up
        move between two line ends is short (``link_distance``) and lies
        entirely where a later, darker family will hatch over it, so the
        connector is hidden. Fewer pen lifts. Default True.
    link_distance : float
        Longest connector in millimetres for ``link_ends`` (>= 0). Default 2.0.
    seed : int | None
        Seed for the order in which fallback seeds are tried. Equal seeds give
        equal strokes; ``None`` is 0.
    """

    spacing: float = Field(default=0.8, gt=0.0)
    max_spacing: float = Field(default=1.5, gt=0.0)
    family_angles: tuple[float, ...] = (0.0, 90.0, 45.0)
    tone_gamma: float = Field(default=1.0, gt=0.0)
    tone_blur: float = Field(default=0.5, ge=0.0, le=10.0)
    direction_blur: float = Field(default=1.5, gt=0.0)
    fill: float = Field(default=6.0, ge=0.0, le=100.0)
    default_angle: float = Field(default=45.0, ge=-360.0, le=360.0)
    test_ratio: float = Field(default=0.75, ge=0.2, le=1.0)
    step: float = Field(default=0.25, gt=0.0)
    max_turn: float = Field(default=60.0, ge=1.0, le=180.0)
    min_length: float = Field(default=1.5, ge=0.0)
    max_length: float = Field(default=0.0, ge=0.0)
    link_ends: bool = True
    link_distance: float = Field(default=2.0, ge=0.0)
    seed: int | None = None

    @field_validator("family_angles")
    @classmethod
    def _check_angles(cls, value: tuple[float, ...]) -> tuple[float, ...]:
        if not 1 <= len(value) <= 4:
            raise ValueError("family_angles needs 1 to 4 angles")
        if any(not -360.0 <= angle <= 360.0 for angle in value):
            raise ValueError("family_angles must be within [-360, 360] degrees")
        return value

    @model_validator(mode="after")
    def _check_spacing(self) -> FlowHatchSettings:
        if self.max_spacing < self.spacing:
            raise ValueError("max_spacing must be at least spacing")
        return self


def family_thresholds(families: int, spacing_mm: float, pen_width_mm: float) -> tuple[float, ...]:
    """Darkness at which each family turns on, for the densest spacing.

    Family 1 turns on at 0 (callers add ``min_tone`` and the ``max_spacing``
    floor); family ``k`` at the coverage of ``k - 1`` crossing families at
    ``spacing_mm``: ``1 - (1 - w / s) ** (k - 1)``.

    Parameters
    ----------
    families : int
        Number of families (>= 1).
    spacing_mm : float
        Densest spacing, at least the pen width.
    pen_width_mm : float
        Pen width (> 0).

    Returns
    -------
    tuple[float, ...]
        One darkness value per family, increasing, the first one 0.
    """
    ratio = min(1.0, pen_width_mm / max(spacing_mm, pen_width_mm))
    return tuple(1.0 - (1.0 - ratio) ** k for k in range(families))


def family_spacing(
    darkness: NDArray[np.float64],
    families: int,
    spacing_mm: float,
    max_spacing_mm: float,
    pen_width_mm: float,
    min_tone: float,
) -> tuple[NDArray[np.int64], NDArray[np.float64]]:
    """How many families each pixel uses and at what spacing.

    Parameters
    ----------
    darkness : numpy.ndarray
        Darkness 0 - 1 (target ink coverage).
    families : int
        Number of available families.
    spacing_mm, max_spacing_mm : float
        Densest and widest spacing in millimetres (``spacing_mm`` is raised to
        the pen width).
    pen_width_mm : float
        Pen width in millimetres.
    min_tone : float
        Darkness below which nothing is drawn.

    Returns
    -------
    tuple of numpy.ndarray
        ``(count, spacing)``: active family count per pixel (0 = paper) and
        the spacing in millimetres those families use (0 where paper).
    """
    dense = max(spacing_mm, pen_width_mm)
    widest = max(max_spacing_mm, dense)
    starts = family_thresholds(families, dense, pen_width_mm)
    count = np.zeros(darkness.shape, dtype=np.int64)
    for start in starts:
        count += (darkness > start).astype(np.int64)
    lightest = max(min_tone, pen_width_mm / widest)
    count[darkness < lightest] = 0
    safe_count = np.maximum(count, 1).astype(np.float64)
    tone = np.clip(darkness, 1e-6, 1.0 - 1e-9)
    per_family = 1.0 - (1.0 - tone) ** (1.0 / safe_count)
    spacing = np.clip(pen_width_mm / np.maximum(per_family, 1e-9), dense, widest)
    spacing = np.where(count > 0, spacing, 0.0)
    return count, spacing


def _hidden(
    a: tuple[float, float], b: tuple[float, float], count: NDArray[np.int64], needed: int
) -> bool:
    """Return True when every point of segment ``a``-``b`` has ``needed`` families."""
    height, width = count.shape
    steps = max(1, math.ceil(math.hypot(b[0] - a[0], b[1] - a[1])))
    for k in range(steps + 1):
        f = k / steps
        col = min(width - 1, max(0, round(a[0] + f * (b[0] - a[0]))))
        row = min(height - 1, max(0, round(a[1] + f * (b[1] - a[1]))))
        if count[row, col] < needed:
            return False
    return True


def link_lines(
    lines: list[NDArray[np.float64]],
    count: NDArray[np.int64],
    needed: int,
    max_gap_px: float,
) -> list[NDArray[np.float64]]:
    """Chain lines whose ends are close, through areas with enough families.

    Greedy: from the current chain end, the nearest free line end (either
    end, the line is reversed if needed) within ``max_gap_px`` is appended
    when the straight connector stays where at least ``needed`` families
    are drawn (so later families cover it).

    Parameters
    ----------
    lines : list[numpy.ndarray]
        ``(n, 2)`` point arrays, ``(x, y)`` pixel coordinates.
    count : numpy.ndarray
        Families drawn at each pixel.
    needed : int
        Families required under a connector.
    max_gap_px : float
        Longest connector in pixels.

    Returns
    -------
    list[numpy.ndarray]
        The chained lines (fewer or equal in number).
    """
    if len(lines) < 2 or max_gap_px <= 0.0:
        return lines
    from scipy.spatial import cKDTree  # type: ignore[import-untyped]

    ends = np.array([[line[0], line[-1]] for line in lines]).reshape(-1, 2)
    tree = cKDTree(ends)
    used = np.zeros(len(lines), dtype=bool)
    chains: list[NDArray[np.float64]] = []
    for first in range(len(lines)):
        if used[first]:
            continue
        used[first] = True
        parts = [lines[first]]
        tail = (float(lines[first][-1, 0]), float(lines[first][-1, 1]))
        while True:
            found = False
            for gap, slot in zip(*tree.query(tail, k=min(8, len(ends))), strict=True):
                if not math.isfinite(gap) or gap > max_gap_px:
                    break
                other = int(slot) // 2
                if used[other]:
                    continue
                at_end = int(slot) % 2 == 1
                head = (float(ends[slot, 0]), float(ends[slot, 1]))
                if not _hidden(tail, head, count, needed):
                    continue
                piece = lines[other][::-1] if at_end else lines[other]
                parts.append(piece)
                used[other] = True
                tail = (float(piece[-1, 0]), float(piece[-1, 1]))
                found = True
                break
            if not found:
                break
        chains.append(np.vstack(parts))
    return chains


def with_angle_offset(settings: FlowHatchSettings, degrees: float) -> FlowHatchSettings:
    """Copy of ``settings`` with ``default_angle`` turned by ``degrees``.

    Flow-following families keep their direction relative to the image; only
    the fallback direction for flat areas turns, so palette layers differ where
    the image gives no direction.
    """
    angle = (settings.default_angle + degrees) % 360.0
    return settings.model_copy(update={"default_angle": angle})


def trace_families(
    field: OrientationField,
    count: NDArray[np.int64],
    spacing_px: NDArray[np.float64],
    family_angles: Sequence[float],
    streamline: StreamlineSettings,
    *,
    rng: random.Random,
    link_distance_px: float | None,
    shape_lines: Callable[[list[NDArray[np.float64]]], list[NDArray[np.float64]]] | None = None,
) -> list[LineString]:
    """Trace one family of streamlines per angle and return them as strokes.

    Family ``k`` covers the pixels where ``count > k``, at that pixel's
    spacing, turned ``family_angles[k]`` degrees from the field direction.

    Parameters
    ----------
    field : OrientationField
        Direction field the lines follow.
    count : NDArray[np.int64]
        Number of families each pixel gets (from :func:`family_spacing`).
    spacing_px : NDArray[np.float64]
        Line spacing per pixel, in working pixels.
    family_angles : Sequence[float]
        Degrees added to the field direction, one per family, light to dark.
    streamline : StreamlineSettings
        Tracing parameters; ``angle_offset`` is set per family.
    rng : random.Random
        Breaks ties in the seed order, so the result is reproducible.
    link_distance_px : float or None
        Join line ends up to this far apart (the last family only half as
        far); None leaves lines unlinked.
    shape_lines : callable, optional
        Applied to each family's traced lines before linking.

    Returns
    -------
    list[LineString]
        Simplified strokes, family by family, light to dark.
    """
    families = len(family_angles)
    strokes: list[LineString] = []
    for index, angle in enumerate(family_angles):
        check_cancelled()
        family_px = np.where(count > index, spacing_px, 0.0)
        active = np.flatnonzero(family_px.ravel() > 0.0)
        if active.size == 0:
            continue
        # Fallback seeds: densest areas first, ties in a seeded random order.
        keys = [(float(family_px.flat[i]), rng.random()) for i in active.tolist()]
        order = np.asarray(
            [i for _, i in sorted(zip(keys, active.tolist(), strict=True))], dtype=np.int64
        )
        lines = trace_streamlines(
            field,
            family_px,
            replace(streamline, angle_offset=math.radians(angle)),
            seed_order=order,
        )
        if shape_lines is not None:
            lines = shape_lines(lines)
        if link_distance_px is not None:
            # Connectors must lie under a later family; the last family links
            # only short gaps inside its own (darkest) area.
            last = index + 1 >= families
            lines = link_lines(
                lines,
                count,
                families if last else index + 2,
                link_distance_px * (0.5 if last else 1.0),
            )
        for line in lines:
            stroke = cast(LineString, LineString(line).simplify(0.2))
            if stroke.length > 0.0:
                strokes.append(stroke)
    return strokes


def flow_hatch_strokes(
    image: Image.Image,
    settings: FlowHatchSettings,
    pixels_per_mm: float,
    pen_width_mm: float,
) -> list[LineString]:
    """Draw curved hatch families that follow the image's directions.

    Parameters
    ----------
    image : PIL.Image.Image
        Input image (any mode, converted to greyscale).
    settings : FlowHatchSettings
        Algorithm configuration, in millimetres on paper.
    pixels_per_mm : float
        Working-image pixels per paper millimetre. Must be positive.
    pen_width_mm : float
        Pen tip width in millimetres. Must be positive.

    Returns
    -------
    list[LineString]
        Strokes in image pixel coordinates (origin top-left), inside the
        image, family by family from light to dark.

    Raises
    ------
    ValueError
        If ``pixels_per_mm`` or ``pen_width_mm`` is not a positive number.
    """
    check_scale(pixels_per_mm, pen_width_mm)
    darkness = darkness_map(image)
    height, width = darkness.shape
    if height < 2 or width < 2 or float(darkness.max()) <= _MIN_TONE:
        return []

    tone = darkness
    if settings.tone_blur > 0.0:
        blurred = gaussian(tone, sigma=settings.tone_blur * pixels_per_mm, preserve_range=True)  # type: ignore[no-untyped-call]
        tone = np.asarray(blurred, dtype=np.float64)
    if not math.isclose(settings.tone_gamma, 1.0):
        tone = np.clip(tone, 0.0, 1.0) ** settings.tone_gamma
    families = len(settings.family_angles)
    count, spacing_mm = family_spacing(
        tone,
        families,
        settings.spacing,
        settings.max_spacing,
        pen_width_mm,
        _MIN_TONE,
    )
    if not (count > 0).any():
        return []

    field = orientation_field(
        darkness,
        max(0.5, settings.direction_blur * pixels_per_mm),
        fill_sigma_px=settings.fill * pixels_per_mm if settings.fill > 0.0 else None,
        default_angle=math.radians(settings.default_angle),
    )

    def draw(min_length_mm: float) -> list[LineString]:
        return trace_families(
            field,
            count,
            spacing_mm * pixels_per_mm,
            settings.family_angles,
            StreamlineSettings(
                step_px=max(0.1, settings.step * pixels_per_mm),
                test_ratio=settings.test_ratio,
                max_turn=math.radians(min(179.0, settings.max_turn * settings.step)),
                min_length_px=min_length_mm * pixels_per_mm,
                max_length_px=settings.max_length * pixels_per_mm,
            ),
            rng=random.Random(settings.seed if settings.seed is not None else 0),
            link_distance_px=settings.link_distance * pixels_per_mm if settings.link_ends else None,
        )

    strokes = draw(settings.min_length)
    if strokes:
        return strokes
    # A sparse palette channel can be a field of small specks: its long-line
    # pass finds nothing, but the layer should still leave marks. Retry only
    # when there is ink, with the same parameters but a shorter minimum.
    if float(darkness.max()) > _MIN_TONE and settings.min_length > 0.5:
        return draw(max(0.5, 0.4 * settings.min_length))
    return strokes


__all__ = [
    "FlowHatchSettings",
    "family_spacing",
    "family_thresholds",
    "flow_hatch_strokes",
    "link_lines",
    "trace_families",
    "with_angle_offset",
]
