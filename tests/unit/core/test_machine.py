"""Machine questions: answers in, a safe profile out (#451)."""

from __future__ import annotations

import itertools
import re

import pytest

from gcode_safety import check_plot
from penpath.core import GcodeLayer, build_gcode, usable_area
from penpath.core.machine import MachineAnswerError, build_machine, questions
from penpath.core.output.gcode import FrameSpec, place_page
from penpath.core.profiles import load_builtin_profile

COMMON: dict[str, dict[str, object]] = {
    "printer": {"bed": "220x220", "pen_offset": "-20,-30"},
    "plotter": {"area": "300x200"},
    "vplotter": {"motor_distance": 1000, "motor_height": 200, "servo_up": 30, "servo_down": 90},
}
LIFTS: dict[str, dict[str, object]] = {
    "servo": {"servo_up": 30, "servo_down": 90},
    "solenoid": {},
    "z": {"z_up": 5, "z_down": 0},
}
FIRMWARE = {
    "printer": ("marlin", "klipper", "other"),
    "plotter": ("grbl", "fluidnc", "marlin", "klipper", "other"),
    "vplotter": ("marlin", "fluidnc", "other"),
}


def _answers(kind: str, firmware: str, **more: object) -> dict[str, object]:
    """Everything a machine needs, with made-up values for what only the user knows."""
    answers = {"type": kind, "name": "mine", "firmware": firmware} | COMMON[kind] | more
    wanted = {question.key for question in questions(answers)}
    extra = {
        "pause_code": "PAUSE_BASE" if firmware == "klipper" else "M0",
        "home_code": "G28",
        "servo": "pen" if firmware == "klipper" else 0,
        "up_code": "M280 P0 S30",
        "down_code": "M280 P0 S90",
    }
    answers = {key: value for key, value in answers.items() if key in wanted}
    return answers | {k: v for k, v in extra.items() if k in wanted and k not in answers}


def _machines() -> list[dict[str, object]]:
    found = [
        _answers(kind, firmware) for kind in ("printer", "vplotter") for firmware in FIRMWARE[kind]
    ]
    for firmware, lift, homes in itertools.product(FIRMWARE["plotter"], LIFTS, (True, False)):
        found.append(_answers("plotter", firmware, lift=lift, homes=homes, **LIFTS[lift]))
    for origin, y_away in itertools.product(
        ("front-left", "front-right", "back-left", "back-right"), (True, False)
    ):
        more = {"y_away": y_away} if origin.startswith("back") else {}
        found.append(
            _answers("plotter", "grbl", lift="z", homes=True, origin=origin, **LIFTS["z"], **more)
        )
    return found


def _gcode(answers: dict[str, object], *, frame: FrameSpec | None = None) -> str:
    """A two-pen drawing that fills the machine's usable area."""
    profile = build_machine(answers).profile
    (xmin, ymin), (xmax, ymax) = usable_area(profile)
    # Room for the landing ramp and the frame round the page.
    page = (xmax - xmin - 8.0, ymax - ymin - 8.0)
    placement = place_page(profile, page, place="center")
    corners = [(0.0, 0.0), (page[0], 0.0), page, (0.0, page[1])]
    layers = [
        GcodeLayer("black", [corners, [(5.0, 5.0), (30.0, 20.0)]]),
        GcodeLayer("red", [[(5.0, 40.0), (30.0, 40.0)]]),
    ]
    text = build_gcode(layers, profile, page, placement=placement, frame=frame)
    points = None if frame is None else frame.points(page)
    assert check_plot(text, profile, layers, page, frame=points) == []
    return text


@pytest.mark.parametrize("answers", _machines(), ids=lambda a: "-".join(map(str, a.values())))
def test_every_machine_plots_safely(answers: dict[str, object]) -> None:
    _gcode(answers)
    _gcode(answers, frame=FrameSpec(pause=True))


