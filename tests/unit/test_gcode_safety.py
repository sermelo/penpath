"""The G-code safety checker finds what it claims to find (#397).

Each test takes good G-code from the writer, breaks it the way a bug would
(a stray line, a missing stroke, an overshoot, the pen pushed too far, a
missing pause, ...) and expects the checker to say so.
"""

from __future__ import annotations

import re

import pytest

from gcode_safety import check_plot
from penpath.core import build_gcode, load_profile
from penpath.core.output.gcode import GcodeLayer

PAGE = (60.0, 40.0)
LAYERS = [
    GcodeLayer("black", [[(10.0, 10.0), (30.0, 10.0), (30.0, 25.0)], [(40.0, 30.0), (50.0, 30.0)]]),
    GcodeLayer("red", [[(5.0, 35.0), (20.0, 35.0)], [(25.0, 5.0), (25.0, 5.0)]]),
]


def _good(profile_name: str) -> str:
    return build_gcode(LAYERS, load_profile(profile_name), PAGE)


def _check(text: str, profile_name: str) -> list[str]:
    return check_plot(text, load_profile(profile_name), LAYERS, PAGE)


@pytest.mark.parametrize("profile_name", ["generic", "aquila", "servo"])
def test_good_gcode_has_no_problems(profile_name: str) -> None:
    assert _check(_good(profile_name), profile_name) == []


def test_a_missing_stroke_is_found() -> None:
    text = _good("generic")
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("G0 X40.000"))
    del lines[start : start + 3]  # travel, pen down, the stroke's only G1
    assert any("not inked as drawn" in p for p in _check("\n".join(lines), "generic"))


def test_a_stray_line_is_found() -> None:
    text = _good("generic").replace(
        "G1 X30.000 Y30.000", "G1 X30.000 Y30.000\nG1 X59.000 Y1.000", 1
    )
    problems = _check(text, "generic")
    assert any("not inked as drawn" in p for p in problems)
    assert any("ink that is not in the drawing" in p for p in problems)


def test_an_overshoot_at_a_stroke_end_is_found() -> None:
    """The bug #397 fixed: short ramped strokes were inked beyond both ends."""
    text = _good("aquila")
    first = re.search(r"G1 X([\d.]+) Y([\d.]+) Z10\.000 F", text)
    assert first is not None
    shifted = f"G1 X{float(first.group(1)) - 0.5:.3f} Y{first.group(2)} Z10.000 F"
    problems = _check(text.replace(first.group(0), shifted, 1), "aquila")
    assert any("not inked as drawn" in p for p in problems)


def test_a_dot_drawn_twice_is_found() -> None:
    text = _good("generic")
    tap = re.search(r"G0 X25\.000 Y35\.000 F\d+\nG0 Z0\.000 F\d+\nG0 Z5\.000 F\d+\n", text)
    assert tap is not None
    assert any("tap that is not" in p for p in _check(text + tap.group(0), "generic"))


def test_the_pen_pushed_below_z_down_is_found() -> None:
    text = _good("aquila").replace(" Z9.000", " Z8.000", 1)
    assert any("below pen.z_down" in p for p in _check(text, "aquila"))


def test_a_move_off_the_machine_is_found() -> None:
    text = _good("aquila").replace("G1 X0.000 Y220.000", "G1 X0.000 Y230.000")
    assert any("outside the machine's Y" in p for p in _check(text, "aquila"))


def test_ink_off_the_page_is_found() -> None:
    text = _good("generic").replace("G1 X50.000 Y10.000", "G1 X70.000 Y10.000", 1)
    assert any("outside the page" in p for p in _check(text, "generic"))


def test_m25_on_a_marlin_machine_is_found() -> None:
    text = _good("aquila").replace("M0 ", "M25 ", 1)
    assert any("M25" in p for p in _check(text, "aquila"))


def test_a_missing_pen_change_pause_is_found() -> None:
    text = _good("aquila")
    second = text.index("; ---- pen 2")
    head, tail = text[:second], text[second:]
    tail = "\n".join(line for line in tail.splitlines() if not line.startswith("M0"))
    assert any("no pause to change to red" in p for p in _check(head + tail, "aquila"))


def test_a_pause_with_the_pen_on_the_paper_is_found() -> None:
    text = _good("generic").replace("G1 X30.000 Y30.000", "G1 X30.000 Y30.000\nM0 look", 1)
    assert any("pause with the pen on the paper" in p for p in _check(text, "generic"))


def test_the_pen_left_down_at_the_end_is_found() -> None:
    lines = _good("generic").splitlines()
    end = max(i for i, line in enumerate(lines) if line.startswith("G0 Z5.000"))
    del lines[end]
    assert any("still on the paper at the end" in p for p in _check("\n".join(lines), "generic"))


def test_inches_are_found() -> None:
    text = _good("generic").replace("G21", "G20", 1)
    assert any("inches" in p for p in _check(text, "generic"))


def test_a_command_profile_left_down_is_found() -> None:
    lines = _good("servo").splitlines()
    last_up = max(i for i, line in enumerate(lines) if line.endswith("penpath pen up"))
    del lines[last_up:]
    assert any("still down at the end" in p for p in _check("\n".join(lines), "servo"))
