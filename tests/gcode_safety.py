"""Replay penpath G-code like a machine would and check it is safe to plot (#397).

This is a test helper, written apart from the G-code writer
(``penpath.core.output.gcode``) and the preview's reader
(``penpath.core.gcode_preview``) so that a mistake shared by those two cannot
hide itself. It runs every ``G0``/``G1`` move, follows the pen height and
reports:

- a move outside the machine's travel (``bed.nozzle_range_mm``, else the bed,
  counted from the hanging point on a V-plotter);
- the pen pushed below ``pen.z_down`` (Z-lift profiles);
- inches (``G20``) or arcs, which penpath never writes (``G91`` relative moves in
  a profile's own blocks are followed);
- the pen set on the paper during a pen change anywhere but ``pen.touch_xy_mm``;
- ``M25`` on a Marlin profile (it pauses, then the job never resumes on the Aquila);
- ink outside the page;
- ink that is not the drawing: every drawn polyline must appear as ink, at the
  same place, and nothing else may be inked (a stray line between strokes, a
  stroke drawn twice, an overshoot at a stroke's ends);
- a missing pause before a pen's layer when the profile changes pens;
- a pause with the pen on the paper outside a pen change (an ink blot);
- the pen left down at the end.

The pen touches the paper at ``pen.z_touch`` (``z_down`` when not set): a move
inks the part of its length spent at or below that height. Command profiles
(servo, laser) ink between the writer's ``penpath pen down``/``up`` comments.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import pairwise, starmap

from penpath.core.output.gcode import PEN_DOWN_MARK, PEN_UP_MARK, GcodeLayer
from penpath.core.profiles import MachineProfile

Point = tuple[float, float]

EPS_Z = 1e-3
"""Heights are written with three decimals."""
TOLERANCE_MM = 0.02
"""How far an inked point may be from the drawing's point (rounding to 0.001 mm)."""

_WORD = re.compile(r"([A-Za-z])([-+]?\d*\.?\d+)")
_LAYER = re.compile(r"\blayer\s+\d+/\d+\s+pen=(.+)$")
_FRAME = re.compile(r"^frame\s+pen=(.+)$")
FRAME = "(frame)"
"""Section name of a plotted frame's ink (``penpath gcode --frame``)."""
_HEADER = re.compile(r"\bpenpath gcode\b(.*)$")


@dataclass
class Replay:
    """What the machine did, in pen-space millimetres on the page."""

    ink: dict[str, list[list[Point]]] = field(default_factory=lambda: defaultdict(list))
    """Inked polylines per layer pen, in page millimetres (SVG orientation)."""
    taps: dict[str, list[Point]] = field(default_factory=lambda: defaultdict(list))
    """Places the pen touched without moving, per layer pen."""
    pauses_before_layer: dict[str, int] = field(default_factory=dict)
    """Pauses (``M0``/``M1``) since the previous layer's last ink, per layer pen."""
    layer_order: list[str] = field(default_factory=list)
    """Sections in plot order: layer pens, and :data:`FRAME` for a frame."""
    section_pen: dict[str, str] = field(default_factory=dict)
    """The pen each section draws with."""
    problems: list[str] = field(default_factory=list)


def _header(text: str) -> dict[str, str]:
    for line in text.splitlines()[:5]:
        match = _HEADER.search(line)
        if match:
            return dict(part.split("=", 1) for part in match.group(1).split() if "=" in part)
    return {}


def _pair(text: str, separator: str = "x") -> Point:
    a, b = text.split(separator)
    return float(a), float(b)