@pytest.mark.parametrize("firmware", ["grbl", "fluidnc"])
@pytest.mark.parametrize("lift", LIFTS)
def test_grbl_understands_every_line(firmware: str, lift: str) -> None:
    """GRBL refuses text after M0, M117 and anything that isn't a letter and a number."""
    answers = _answers("plotter", firmware, lift=lift, homes=True, **LIFTS[lift])
    for line in _gcode(answers, frame=FrameSpec(pause=True)).splitlines():
        code = line.split(";")[0].strip()
        assert re.fullmatch(r"(\$H|([GMXYZFSP]-?\d+(\.\d+)?\s*)*)", code), line
        assert "M117" not in code


@pytest.mark.parametrize("lift", LIFTS)
def test_grbl_homes_before_anything_else(lift: str) -> None:
    """Switched on with end stops, GRBL is locked and refuses any other line."""
    answers = _answers("plotter", "grbl", lift=lift, homes=True, **LIFTS[lift])
    codes = [line for line in _gcode(answers).splitlines() if not line.startswith(";")]
    assert codes[0] == "$H"
    assert codes.count("$H") == 1


def test_a_z_plotter_moves_z_at_its_own_speed() -> None:
    answers = _answers("plotter", "marlin", lift="z", homes=True, **LIFTS["z"])
    assert build_machine(answers).profile.feed.effective_z_mm_s == 10.0


@pytest.mark.parametrize("kind", ["printer", "plotter"])
def test_klipper_gets_no_marlin_commands(kind: str) -> None:
    more = {"lift": "servo", "homes": True, **LIFTS["servo"]} if kind == "plotter" else {}
    text = _gcode(_answers(kind, "klipper", **more), frame=FrameSpec(pause=True))
    assert not re.search(r"^(M0|M280|M300|M84 S|G4 S)", text, re.MULTILINE)
    assert re.search(r"^M117 .*red.*\nPAUSE_BASE$", text, re.MULTILINE)
    assert "knob" not in text


@pytest.mark.parametrize(
    ("firmware", "wait"),
    [("marlin", "G4 P300"), ("klipper", "G4 P300"), ("grbl", "G4 P0.3"), ("fluidnc", "G4 P0.3")],
)
def test_the_pen_wait_uses_the_firmwares_unit(firmware: str, wait: str) -> None:
    answers = _answers("plotter", firmware, lift="servo", homes=True, **LIFTS["servo"])
    pen = build_machine(answers).profile.pen
    assert (pen.up_code or "").splitlines()[-1] == wait
    assert (pen.down_code or "").splitlines()[-1] == wait


def test_a_marlin_servo_waits_for_the_moves_before_it() -> None:
    answers = _answers("plotter", "marlin", lift="servo", homes=True, **LIFTS["servo"])
    assert build_machine(answers).profile.pen.up_code == "M400\nM280 P0 S30\nG4 P300\n"


def test_a_marlin_printer_is_the_template_with_its_own_numbers() -> None:
    setup = build_machine(_answers("printer", "marlin"))
    template = load_builtin_profile("marlin_pen")
    assert setup.profile.gcode == template.gcode
    assert setup.profile.pen == template.pen
    assert setup.profile.pen_change == template.pen_change
    assert setup.profile.bed.pen_offset_mm == (-20.0, -30.0)


@pytest.mark.parametrize("offset", [(-20.0, -30.0), (35.0, 12.0), (0.0, 0.0)])
def test_the_pen_is_set_where_the_nozzle_can_go(offset: tuple[float, float]) -> None:
    profile = build_machine(_answers("printer", "marlin", pen_offset=offset)).profile
    assert profile.pen.touch_xy_mm is not None
    x, y = (spot - off for spot, off in zip(profile.pen.touch_xy_mm, offset, strict=True))
    assert 0.0 <= x <= 220.0
    assert 0.0 <= y <= 220.0


@pytest.mark.parametrize("distance", [300, 600, 1000, 2500])
@pytest.mark.parametrize("ratio", [0.02, 0.1, 0.2, 0.5, 1.0])
def test_the_suggested_vplotter_area_always_works(distance: int, ratio: float) -> None:
    answers = _answers("vplotter", "marlin", motor_distance=distance, motor_height=distance * ratio)
    setup = build_machine(answers)
    assert "area" in setup.assumed
    (_, ymin), (_, ymax) = setup.profile.bed.usable_mm
    assert ymax - ymin > 0.3 * distance


