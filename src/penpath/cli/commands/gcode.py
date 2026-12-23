"""``penpath gcode`` - turn a reviewed SVG into machine G-code."""

from __future__ import annotations

import math
from pathlib import Path

import click
from click.core import ParameterSource
from rich.console import Console

from penpath.core import (
    DEFAULT_FRAME_MARGIN_MM,
    GcodeError,
    GcodeInputError,
    GcodeOriginOutsideError,
    GcodeOutputError,
    GcodePlacementError,
    GcodeResult,
    ProfileError,
    UnknownProfileError,
    gcode,
    list_profiles,
)
from penpath.core.machine import to_check
from penpath.core.machine_files import open_machine

console = Console(stderr=True, soft_wrap=True)

PLACEMENT_CHOICES: tuple[str, ...] = (
    "center",
    "front-right",
    "front-left",
    "back-right",
    "back-left",
    "origin",
)
_AT_FORMAT = "expected X,Y with two comma-separated numbers, e.g. 20,10"
FRAME_OPTIONS = (
    ("frame_margin_mm", "--frame-margin"),
    ("frame_pen_name", "--frame-pen"),
    ("frame_pause", "--frame-pause"),
)


class ProfileValidationError(click.ClickException):
    """Invalid profile file or unreachable drawing; maps to exit code 3."""

    exit_code = 3


def _parse_at(value: str) -> tuple[float, float]:
    """Parse a pen-space page origin like ``20,10`` into a lower-left point."""
    parts = [part.strip() for part in value.split(",")]
    if len(parts) != 2:
        raise ValueError(_AT_FORMAT)
    try:
        origin = (float(parts[0]), float(parts[1]))
    except ValueError as exc:
        raise ValueError(_AT_FORMAT) from exc
    if not all(math.isfinite(axis) for axis in origin):
        raise ValueError("X and Y must be finite numbers")
    return origin


def _at_callback(
    ctx: click.Context, param: click.Parameter, value: str | None
) -> tuple[float, float] | None:
    """Turn the --at text into a page origin; malformed text is a usage error."""
    if value is None:
        return None
    try:
        return _parse_at(value)
    except ValueError as exc:
        raise click.BadParameter(str(exc), ctx=ctx, param=param) from exc


def _available_hint(profiles_path: Path | None) -> str:
    """Return the profile names for an actionable usage error."""
    try:
        available = ", ".join(list_profiles(profiles_path))
    except ProfileError:
        return "Run 'penpath info profiles' to list the available profiles."
    return f"Available profiles: {available}"


def _print_warnings(result: GcodeResult) -> None:
    """Report a shifted page and a fitted drawing on stderr."""
    if result.shifted:
        requested_x, requested_y = result.requested_origin_mm
        final_x, final_y = result.placement.origin_mm
        (x_min, y_min), (x_max, y_max) = result.usable_area
        console.print(
            f"Warning: page at {requested_x:.3f}, {requested_y:.3f} is outside the "
            f"{result.profile_name} drawable area X {x_min:.3f}..{x_max:.3f}, "
            f"Y {y_min:.3f}..{y_max:.3f}; placed at {final_x:.3f}, {final_y:.3f} mm"
        )

    fit_result = result.fit_result
    if fit_result is not None and fit_result.changed:
        overshoot_x, overshoot_y = fit_result.overshoot_mm
        shift_x, shift_y = fit_result.offset_mm
        subject = "drawing and frame are" if result.frame_requested else "drawing is"
        console.print(
            f"Warning: {subject} {max(overshoot_x, overshoot_y):.3f} mm past the "
            f"{result.profile_name} usable area; fitted with scale {fit_result.scale:.3f} "
            f"and shift ({shift_x:.3f}, {shift_y:.3f}) mm"
        )


def _print_unchecked(profile_name: str) -> None:
    """Say which facts about the user's own machine are still penpath's defaults."""
    try:
        saved = open_machine(profile_name)
    except ProfileError:
        return  # not made with `penpath machine`
    keys = () if saved.by_hand else to_check(saved.assumed)
    if keys:
        console.print(
            f"Note: nobody has given {', '.join(keys)} for {profile_name}, so penpath's default "
            f'is used. To set it: penpath machine edit "{profile_name}"'
        )