class _Machine:
    """Position, pen state and the ink being drawn."""

    def __init__(self, profile: MachineProfile, text: str) -> None:
        self.profile = profile
        header = _header(text)
        self.page = _pair(header["page"]) if "page" in header else None
        self.origin = _pair(header["page_origin"]) if "page_origin" in header else (0.0, 0.0)
        pen = profile.pen
        self.commands = pen.uses_commands
        self.touch = (pen.z_touch if pen.z_touch is not None else pen.z_down) or 0.0
        self.z_floor = pen.z_down
        if profile.bed.nozzle_range_mm is not None:
            self.range = profile.bed.nozzle_range_mm
        else:
            width, height = profile.bed.size_mm
            # A V-plotter counts from where its pen hangs at the start, not the bed's corner.
            home_x, home_y = (0.0, 0.0) if profile.vplotter is None else profile.bed.pen_offset_mm
            self.range = ((-home_x, width - home_x), (-home_y, height - home_y))
        self.x: float | None = None
        self.y: float | None = None
        self.z: float | None = None
        self.down = False  # command profiles
        self.relative = False
        self.layer = "(before the first layer)"
        self.current_layer = self.layer
        self.in_pen_change = False
        self.current: list[Point] = []
        self.pauses = 0
        self.replay = Replay()

    # -- coordinates ---------------------------------------------------------------

    def page_point(self, x: float, y: float) -> Point:
        """Nozzle position -> pen tip on the page, SVG orientation (Y down)."""
        off_x, off_y = self.profile.bed.pen_offset_mm
        px, py = x + off_x - self.origin[0], y + off_y - self.origin[1]
        if self.profile.bed.invert_y and self.page is not None:
            return (round(px, 4), round(self.page[1] - py, 4))
        return (round(px, 4), round(py, 4))

    def inking(self, z: float | None) -> bool:
        if self.commands:
            return self.down
        return z is not None and z <= self.touch + EPS_Z

    # -- ink -----------------------------------------------------------------------

    def ink_to(self, point: Point) -> None:
        if not self.current:
            self.current_layer = self.layer  # ink belongs to the section it started in
            self.current.append(point)
        elif math.dist(self.current[-1], point) > 1e-6:
            self.current.append(point)

    def lift(self) -> None:
        """End the ink line being drawn (a tap when it never moved)."""
        if self.in_pen_change and self.current:
            self.pen_change_touch()
            self.current = []
            return
        if len(self.current) >= 2:
            self.replay.ink[self.current_layer].append(self.current)
        elif len(self.current) == 1:
            self.replay.taps[self.current_layer].append(self.current[0])
        self.current = []

    # -- moves ---------------------------------------------------------------------

    def _target(self, words: dict[str, float], axis: str, now: float | None) -> float | None:
        if axis not in words:
            return now
        if self.relative:
            if now is None:
                self.replay.problems.append(f"relative {axis} move from an unknown position")
                return None
            return now + words[axis]
        return words[axis]

    def move(self, words: dict[str, float], line: str) -> None:
        x = self._target(words, "X", self.x)
        y = self._target(words, "Y", self.y)
        z = self._target(words, "Z", self.z)
        problems = self.replay.problems
        if x is not None and not self.range[0][0] - EPS_Z <= x <= self.range[0][1] + EPS_Z:
            problems.append(f"X{x:g} outside the machine's X {self.range[0]}: {line}")
        if y is not None and not self.range[1][0] - EPS_Z <= y <= self.range[1][1] + EPS_Z:
            problems.append(f"Y{y:g} outside the machine's Y {self.range[1]}: {line}")
        if (
            not self.commands
            and z is not None
            and self.z_floor is not None
            and z < self.z_floor - EPS_Z
        ):
            problems.append(f"Z{z:g} below pen.z_down {self.z_floor:g}: {line}")
        if self.x is None or self.y is None or x is None or y is None:
            self.x, self.y, self.z = x, y, z
            return
        start, end = (self.x, self.y), (x, y)
        z0 = self.z if self.z is not None else z
        down0, down1 = self.inking(z0), self.inking(z)
        if down0 and down1:
            self.ink_to(self.page_point(*start))
            self.ink_to(self.page_point(*end))
        elif down0 != down1 and z0 is not None and z is not None and z0 != z:
            ratio = min(1.0, max(0.0, (self.touch - z0) / (z - z0)))
            cross = (start[0] + (end[0] - start[0]) * ratio, start[1] + (end[1] - start[1]) * ratio)
            if down0:
                self.ink_to(self.page_point(*start))
                self.ink_to(self.page_point(*cross))
                self.lift()
            else:
                self.lift()
                self.ink_to(self.page_point(*cross))
                self.ink_to(self.page_point(*end))
        elif down0 and not down1:
            self.lift()
        self.x, self.y, self.z = x, y, z

    def pen_command(self, down: bool) -> None:
        if down and not self.down and self.x is not None and self.y is not None:
            self.down = True
            self.ink_to(self.page_point(self.x, self.y))
        elif not down and self.down:
            self.down = False
            self.lift()

    def at_touch_spot(self) -> bool:
        """Whether the nozzle is over ``pen.touch_xy_mm``, where the pen is set on the paper."""
        touch = self.profile.pen.touch_xy_mm
        if touch is None or self.x is None or self.y is None:
            return False
        off_x, off_y = self.profile.bed.pen_offset_mm
        return math.dist((self.x, self.y), (touch[0] - off_x, touch[1] - off_y)) <= TOLERANCE_MM

    def pen_change_touch(self) -> None:
        """The person sets the new pen on the paper: only at the touch spot, never moving."""
        touch = self.profile.pen.touch_xy_mm
        where = self.current[0]
        expected = (
            self.page_point(
                touch[0] - self.profile.bed.pen_offset_mm[0],
                touch[1] - self.profile.bed.pen_offset_mm[1],
            )
            if touch is not None
            else None
        )
        if len(self.current) > 1:
            self.replay.problems.append(f"the pen draws during a pen change: {self.current[:4]}")
        elif expected is None or math.dist(where, expected) > TOLERANCE_MM:
            self.replay.problems.append(
                f"the pen touches the paper at {where} during a pen change, not at touch_xy_mm"
            )

    def start_layer(self, name: str, pen: str | None = None) -> None:
        # Ink still being drawn (a frame whose pen lifts after the layer comment)
        # stays with the section it started in.
        self.in_pen_change = False
        self.layer = name
        self.replay.layer_order.append(name)
        self.replay.section_pen[name] = pen or name
        self.replay.pauses_before_layer[name] = self.pauses
        self.pauses = 0

    def finish(self) -> Replay:
        if not self.commands and self.z is not None and self.inking(self.z):
            self.replay.problems.append(f"the pen is still on the paper at the end (Z{self.z:g})")
        if self.commands and self.down:
            self.replay.problems.append("the pen is still down at the end")
        self.lift()
        return self.replay


