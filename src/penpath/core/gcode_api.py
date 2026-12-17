"""Public orchestration for turning a reviewed SVG or Drawing into G-code.

:func:`gcode` holds the work the ``penpath gcode`` CLI command used to do:
load and validate a machine profile, read the drawing's pen layers, place
and fit the page, emit the G-code and compute the summary cost and time.
The emitter, the profile format and the CLI output are unchanged.
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypeAlias, cast

from penpath.core.convert import Drawing
from penpath.core.output.gcode import (
    DEFAULT_FRAME_MARGIN_MM,
    FitResult,
    FrameSpec,
    GcodeError,
    GcodeLayer,
    PagePlacement,
    PlacementName,
    PointOutsideBedError,
    build_gcode,
    drawing_bounds_pen,
    fit_layers_to_drawable,
    place_page,
    usable_area,
)
from penpath.core.profiles import (
    MachineProfile,
    ProfileError,
    ProfileFileError,
    list_profiles,
    load_profile,
    with_margin_mm,
)
from penpath.core.simulation import (
    LayerMetrics,
    PenStroke,
    compute_machine_cost,
    insert_pen_up_moves,
)
from penpath.core.svg_parse import get_svg_paper_size, parse_svg_layers, parse_svg_strokes

Coordinate: TypeAlias = tuple[float, float]
Bounds: TypeAlias = tuple[Coordinate, Coordinate]

FRAME_SUMMARY_COLOR: str = "#000000"
FRAME_SUMMARY_WIDTH_MM: float = 0.3


class GcodeInputError(GcodeError):
    """Raised when the source drawing cannot be read as pen strokes."""


class GcodePlacementError(GcodeError):
    """Raised when an explicit page placement or origin cannot be used."""


class GcodeOriginOutsideError(PointOutsideBedError):
    """A no-fit page origin already outside the usable area.

    Its message carries a fix hint, so the CLI must not append another one.
    """


class GcodeOutputError(GcodeError):
    """Raised when the generated G-code cannot be written to ``output``."""

    def __init__(self, message: str, result: GcodeResult | None = None) -> None:
        super().__init__(message)
        self.result = result


@dataclass(frozen=True, slots=True)
class GcodeResult:
    """G-code text and the summary of the geometry that produced it.

    The summary describes the emitted, fitted geometry rather than the input
    drawing, so its cost and time match the text. The placement and fit fields
    carry what the CLI needs to report a shifted page or a scaled drawing.

    Attributes
    ----------
    text : str
        Complete G-code document, with LF line endings and a trailing newline.
    profile_name : str
        Name of the validated machine profile used for emission.
    bed_size_mm : tuple[float, float]
        Profile bed width and height, for the CLI's page placement line.
    placement : PagePlacement
        Effective page placement, including the final pen-space origin.
    layers : int
        Number of used pen layers the G-code contains.
    machine_cost : LayerMetrics
        Total drawing length, pen-up travel, lifts, short segments and strokes.
    estimated_seconds : float
        Plot time estimated from the profile's draw, travel and Z feeds.
    page_bounds_pen : Bounds
        Pen-space bounds of the emitted drawing strokes, excluding the frame.
    shifted : bool
        Whether placement moved the requested origin into the usable area.
    requested_origin_mm : Coordinate
        Page origin requested before shifting, in pen-space millimetres.
    usable_area : Bounds
        Profile's usable area used for the shift warning and fitting.
    fit_result : FitResult | None
        Fit transform and overshoot when fitting ran, else ``None``.
    frame_requested : bool
        Whether a frame was asked for, so warnings can name it.
    output_path : Path | None
        File the text was written to, or ``None`` when nothing was written.
    """

    text: str
    profile_name: str
    bed_size_mm: tuple[float, float]
    placement: PagePlacement
    layers: int
    machine_cost: LayerMetrics
    estimated_seconds: float
    page_bounds_pen: Bounds
    shifted: bool
    requested_origin_mm: Coordinate
    usable_area: Bounds
    fit_result: FitResult | None
    frame_requested: bool
    output_path: Path | None


def estimate_plot_seconds(
    profile: MachineProfile,
    total: LayerMetrics,
    layers: Sequence[GcodeLayer] = (),
) -> float:
    """Estimate plot time from the profile's draw, travel and Z feeds.

    Z travel is one down and one up per stroke plus a final lift, over the
    distance between ``z_up`` and ``z_down``. A command-driven (servo) lift
    or a laser adds no time, since its duration is not known.

    Parameters
    ----------
    profile : MachineProfile
        Validated machine profile supplying the three feed rates.
    total : LayerMetrics
        Machine cost totals of the emitted strokes.
    layers : Sequence[GcodeLayer]
        The emitted layers. With a laser profile whose ``laser.pens`` set their
        own ``draw_mm_s``, those layers are timed at their own speed; the rest
        of the drawn length at ``feed.draw_mm_s``.

    Returns
    -------
    float
        Estimated plot time in seconds.
    """
    drawn_mm = float(total["drawing_length_mm"])
    draw_seconds = 0.0
    laser = profile.laser
    if laser is not None:
        for layer in layers:
            speed = laser.pen_draw_mm_s(layer.pen)
            if speed is not None:
                length = _drawn_length(layer)
                draw_seconds += length / speed
                drawn_mm -= length
    draw_seconds += max(0.0, drawn_mm) / profile.feed.draw_mm_s
    travel_seconds = float(total["pen_up_travel_mm"]) / profile.feed.travel_mm_s
    stroke_count = int(total["num_strokes"])
    z_moves = 2 * stroke_count + 1 if stroke_count else 0
    pen = profile.pen
    if pen.uses_commands or pen.z_up is None or pen.z_down is None:
        return draw_seconds + travel_seconds  # a servo lift's time is not known
    z_distance = z_moves * abs(pen.z_up - pen.z_down)
    z_seconds = z_distance / profile.feed.effective_z_mm_s
    return draw_seconds + travel_seconds + z_seconds


def _summary_stroke(points: Sequence[tuple[float, float]]) -> PenStroke:
    """Return emitted drawn points as one stroke for the summary's machine cost."""
    return PenStroke(
        [(point[0], point[1]) for point in points],
        FRAME_SUMMARY_WIDTH_MM,
        FRAME_SUMMARY_COLOR,
    )