@click.command(name="gcode")
@click.argument("drawing_svg", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "--profile",
    "profile_name",
    default=None,
    help="Machine profile name (required). Run 'penpath info profiles' to list them.",
)
@click.option(
    "--margin",
    "margin_mm",
    type=click.FloatRange(min=0),
    default=None,
    help=(
        "Override the profile safety margin for this run in mm; "
        "0 is allowed but leaves no room for clips or a misplaced sheet."
    ),
)
@click.option(
    "-o",
    "--output",
    "output_path",
    type=click.Path(path_type=Path),
    default=None,
    help="Output .gcode path (default: <input>.gcode beside the input).",
)
@click.option(
    "--profiles",
    "profiles_path",
    type=click.Path(path_type=Path),
    default=None,
    help=(
        "User profiles YAML file (default: the user config directory, "
        "e.g. ~/.config/penpath/profiles.yaml)."
    ),
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Write the G-code to stdout instead of a file; all messages go to stderr.",
)
@click.option(
    "--place",
    "place_name",
    type=click.Choice(PLACEMENT_CHOICES),
    default=None,
    help=(
        "Place the page at a named spot on the usable area: center, front-right, "
        "front-left, back-right, back-left or origin. The effective default is the "
        "profile's bed.page.placement (reachable_corner: front-right; fixed: its origin). "
        "Mutually exclusive with --at."
    ),
)
@click.option(
    "--at",
    "at",
    metavar="X,Y",
    callback=_at_callback,
    default=None,
    help=(
        "Put the page lower-left at X,Y in pen-space bed millimetres, e.g. 20,10. "
        "Mutually exclusive with --place."
    ),
)
@click.option(
    "--fit/--no-fit",
    default=True,
    help=(
        "Fit a drawing that exceeds the machine's usable area (default). "
        "With --no-fit, a point outside the area is an error (exit 3)."
    ),
)
@click.option(
    "--frame",
    is_flag=True,
    help=(
        "Draw a closed rectangle around the page before the first stroke, "
        "with the same pen, ramp and Z path. Off by default."
    ),
)
@click.option(
    "--frame-margin",
    "frame_margin_mm",
    type=click.FloatRange(min=0),
    default=DEFAULT_FRAME_MARGIN_MM,
    show_default=True,
    help="Distance in mm from the page edge to the frame; 0 is the page edge. Needs --frame.",
)
@click.option(
    "--frame-pen",
    "frame_pen_name",
    default=None,
    help="Pen name for the frame (default: the first layer's pen). Needs --frame.",
)
@click.option(
    "--frame-pause",
    is_flag=True,
    help="Pause after the frame so the paper position can be checked. Needs --frame.",
)
def gcode_cmd(  # ruff: ignore[complex-structure]  # existing; split when next changed
    drawing_svg: Path,
    profile_name: str | None,
    margin_mm: float | None,
    output_path: Path | None,
    profiles_path: Path | None,
    dry_run: bool,
    place_name: str | None,
    at: tuple[float, float] | None,
    fit: bool,
    frame: bool,
    frame_margin_mm: float,
    frame_pen_name: str | None,
    frame_pause: bool,
) -> None:
    """Turn DRAWING_SVG into G-code for the machine named by --profile.

    Inkscape pen layers become G-code layers in document order, with one pen
    change per used layer as described by the profile. Layers with no strokes
    are skipped, so an unused pen never triggers a pause.

    Place the page with --place NAME for a named spot on the usable area or
    --at X,Y for an exact pen-space lower-left. --place and --at are mutually
    exclusive (exit 2). With neither, the effective default is the profile's
    bed.page.placement (front-right for reachable_corner, the origin for fixed).
    A requested page outside the usable area is shifted into it by default with
    a warning on stderr; --no-fit makes it an exit-3 error instead. One
    ``Page placed at X.XXX, Y.YYY (bed WxH)`` line is always printed on stderr,
    followed by ``Drawing placed at X ... .., Y ... .. mm`` with the pen-space
    bounds of the emitted drawing after fitting, excluding the frame. The
    summary below describes that same emitted geometry, not the input SVG, so
    its lengths, travel and time match the G-code that was written.

    With --frame, one closed rectangle is plotted before the drawing, expanded
    from the page by --frame-margin mm on all four sides (0 is the page edge).
    It uses the first layer's pen unless --frame-pen names another; a different
    pen follows the profile's pen-change rule. --frame-pause stops after the
    frame to check the paper position. The frame is fitted and checked together
    with the drawing and is included in the summary's length, travel and time;
    the layer count stays the number of real SVG layers. The frame options are
    usage errors (exit 2) without --frame.

    Penpath does not guess the machine: --profile is required, and a missing or
    unknown name is a usage error (exit 2) that lists the available profiles.
    An unreadable or invalid profile file is a validation error (exit 3). A
    drawing outside the machine's usable area is fitted by default, with a
    warning on stderr naming the change; --no-fit keeps it an exit-3 error.
    --margin overrides the profile's safety margin for this run before fitting
    and emission. With --dry-run, stdout holds only G-code; every message goes
    to stderr.
    """
    if place_name is not None and at is not None:
        raise click.UsageError("--place and --at are mutually exclusive; use one, not both.")
    if not frame:
        ctx = click.get_current_context()
        for name, label in FRAME_OPTIONS:
            if ctx.get_parameter_source(name) is not ParameterSource.DEFAULT:
                raise click.UsageError(f"{label} requires --frame.")
    if profile_name is None:
        raise click.UsageError(f"Missing option '--profile'. {_available_hint(profiles_path)}")

    destination = (
        None
        if dry_run
        else (output_path if output_path is not None else drawing_svg.with_suffix(".gcode"))
    )
    try:
        result = gcode(
            drawing_svg,
            profile=profile_name,
            output=destination,
            margin_mm=margin_mm,
            profiles_path=profiles_path,
            place=place_name,
            at=at,
            fit=fit,
            frame=frame,
            frame_margin_mm=frame_margin_mm,
            frame_pen=frame_pen_name,
            frame_pause=frame_pause,
        )
    except UnknownProfileError as exc:
        raise click.UsageError(str(exc)) from exc
    except ProfileError as exc:
        raise ProfileValidationError(str(exc)) from exc
    except GcodeInputError as exc:
        raise click.ClickException(str(exc)) from exc
    except GcodePlacementError as exc:
        raise click.UsageError(str(exc)) from exc
    except GcodeOriginOutsideError as exc:
        raise ProfileValidationError(str(exc)) from exc
    except GcodeOutputError as exc:
        if exc.result is not None:
            _print_warnings(exc.result)
        raise click.ClickException(str(exc)) from exc
    except GcodeError as exc:
        message = str(exc)
        if not fit:
            message += " Pass --fit (the default) or use a smaller --paper."
        raise ProfileValidationError(message) from exc

    _print_warnings(result)
    if profiles_path is None:
        _print_unchecked(profile_name)

    if dry_run:
        click.echo(result.text, nl=False)
    else:
        console.print(f"G-code saved to: {result.output_path}")

    bed_width, bed_height = result.bed_size_mm
    final_x, final_y = result.placement.origin_mm
    console.print(f"Page placed at {final_x:.3f}, {final_y:.3f} (bed {bed_width:g}x{bed_height:g})")
    (x_min, y_min), (x_max, y_max) = result.page_bounds_pen
    console.print(f"Drawing placed at X {x_min:.3f}..{x_max:.3f}, Y {y_min:.3f}..{y_max:.3f} mm")
    console.print("G-code summary")
    console.print(f"  Profile: {result.profile_name}")
    console.print(f"  Layers: {result.layers}")
    total = result.machine_cost
    console.print(f"  Drawing length: {float(total['drawing_length_mm']):.2f} mm")
    console.print(f"  Pen-up travel: {float(total['pen_up_travel_mm']):.2f} mm")
    console.print(f"  Pen lifts: {int(total['num_lifts'])}")
    console.print(f"  Estimated plot time: {result.estimated_seconds:.1f} s")


__all__ = ["gcode_cmd"]