def _comment(machine: _Machine, comment: str) -> None:
    """Follow the writer's markers: layers, frame, pen change, command pen up/down."""
    layer = _LAYER.search(comment)
    frame = _FRAME.search(comment)
    if layer:
        machine.start_layer(layer.group(1).strip())
    elif frame:
        machine.start_layer(FRAME, frame.group(1).strip())
    elif comment == "pen change":
        machine.lift()
        machine.in_pen_change = True
    elif comment in (PEN_DOWN_MARK, PEN_UP_MARK):
        machine.pen_command(comment == PEN_DOWN_MARK)


def _pause(machine: _Machine, raw: str) -> None:
    on_paper = machine.down if machine.commands else machine.inking(machine.z)
    if on_paper and not (machine.in_pen_change or machine.at_touch_spot()):
        machine.replay.problems.append(f"pause with the pen on the paper (a blot): {raw}")
    machine.lift()
    machine.pauses += 1


def _home(machine: _Machine, code: str) -> None:
    """``G28``: home the named axes, or all of them."""
    machine.lift()
    axes = {a for a in "XYZ" if a in code[3:].upper()} or set("XYZ")
    machine.x = 0.0 if "X" in axes else machine.x
    machine.y = 0.0 if "Y" in axes else machine.y
    machine.z = None if "Z" in axes else machine.z


def _command(machine: _Machine, code: str, raw: str, *, marlin: bool) -> None:
    command = code.split()[0].upper()
    problems = machine.replay.problems
    if command in ("G0", "G1", "G00", "G01"):
        words = {m.group(1).upper(): float(m.group(2)) for m in _WORD.finditer(code[2:])}
        machine.move(words, raw)
    elif command in ("G90", "G91"):
        machine.relative = command == "G91"
    elif command == "G20":
        problems.append(f"inches (G20): {raw}")
    elif command in ("G2", "G3", "G02", "G03"):
        problems.append(f"arc moves are not written by penpath: {raw}")
    elif command == "G28":
        _home(machine, code)
    elif command in ("M0", "M1", "PAUSE", "PAUSE_BASE"):  # the last two are Klipper's
        _pause(machine, raw)
    elif command == "M25" and marlin:
        problems.append(f"M25 pauses Marlin but the job never resumes (use M0): {raw}")