def test_vplotter_notes_give_the_firmwares_motor_positions() -> None:
    marlin = build_machine(_answers("vplotter", "marlin")).notes
    assert any("M665 L-500 R500 T200 B-600" in note for note in marlin)
    fluidnc = build_machine(_answers("vplotter", "fluidnc")).notes
    assert any("left_anchor_x: -500, left_anchor_y: 200" in note for note in fluidnc)


def test_missing_answers_are_all_named_and_never_guessed() -> None:
    with pytest.raises(MachineAnswerError, match=r"type \(") as error:
        build_machine({})
    assert error.value.keys == ("type",)
    with pytest.raises(MachineAnswerError) as error:
        build_machine({"type": "plotter", "firmware": "grbl", "lift": "servo"})
    assert error.value.keys == ("name", "area", "homes", "servo_up", "servo_down")


def test_defaults_are_reported_and_the_offset_is_flagged() -> None:
    answers = _answers("printer", "marlin", margin=4)
    del answers["pen_offset"]
    setup = build_machine(answers)
    assert setup.assumed == ("pen_offset", "pen_press", "travel_speed", "draw_speed")
    assert setup.answers["margin"] == 4.0
    assert any("offset" in note for note in setup.notes)
    assert not any("offset" in note for note in build_machine(_answers("printer", "marlin")).notes)


def test_the_answers_used_give_the_same_machine_again() -> None:
    for answers in _machines():
        first = build_machine(answers)
        again = build_machine(first.answers)
        assert again.profile == first.profile
        assert again.assumed == ()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"bed": "220"}, "bed: expected width x height"),
        ({"bed": "0x220"}, "bed: expected at least 10 mm"),
        ({"bed": (True, 220)}, "bed: expected"),
        ({"margin": "nan"}, "margin: expected a number"),
        ({"margin": 200}, "Nothing is left"),
        ({"pen_offset": "300,0"}, "Nothing is left"),
        ({"pen_press": 9}, "pen_press: expected at most 5 mm"),
        ({"firmware": "grbl"}, "firmware: expected one of marlin, klipper, other"),
        ({"name": " "}, "name: expected some text"),
        ({"bedd": "220x220"}, "Unknown answer bedd"),
        ({"servo_up": 30}, "servo_up: not asked for this machine"),
    ],
)
def test_wrong_answers_say_what_is_expected(change: dict[str, object], message: str) -> None:
    with pytest.raises(MachineAnswerError, match=message):
        build_machine(_answers("printer", "marlin") | change)


def test_other_checks() -> None:
    heights = _answers("plotter", "grbl", lift="z", homes=True, z_up=0, z_down=5)
    with pytest.raises(MachineAnswerError, match="must be lower"):
        build_machine(heights)
    with pytest.raises(MachineAnswerError, match="yes or no"):
        build_machine(heights | {"homes": "maybe"})
    with pytest.raises(MachineAnswerError, match=r"without \{ or \}"):
        build_machine(_answers("printer", "klipper", pause_code="{PAUSE}"))
    with pytest.raises(MachineAnswerError, match="does not fit between motors"):
        build_machine(_answers("vplotter", "marlin", area="1200x500"))
    with pytest.raises(MachineAnswerError, match=r"don't make a working machine.*cord"):
        build_machine(_answers("vplotter", "marlin", area="950x900"))


def test_questions_follow_the_answers() -> None:
    assert [question.key for question in questions()] == ["type"]
    printer = questions({"type": "printer", "firmware": "marlin"})
    assert [question.key for question in printer if question.required] == [
        "type",
        "name",
        "firmware",
        "bed",
    ]
    area = next(
        question
        for question in questions({"type": "vplotter", "motor_distance": "1000"})
        if question.key == "area"
    )
    assert area.default == (600.0, 600.0)
    for answers in _machines():
        for question in questions(answers):
            assert question.text.endswith("?")
            assert (question.kind == "choice") == bool(question.choices)
