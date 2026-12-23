"""The test drawing for a machine and the pen offset measured with it (#451)."""

from __future__ import annotations

import math
from itertools import pairwise, starmap

import pytest

from gcode_safety import FRAME, check_plot, replay
from penpath.core.calibration import (
    MachineTest,
    drawing_test,
    lifted_test,
    measured_offset,
    read_cross,
)
from penpath.core.machine import build_machine
from penpath.core.output.gcode import GcodeError
from penpath.core.profiles import MachineProfile, load_builtin_profile

BUILT_IN = ("aquila", "generic", "marlin_pen", "servo", "vplotter")
MACHINES: dict[str, dict[str, object]] = {
    "printer": {"type": "printer", "firmware": "marlin", "bed": "220x200"},
    "klipper printer": {
        "type": "printer",
        "firmware": "klipper",
        "bed": "220x200",
        "pause_code": "PAUSE",
    },
    "y towards you": {
        "type": "plotter",
        "firmware": "grbl",
        "area": "300x200",
        "origin": "back-left",
        "y_away": "no",
        "homes": "no",
        "lift": "servo",
        "servo_up": 30,
        "servo_down": 90,
    },
    "small z plotter": {
        "type": "plotter",
        "firmware": "marlin",
        "area": "80x60",
        "homes": "no",
        "lift": "z",
        "z_up": 5,
        "z_down": 0,
    },
    "cords": {
        "type": "vplotter",
        "firmware": "fluidnc",
        "motor_distance": 1000,
        "motor_height": 200,
        "servo_up": 30,
        "servo_down": 90,
    },
}


def _profile(name: str) -> MachineProfile:
    if name in BUILT_IN:
        return load_builtin_profile(name)
    return build_machine(MACHINES[name] | {"name": name}).profile


def _ink(test: MachineTest, profile: MachineProfile) -> list[list[tuple[float, float]]]:
    return replay(test.text, profile).ink["test pen"]


@pytest.mark.parametrize("name", [*BUILT_IN, *MACHINES])
def test_both_tests_are_safe_on_every_kind_of_machine(name: str) -> None:
    profile = _profile(name)
    drawn, lifted = drawing_test(profile), lifted_test(profile)
    assert check_plot(drawn.text, profile) == []
    assert len(_ink(drawn, profile)) == 10  # the frame and nine other lines
    done = replay(lifted.text, profile)
    assert done.problems == []
    assert not any(done.ink.values())
    assert not any(done.taps.values())
    assert FRAME not in done.layer_order


@pytest.mark.parametrize("name", [*BUILT_IN, *MACHINES])
def test_the_lifted_test_reaches_every_corner_of_the_area(name: str) -> None:
    profile = _profile(name)
    test = lifted_test(profile)
    (x_lo, y_lo), (x_hi, y_hi) = test.area_mm
    assert test.area_mm == profile.bed.usable_mm
    off_x, off_y = profile.bed.pen_offset_mm
    for x, y in ((x_lo, y_lo), (x_hi, y_lo), (x_hi, y_hi), (x_lo, y_hi)):
        assert f"G0 X{x - off_x:.3f} Y{y - off_y:.3f} " in test.text


@pytest.mark.parametrize("name", ["printer", "y towards you"])
def test_up_points_to_the_top_of_the_page(name: str) -> None:
    """Replayed on the page (Y down), the arrow's tip is above its tail and UP is right of it."""
    profile = _profile(name)
    lines = _ink(drawing_test(profile), profile)
    (tail_x, tail_y), (tip_x, tip_y) = lines[6][0], lines[6][-1]
    assert tip_x == pytest.approx(tail_x)
    assert tip_y < tail_y
    assert min(x for x, _ in lines[8]) > tail_x
    assert min(x for x, _ in lines[9]) > max(x for x, _ in lines[8])  # P after U: not mirrored


def test_the_square_has_the_size_it_says() -> None:
    profile = _profile("printer")
    test = drawing_test(profile, (150.0, 120.0))
    corners = _ink(test, profile)[1]
    assert test.square_mm == pytest.approx(60.0)
    # The ramp adds a point beside a corner, so measure the whole outline.
    around = sum(starmap(math.dist, pairwise(corners)))
    assert around == pytest.approx(240.0, abs=0.02)


def test_the_size_must_fit_and_be_visible() -> None:
    profile = _profile("small z plotter")
    small = drawing_test(profile)
    assert small.square_mm is not None
    assert small.square_mm < 50
    with pytest.raises(GcodeError, match="doesn't fit"):
        drawing_test(profile, (100.0, 40.0))
    with pytest.raises(GcodeError, match="too small"):
        drawing_test(profile, (40.0, 10.0))


def test_a_laser_is_refused() -> None:
    laser = load_builtin_profile("laser_grbl")
    for make in (drawing_test, lifted_test):
        with pytest.raises(GcodeError, match="laser"):
            make(laser)


@pytest.mark.parametrize("name", ["aquila", "printer", "y towards you"])
def test_the_cross_in_the_file_is_where_the_nozzle_draws_it(name: str) -> None:
    profile = _profile(name)
    test = drawing_test(profile)
    found = read_cross(test.text)
    assert found is not None
    machine, cross = found
    assert machine == name  # also with spaces in it
    lines = _ink(test, profile)
    level, upright = lines[4], lines[5]
    page_x, page_y = upright[0][0], level[0][1]
    (x_lo, y_lo), (_, y_hi) = test.area_mm
    y = y_hi - page_y if profile.bed.invert_y else y_lo + page_y
    off_x, off_y = profile.bed.pen_offset_mm
    assert cross == pytest.approx((x_lo + page_x - off_x, y - off_y), abs=0.01)


def test_the_offset_measured_on_a_real_printer() -> None:
    """The Aquila's own measurement: cross drawn at 80.1, 115.1, found at 57.4, 86.5."""
    assert measured_offset((80.1, 115.1), (57.4, 86.5)) == (-22.7, -28.6)


@pytest.mark.parametrize("assumed", ["0,0", "-20,-30", "15,10"])
def test_the_offset_does_not_depend_on_the_one_assumed(assumed: str) -> None:
    answers = MACHINES["printer"] | {"name": "p", "pen_offset": assumed}
    found = read_cross(drawing_test(build_machine(answers).profile).text)
    assert found is not None
    true = (-22.7, -28.6)
    # The real pen draws the cross beside the nozzle; the nozzle then moves over it.
    over = (found[1][0] + true[0], found[1][1] + true[1])
    assert measured_offset(found[1], over) == pytest.approx(true)


def test_other_gcode_has_no_cross() -> None:
    assert read_cross("; penpath gcode profile=x\nG0 X1 Y2\n") is None
    assert read_cross(lifted_test(_profile("printer")).text) is None
