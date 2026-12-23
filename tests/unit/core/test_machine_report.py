"""Read what a machine says about itself (#451)."""

from __future__ import annotations

import pytest

from penpath.core.machine import MachineAnswerError, build_machine
from penpath.core.machine_report import read_report

# As Marlin's M115.cpp prints it.
MARLIN = (
    "FIRMWARE_NAME:Marlin 2.1.2 (Jan  1 2024 12:00:00) SOURCE_CODE_URL:github.com/x "
    "PROTOCOL_VERSION:1.0 MACHINE_TYPE:Ender-3 EXTRUDER_COUNT:1 UUID:cede2a2f\n"
    "Cap:EEPROM:1\n"
)
AREA = (
    "area:{full:{min:{x:-5.00,y:-10.00,z:0.00},max:{x:230.00,y:225.00,z:250.00}},"
    "work:{min:{x:0.00,y:0.00,z:0.00},max:{x:220.00,y:210.50,z:250.00}}}\nok\n"
)
GRBL_START = "Grbl 1.1h ['$' for help]\n"
FLUIDNC_START = "Grbl 3.7 [FluidNC v3.7.8 (wifi) '$' for help]\n"


def settings(soft: int = 1, homing: int = 1) -> str:
    return f"$0=10\n$20={soft}\n$22={homing}\n$110=500.000\n$130=300.000\n$131=200.000\nok\n"


def test_marlin_with_its_area() -> None:
    report = read_report(MARLIN + AREA)
    assert report.answers("printer") == {"firmware": "marlin", "bed": (220.0, 210.5)}
    assert report.answers("plotter") == {"firmware": "marlin", "area": (220.0, 210.5)}
    assert report.answers("vplotter") == {"firmware": "marlin"}
    assert not report.notes


def test_an_area_line_wrapped_by_a_terminal() -> None:
    wrapped = "\n".join(AREA[i : i + 40] for i in range(0, len(AREA), 40))
    assert read_report(MARLIN + wrapped).size == (220.0, 210.5)


def test_marlin_without_its_area() -> None:
    report = read_report(MARLIN)
    assert report.answers("printer") == {"firmware": "marlin"}
    assert "size of its bed" in report.notes[0]


def test_klipper_only_names_itself() -> None:
    report = read_report("// FIRMWARE_NAME:Klipper FIRMWARE_VERSION:v0.12.0-1\nok")
    assert report.answers("printer") == {"firmware": "klipper"}
    assert report.answers("vplotter") == {}  # not a firmware for one


@pytest.mark.parametrize(("start", "name"), [(GRBL_START, "grbl"), (FLUIDNC_START, "fluidnc")])
def test_grbl_settings(start: str, name: str) -> None:
    report = read_report(start + settings())
    assert report.answers("plotter") == {
        "firmware": name,
        "area": (300.0, 200.0),
        "homes": True,
    }
    assert not report.notes


def test_settings_alone_do_not_tell_grbl_from_fluidnc() -> None:
    report = read_report(settings(homing=0))
    assert report.answers("plotter") == {"area": (300.0, 200.0), "homes": False}
    assert "same settings" in report.notes[0]


def test_travel_nothing_checks_is_not_used() -> None:
    report = read_report(GRBL_START + settings(soft=0))
    assert report.answers("plotter") == {"firmware": "grbl", "homes": True}
    assert "300 x 200 mm" in report.notes[0]


def test_old_grbl_explains_each_setting() -> None:
    text = "$20=1 (soft limits, bool)\n$130=250.000 (x max travel, mm)\n$131=150.000 (y max)\n"
    report = read_report(text)
    assert report.size == (250.0, 150.0)
    assert report.homes is None


def test_a_firmware_penpath_does_not_know() -> None:
    report = read_report("FIRMWARE_NAME:RepRapFirmware FIRMWARE_VERSION:3.4")
    assert report.answers("printer") == {}
    assert "RepRapFirmware" in report.notes[0]


def test_a_size_too_small_to_draw_in_is_left_out() -> None:
    assert read_report(GRBL_START + "$20=1\n$130=0.000\n$131=200.000").size is None


@pytest.mark.parametrize("text", ["", "ok", "echo: hello $5 = lunch", "G28\nG1 X10"])
def test_a_text_that_is_no_report(text: str) -> None:
    with pytest.raises(MachineAnswerError, match="M115"):
        read_report(text)


def test_the_answers_make_a_machine() -> None:
    answers = read_report(MARLIN + AREA).answers("printer")
    setup = build_machine({"type": "printer", "name": "mine", **answers})
    assert setup.profile.bed.size_mm == (220.0, 210.5)
    assert "bed" not in setup.assumed