def _summary_strokes(layers: Sequence[GcodeLayer]) -> list[PenStroke]:
    """Return the emitted layers' drawn polylines as summary strokes."""
    return [
        _summary_stroke(polyline)
        for layer in layers
        for polyline in layer.polylines
        if len(polyline) >= 2
    ]


def _drawn_length(layer: GcodeLayer) -> float:
    """Return the drawn length of one layer's polylines (two or more points), in mm."""
    return sum(
        math.dist(a, b)
        for polyline in layer.polylines
        if len(polyline) >= 2
        for a, b in pairwise(polyline)
    )


def _available_hint(profiles_path: Path | None) -> str:
    """Return the profile names for an actionable missing-profile error."""
    try:
        available = ", ".join(list_profiles(profiles_path))
    except ProfileError:
        return "Run 'penpath info profiles' to list the available profiles."
    return f"Available profiles: {available}"


def _load_svg(path: Path) -> tuple[list[GcodeLayer], tuple[float, float]]:
    """Return the SVG's pen layers and page size, with actionable read errors."""
    try:
        strokes = parse_svg_strokes(path)
    except (ET.ParseError, OSError, ValueError) as exc:
        raise GcodeInputError(f"Could not parse SVG: {exc}") from exc
    if not strokes:
        raise GcodeInputError(f"No pen strokes found in {path}")

    page_size = get_svg_paper_size(path)
    if page_size is None:
        raise GcodeInputError(
            f"Could not read the page size from {path}; set width and height in mm"
        )
    return parse_svg_layers(path), page_size


def _drawing_layers(drawing: Drawing) -> tuple[list[GcodeLayer], tuple[float, float]]:
    """Write a Drawing to a temporary SVG and read its layers and page size.

    The drawing's own geometry and paper go through the same direct SVG export
    and parser as a reviewed file, so the emitted G-code matches what the user
    would get by writing that drawing to an SVG first. vpype is deliberately
    not run here: the API works without it and never optimises silently.
    """
    with TemporaryDirectory(prefix="penpath-gcode-") as directory:
        temporary_svg = Path(directory) / "drawing.svg"
        drawing.to_svg(temporary_svg, use_vpype=False)
        return _load_svg(temporary_svg)