def replay(text: str, profile: MachineProfile) -> Replay:
    """Run the G-code and collect ink, pauses and problems."""
    machine = _Machine(profile, text)
    marlin = "marlin" in (profile.description or "").lower() or profile.name in (
        "aquila",
        "marlin_pen",
    )
    prefix = profile.gcode.comment_prefix
    for raw in text.splitlines():
        code, _, comment = raw.partition(prefix) if prefix else (raw, "", "")
        if comment.strip():
            _comment(machine, comment.strip())
        if code.strip():
            _command(machine, code.strip(), raw.strip(), marlin=marlin)
    return machine.finish()


# -- comparing with the drawing ------------------------------------------------------


def _clean(polyline: Sequence[Sequence[float]]) -> list[Point]:
    points: list[Point] = []
    for x, y in polyline:
        if not points or math.dist(points[-1], (x, y)) > 1e-6:
            points.append((float(x), float(y)))
    return points


def _to_segment(point: Point, a: Point, b: Point) -> float:
    """Distance from ``point`` to the segment ``a``-``b``."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    if length2 == 0:
        return math.dist(point, a)
    t = max(0.0, min(1.0, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / length2))
    return math.dist(point, (a[0] + t * dx, a[1] + t * dy))


def _follows(a: list[Point], b: list[Point]) -> bool:
    """Whether every corner of ``a``, in order, lies on ``b`` walked in the same direction."""
    j = 0
    for point in a:
        while j < len(b) - 1 and _to_segment(point, b[j], b[j + 1]) > TOLERANCE_MM:
            j += 1
        if j == len(b) - 1:
            return False
    return True


def _length(line: list[Point]) -> float:
    return sum(starmap(math.dist, pairwise(line)))


def _same(a: list[Point], b: list[Point]) -> bool:
    """The same line: same ends (either way round), each one's corners on the other, same length.

    The G-code adds points where a ramp changes slope, so the point lists differ.
    """
    if abs(_length(a) - _length(b)) > 2 * TOLERANCE_MM:
        return False
    for other in (b, b[::-1]):
        ends = (
            math.dist(a[0], other[0]) <= TOLERANCE_MM
            and math.dist(a[-1], other[-1]) <= TOLERANCE_MM
        )
        if ends and _follows(a, other) and _follows(other, a):
            return True
    return False


def _short(points: Sequence[Point]) -> str:
    shown = ", ".join(f"({x:.3f}, {y:.3f})" for x, y in points[:4])
    return f"[{shown}{', ...' if len(points) > 4 else ''}] ({len(points)} points)"


def _expected(layer: GcodeLayer) -> tuple[list[list[Point]], list[Point]]:
    """A layer's lines and dots (a one-point polyline is no stroke: not drawn)."""
    lines: list[list[Point]] = []
    taps: list[Point] = []
    for polyline in layer.polylines:
        if len(polyline) < 2:
            continue
        points = _clean(polyline)
        if len(points) >= 2:
            lines.append(points)
        elif points:
            taps.append(points[0])
    return lines, taps


def _compare_lines(pen: str, expected: list[list[Point]], actual: list[list[Point]]) -> list[str]:
    problems = []
    unmatched = list(actual)
    for line in expected:
        hit = next((i for i, got in enumerate(unmatched) if _same(line, got)), None)
        if hit is None:
            problems.append(f"{pen}: drawn line not inked as drawn: {_short(line)}")
            if len(problems) > 20:
                return problems
        else:
            unmatched.pop(hit)
    return problems + [
        f"{pen}: ink that is not in the drawing: {_short(extra)}" for extra in unmatched[:5]
    ]


