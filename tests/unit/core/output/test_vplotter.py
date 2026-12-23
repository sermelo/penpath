"""V-plotter profiles: straight lines on the paper and cords that can hold the pen (#271)."""

from __future__ import annotations

import math
import re
from itertools import pairwise

import pytest
from pydantic import ValidationError

from penpath.core.output.gcode import GcodeLayer, _split_segments, build_gcode
from penpath.core.profiles import MachineProfile, VPlotterProfile, load_profile

Point = tuple[float, float]


def _changed(**sections: dict[str, object]) -> MachineProfile:
    data = load_profile("vplotter").model_dump()
    for name, values in sections.items():
        data[name] = {**data[name], **values}
    return MachineProfile.model_validate(data)


def _moves(gcode: str) -> list[tuple[str, Point]]:
    found = re.findall(r"^(G[01]) X(-?[\d.]+) Y(-?[\d.]+)", gcode, re.MULTILINE)
    return [(code, (float(x), float(y))) for code, x, y in found]


def _drawn_path(profile: MachineProfile, line: list[Point]) -> list[Point]:
    """Where the pen goes on firmware that moves linearly in cord length between G1 points."""
    machine = profile.vplotter
    assert machine is not None
    home = profile.bed.pen_offset_mm
    left, right = machine.left_motor_mm, machine.right_motor_mm
    assert left[1] == right[1]
    span = right[0] - left[0]
    text = build_gcode([GcodeLayer(pen="black", polylines=[line])], profile, (580.0, 580.0))
    moves = _moves(text)
    start = next(index for index, (code, _) in enumerate(moves) if code == "G1") - 1
    points = [(x + home[0], y + home[1]) for _, (x, y) in moves[start:]][:-1]
    path: list[Point] = []
    for a, b in pairwise(points):
        for step in range(5):
            t = step / 4
            one, two = (
                (1 - t) * math.dist(a, motor) + t * math.dist(b, motor) for motor in (left, right)
            )
            x = (one**2 - two**2 + span**2) / (2 * span)
            path.append((left[0] + x, left[1] - math.sqrt(one**2 - x**2)))
    return path


@pytest.mark.parametrize(("segment", "straight"), [(5.0, True), (1000.0, False)])
def test_short_pieces_keep_a_long_line_straight(segment: float, straight: bool) -> None:
    profile = _changed(vplotter={"segment_mm": segment})
    path = _drawn_path(profile, [(20.0, 60.0), (560.0, 60.0)])
    heights = [y for _, y in path]
    assert (max(heights) - min(heights) < 0.05) is straight
    assert path[0][0] == pytest.approx(30.0, abs=0.01)
    assert path[-1][0] == pytest.approx(570.0, abs=0.01)


def test_split_segments_keeps_the_path() -> None:
    line = [(0.0, 0.0), (12.0, 0.0), (12.0, 3.0), (12.0, 3.0)]
    split = _split_segments(line, 5.0)
    assert split[:4] == [(0.0, 0.0), (4.0, 0.0), (8.0, 0.0), (12.0, 0.0)]
    assert [point for point in split if point in line] == line
    assert _split_segments(line, 100.0) == line


def test_other_machines_keep_their_lines_whole() -> None:
    profile = load_profile("servo")
    line = [(20.0, 20.0), (180.0, 20.0)]
    text = build_gcode([GcodeLayer(pen="black", polylines=[line])], profile, (200.0, 200.0))
    assert [code for code, _ in _moves(text)].count("G1") == 1


def test_plot_starts_and_ends_where_the_pen_hangs() -> None:
    text = build_gcode(
        [GcodeLayer(pen="black", polylines=[[(290.0, 0.0), (290.0, 50.0)]])],
        load_profile("vplotter"),
        (580.0, 580.0),
    )
    assert "G92 X0 Y0" in text
    moves = _moves(text)
    assert moves[0] == ("G0", (0.0, -10.0))
    assert text.rstrip().splitlines()[-1].startswith("G0 X0 Y0")


def test_tensions_hold_the_gondola() -> None:
    machine = VPlotterProfile(left_motor_mm=(0.0, 1000.0), right_motor_mm=(1000.0, 900.0))
    x, y = 300.0, 400.0
    pulls = machine.tensions((x, y))
    assert pulls is not None
    across, up = 0.0, 0.0
    for pull, (mx, my) in zip(pulls, (machine.left_motor_mm, machine.right_motor_mm), strict=True):
        length = math.hypot(mx - x, my - y)
        across += pull * (mx - x) / length
        up += pull * (my - y) / length
    assert across == pytest.approx(0.0, abs=1e-9)
    assert up == pytest.approx(1.0)
    assert machine.tensions((300.0, 950.0)) is None
    assert machine.tensions((-5.0, 100.0)) is None


@pytest.mark.parametrize(
    ("sections", "reason"),
    [
        ({"bed": {"size_mm": (600.0, 780.0)}}, "lower the area's top edge"),
        ({"bed": {"size_mm": (600.0, 900.0)}}, "cannot hang"),
        ({"vplotter": {"cord_tension": (0.5, 1.5)}}, "make the area narrower"),
        ({"vplotter": {"cord_tension": (2.0, 1.5)}}, "must increase"),
        ({"vplotter": {"left_motor_mm": (900.0, 800.0)}}, "must be left of"),
        ({"vplotter": {"segment_mm": 0.0}}, "segment_mm"),
        (
            {"pen": {"up_code": None, "down_code": None, "z_up": 5.0, "z_down": 0.0}},
            "no Z axis",
        ),
    ],
)
def test_impossible_machines_are_refused(
    sections: dict[str, dict[str, object]], reason: str
) -> None:
    with pytest.raises(ValidationError, match=reason):
        _changed(**sections)
