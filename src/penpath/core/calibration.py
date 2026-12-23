"""A small drawing that shows whether a machine is set up right (#451).

It holds a frame, a square with both diagonals (wrong scale, or wrong motor
positions on a V-plotter), an arrow with "UP" (a flipped or mirrored axis) and a
cross. The cross measures how far a pen sits from a 3D printer's nozzle: the file
says where the nozzle was when it drew the cross, so standing the nozzle over the
drawn cross gives the difference.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import pairwise
from typing import Final

from penpath.core.output.gcode import (
    GcodeError,
    GcodeLayer,
    build_gcode,
    lead_in_mm,
    place_page,
    usable_area,
)
from penpath.core.profiles import MachineProfile

Point = tuple[float, float]

DEFAULT_SIZE_MM: Final = 100.0
MIN_SIZE_MM: Final = 20.0
_PEN: Final = "test pen"
_CROSS: Final = re.compile(
    r"\bpenpath test cross=(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?) machine=(.+?)\s*$", re.MULTILINE
)

# The drawing on a 100 x 100 square, Y down as on a page.
_SQUARE: Final = (8.0, 42.0, 58.0, 92.0)
_CROSS_AT: Final = (79.0, 67.0)
_SHAPES: Final[tuple[tuple[Point, ...], ...]] = (
    ((8, 92), (58, 92), (58, 42), (8, 42), (8, 92)),
    ((8, 92), (58, 42)),
    ((8, 42), (58, 92)),
    ((70, 67), (88, 67)),
    ((79, 58), (79, 76)),
    ((20, 34), (20, 8)),
    ((13, 16), (20, 8), (27, 16)),
    ((40, 10), (40, 27), (44, 32), (50, 32), (54, 27), (54, 10)),  # U
    ((64, 32), (64, 10), (74, 10), (78, 14), (78, 18), (74, 22), (64, 22)),  # P
)


@dataclass(frozen=True, slots=True)
class MachineTest:
    """A test ready to run on a machine.

    Parameters
    ----------
    text : str
        The G-code.
    area_mm : tuple[Point, Point]
        Lowest and highest X, Y the pen goes to, as the machine profile counts them.
    square_mm : float | None
        Side of the drawn square; ``None`` when nothing is drawn.
    """

    text: str
    area_mm: tuple[Point, Point]
    square_mm: float | None


def _refuse_laser(profile: MachineProfile) -> None:
    if profile.laser is not None:
        raise GcodeError(f"{profile.name} is a laser; the test drawing is only for pens")


def drawing_test(profile: MachineProfile, size_mm: Point | None = None) -> MachineTest:
    """Return the test drawing, in the middle of the area the pen can use.

    Parameters
    ----------
    profile : MachineProfile
        The machine to test.
    size_mm : tuple[float, float] | None
        Width and height of the frame. By default 100 x 100 mm, or as much of it as fits.

    Raises
    ------
    GcodeError
        The machine is a laser, or the size doesn't fit or is too small to draw.
    """
    _refuse_laser(profile)
    (x_lo, y_lo), (x_hi, y_hi) = usable_area(profile)
    lead = lead_in_mm(profile) or 0.0  # the pen lands a little before each line
    room = (x_hi - x_lo - 2 * lead, y_hi - y_lo - 2 * lead)
    if size_mm is None:
        size_mm = (min(DEFAULT_SIZE_MM, room[0]), min(DEFAULT_SIZE_MM, room[1]))
    width, height = size_mm
    if width > room[0] + 1e-6 or height > room[1] + 1e-6:
        raise GcodeError(
            f"A test of {width:g}x{height:g} mm doesn't fit: {profile.name} can draw "
            f"{room[0]:.0f}x{room[1]:.0f} mm"
        )
    if min(width, height) < MIN_SIZE_MM:
        raise GcodeError(
            f"A test of {width:g}x{height:g} mm is too small to check; use at least "
            f"{MIN_SIZE_MM:g} mm each way"
        )
    scale = min(width, height) / 100.0
    left, top = (width - 100.0 * scale) / 2, (height - 100.0 * scale) / 2

    def place(point: Point) -> Point:
        return (left + point[0] * scale, top + point[1] * scale)

    frame = [(0.0, height), (width, height), (width, 0.0), (0.0, 0.0), (0.0, height)]
    lines = [frame, *([place(point) for point in shape] for shape in _SHAPES)]
    placement = place_page(profile, (width, height), place="center")
    text = build_gcode([GcodeLayer(_PEN, lines)], profile, (width, height), placement)

    x0, y0 = placement.origin_mm
    cross_x, cross_y = place(_CROSS_AT)
    if profile.bed.invert_y:
        cross_y = height - cross_y
    offset_x, offset_y = profile.bed.pen_offset_mm
    header, rest = text.split("\n", 1)
    mark = (
        f"{profile.gcode.comment_prefix} penpath test "
        f"cross={x0 + cross_x - offset_x:.3f},{y0 + cross_y - offset_y:.3f} machine={profile.name}"
    )
    return MachineTest(
        text=f"{header}\n{mark}\n{rest}",
        area_mm=((x0, y0), (x0 + width, y0 + height)),
        square_mm=(_SQUARE[2] - _SQUARE[0]) * scale,
    )


def lifted_test(profile: MachineProfile) -> MachineTest:
    """Return a trip round the whole usable area with the pen up all the time.

    It asks for no pen: it shows whether the head stays clear of the machine's ends,
    clips and cables before anything touches the paper.

    Raises
    ------
    GcodeError
        The machine is a laser.
    """
    _refuse_laser(profile)
    (x_lo, y_lo), (x_hi, y_hi) = area = usable_area(profile)
    offset_x, offset_y = profile.bed.pen_offset_mm
    longest = profile.vplotter.segment_mm if profile.vplotter is not None else None
    corners = [(x_lo, y_lo), (x_hi, y_lo), (x_hi, y_hi), (x_lo, y_hi), (x_lo, y_lo)]
    path = corners[:1]
    for (ax, ay), (bx, by) in pairwise(corners):
        length = abs(bx - ax) + abs(by - ay)  # every side is level or upright
        pieces = 1 if longest is None else max(1, int(length // longest) + 1)
        path += [
            (ax + (bx - ax) * step / pieces, ay + (by - ay) * step / pieces)
            for step in range(1, pieces + 1)
        ]
    pen = profile.pen
    trip = [
        profile.gcode.start.rstrip("\n"),
        f"{profile.gcode.comment_prefix} the pen stays up: round the drawing area",
        (pen.up_code or "").rstrip("\n") if pen.uses_commands else "G0 Z{z_up} F{feed_z}",
        *(f"G0 X{x - offset_x:.3f} Y{y - offset_y:.3f} F{{feed_draw}}" for x, y in path),
    ]
    start = "\n".join(part for part in trip if part) + "\n"
    moving = profile.model_copy(update={"gcode": profile.gcode.model_copy(update={"start": start})})
    size = (x_hi - x_lo, y_hi - y_lo)
    placement = place_page(profile, size, place="center")
    return MachineTest(build_gcode([], moving, size, placement), area, None)


def read_cross(text: str) -> tuple[str, Point] | None:
    """Return the machine and where its nozzle was at the cross, from a test's G-code."""
    found = _CROSS.search(text)
    return None if found is None else (found[3], (float(found[1]), float(found[2])))


def measured_offset(cross: Point, nozzle: Point) -> Point:
    """Return the pen's offset from the nozzle.

    Parameters
    ----------
    cross : tuple[float, float]
        Where the nozzle was when the pen drew the cross (:func:`read_cross`).
    nozzle : tuple[float, float]
        Where the nozzle is when it stands over the drawn cross.
    """
    return (round(nozzle[0] - cross[0], 3) + 0.0, round(nozzle[1] - cross[1], 3) + 0.0)


__all__ = [
    "DEFAULT_SIZE_MM",
    "MIN_SIZE_MM",
    "MachineTest",
    "drawing_test",
    "lifted_test",
    "measured_offset",
    "read_cross",
]