def _compare_taps(pen: str, expected: list[Point], actual: list[Point]) -> list[str]:
    problems = []
    taps = list(actual)
    for tap in expected:
        hit = next((i for i, got in enumerate(taps) if math.dist(tap, got) <= TOLERANCE_MM), None)
        if hit is None:
            problems.append(f"{pen}: dot at ({tap[0]:.3f}, {tap[1]:.3f}) not tapped")
        else:
            taps.pop(hit)
    return problems + [f"{pen}: tap that is not in the drawing at {tap}" for tap in taps[:5]]


def compare_ink(result: Replay, layers: Sequence[GcodeLayer]) -> list[str]:
    """Every drawn polyline is inked exactly once, at its place; nothing else is inked."""
    problems: list[str] = []
    for layer in layers:
        lines, taps = _expected(layer)
        if lines or taps:
            problems += _compare_lines(layer.pen, lines, result.ink.get(layer.pen, []))
            problems += _compare_taps(layer.pen, taps, result.taps.get(layer.pen, []))
    drawn = {layer.pen for layer in layers} | {FRAME}  # the frame: see check_frame
    for pen in set(result.ink) | set(result.taps):
        if pen not in drawn and (result.ink.get(pen) or result.taps.get(pen)):
            problems.append(f"ink outside any drawing layer ({pen})")
    return problems


def check_frame(result: Replay, frame: Sequence[Point] | None) -> list[str]:
    """The frame is drawn exactly as asked (a closed rectangle), or not at all."""
    lines = result.ink.get(FRAME, [])
    if frame is None:
        return [f"a frame was drawn but none was asked for: {_short(lines[0])}"] if lines else []
    expected = _clean(frame)
    if len(lines) != 1 or not _same(expected, lines[0]):
        drawn = ", ".join(_short(line) for line in lines) or "nothing"
        return [f"frame drawn as {drawn}, expected {_short(expected)}"]
    return []


def check_page(result: Replay, page_mm: Point) -> list[str]:
    """No ink outside the page."""
    width, height = page_mm
    problems = []
    for pen, lines in result.ink.items():
        if pen == FRAME:  # around the page by design
            continue
        for line in lines:
            for x, y in line:
                if not (-TOLERANCE_MM <= x <= width + TOLERANCE_MM) or not (
                    -TOLERANCE_MM <= y <= height + TOLERANCE_MM
                ):
                    problems.append(f"{pen}: ink at ({x:.3f}, {y:.3f}) outside the page")
                    break
    return problems


def check_pen_changes(result: Replay, profile: MachineProfile) -> list[str]:
    """A pause wherever the pen changes, and before the first pen with ``each``.

    A frame is drawn with a layer's pen; the layer after it needs no new pause
    when it uses the same pen.
    """
    mode = profile.pen_change.mode
    has_pause = any(step.pause is not None for step in profile.pen_change.steps)
    if mode == "none" or not has_pause:
        return []
    inked = [name for name in result.layer_order if result.ink.get(name) or result.taps.get(name)]
    problems = []
    previous: str | None = None
    for name in inked:
        pen = result.section_pen.get(name, name)
        needed = pen != previous and (mode == "each" or previous is not None)
        if needed and result.pauses_before_layer.get(name, 0) == 0:
            problems.append(f"no pause to change to {pen}")
        previous = pen
    return problems


def check_plot(
    text: str,
    profile: MachineProfile,
    layers: Sequence[GcodeLayer] | None = None,
    page_mm: Point | None = None,
    *,
    inside_page: bool = True,
    frame: Sequence[Point] | None = None,
) -> list[str]:
    """Every problem found in ``text`` (empty when it is safe and draws ``layers``).

    ``inside_page=False`` skips the page check, for a drawing the fit shifted.
    ``frame`` is the frame asked for, in page millimetres (``FrameSpec.points``).
    """
    result = replay(text, profile)
    problems = list(result.problems)
    header = _header(text)
    page = page_mm or (_pair(header["page"]) if "page" in header else None)
    if page is not None and inside_page:
        problems += check_page(result, page)
    if layers is not None:
        problems += compare_ink(result, layers)
        problems += check_frame(result, frame)
    problems += check_pen_changes(result, profile)
    return problems


__all__ = [
    "FRAME",
    "Replay",
    "check_frame",
    "check_page",
    "check_pen_changes",
    "check_plot",
    "compare_ink",
    "replay",
]