def gcode(
    drawing_or_svg: Drawing | str | Path,
    *,
    profile: str | None = None,
    output: str | Path | None = None,
    margin_mm: float | None = None,
    profiles_path: str | Path | None = None,
    place: str | None = None,
    at: tuple[float, float] | None = None,
    fit: bool = True,
    frame: bool = False,
    frame_margin_mm: float = DEFAULT_FRAME_MARGIN_MM,
    frame_pen: str | None = None,
    frame_pause: bool = False,
) -> GcodeResult:
    """Turn a reviewed SVG or a :class:`Drawing` into machine G-code.

    This is the library entry point behind ``penpath gcode``. The SVG (or the
    Drawing's SVG) supplies the pen layers and paper size; a machine profile
    supplies bed geometry, feeds, Z heights and pen-change steps. The page is
    placed as requested and fitted into the usable area by default. Text is
    always returned; a file is written only when ``output`` is given.

    Parameters
    ----------
    drawing_or_svg : Drawing | str | Path
        Drawing object or path to a reviewed SVG with millimetre page size.
    profile : str | None, optional
        Required machine profile name. ``None`` or an empty name is an error
        that lists the available profiles.
    output : str | Path | None, optional
        G-code path to write. ``None`` returns the text without writing a file.
    margin_mm : float | None, optional
        Override the profile's safety margin for this run, in millimetres.
    profiles_path : str | Path | None, optional
        User profiles YAML file. ``None`` uses the platform's user config location.
    place : str | None, optional
        Named placement: ``center``, ``front-right``, ``front-left``,
        ``back-right``, ``back-left`` or ``origin``. Mutually exclusive with
        ``at``. With neither, the profile's own placement applies.
    at : tuple[float, float] | None, optional
        Pen-space page lower-left corner, in millimetres. Mutually exclusive
        with ``place``.
    fit : bool, optional
        Fit a drawing outside the usable area, shifting or scaling it. With
        ``False``, an unreachable point raises :class:`PointOutsideBedError`.
    frame : bool, optional
        Plot a closed rectangle around the page before the first stroke.
    frame_margin_mm : float, optional
        Distance from the page edge to the frame, by default 2 mm.
    frame_pen : str | None, optional
        Pen name for the frame; ``None`` uses the first layer's pen.
    frame_pause : bool, optional
        Pause after the frame so the paper position can be checked.

    Returns
    -------
    GcodeResult
        The G-code text and the summary of the emitted geometry.

    Raises
    ------
    GcodeError
        No profile was named, or fitting and emission failed.
    GcodeInputError
        The drawing has no pen strokes or no readable page size.
    GcodePlacementError
        ``place`` and ``at`` conflict, or ``place`` is not a known name.
    GcodeOutputError
        The output file could not be written.
    ProfileError
        The profile name is unknown or its file is missing or invalid.
    PointOutsideBedError
        ``fit=False`` and a point is outside the machine's usable area.
    """
    profiles_file = Path(profiles_path) if profiles_path is not None else None
    if profile is None or not profile.strip():
        raise GcodeError(f"profile is required. {_available_hint(profiles_file)}")
    if profiles_file is not None and not profiles_file.is_file():
        raise ProfileFileError(
            f"Cannot read profile file {profiles_file}: no such file. "
            "Pass an existing YAML file to --profiles, or omit it to use the default."
        )
    machine = load_profile(profile, profiles_file)

    if margin_mm is not None:
        machine = with_margin_mm(machine, margin_mm)

    if isinstance(drawing_or_svg, Drawing):
        layers, page_size = _drawing_layers(drawing_or_svg)
    else:
        layers, page_size = _load_svg(Path(drawing_or_svg))

    frame_spec = (
        FrameSpec(margin_mm=frame_margin_mm, pen=frame_pen, pause=frame_pause) if frame else None
    )

    try:
        placement = place_page(
            machine,
            page_size,
            place=cast(PlacementName, place) if place is not None else None,
            at=at,
            fit=fit,
        )
    except PointOutsideBedError as exc:
        raise GcodeOriginOutsideError(str(exc)) from exc
    except GcodeError as exc:
        raise GcodePlacementError(str(exc)) from exc

    fit_result: FitResult | None = None
    if fit:
        fit_result = fit_layers_to_drawable(
            layers, machine, page_size, placement=placement, frame=frame_spec
        )
        emit_layers = fit_result.layers
        emit_frame = fit_result.frame
    else:
        emit_layers = layers
        emit_frame = frame_spec

    text = build_gcode(emit_layers, machine, page_size, placement, frame=emit_frame)

    plot_strokes = [
        *([_summary_stroke(emit_frame.points(page_size))] if emit_frame is not None else []),
        *_summary_strokes(emit_layers),
    ]
    strokes_with_travel = insert_pen_up_moves(plot_strokes)
    total = cast(LayerMetrics, compute_machine_cost(strokes_with_travel)["total"])

    destination = Path(output) if output is not None else None
    result = GcodeResult(
        text=text,
        profile_name=machine.name,
        bed_size_mm=machine.bed.size_mm,
        placement=placement,
        layers=sum(1 for layer in emit_layers if any(len(line) >= 2 for line in layer.polylines)),
        machine_cost=total,
        estimated_seconds=estimate_plot_seconds(machine, total, emit_layers),
        page_bounds_pen=drawing_bounds_pen(emit_layers, machine, page_size, placement),
        shifted=placement.shifted,
        requested_origin_mm=placement.requested_origin_mm,
        usable_area=usable_area(machine),
        fit_result=fit_result,
        frame_requested=frame,
        output_path=destination,
    )
    if destination is not None:
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(text, encoding="utf-8", newline="\n")
        except OSError as exc:
            raise GcodeOutputError(
                f"Could not write G-code to {destination}: {exc}", result=result
            ) from exc

    return result


__all__ = [
    "FRAME_SUMMARY_COLOR",
    "FRAME_SUMMARY_WIDTH_MM",
    "GcodeInputError",
    "GcodeOriginOutsideError",
    "GcodeOutputError",
    "GcodePlacementError",
    "GcodeResult",
    "estimate_plot_seconds",
    "gcode",
]
