"""Command-driven pen lifts (servo or solenoid): profile, G-code and preview."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from penpath.core import (
    GcodeLayer,
    MachineProfile,
    build_gcode,
    gcode_to_strokes,
    load_profile,
)
from penpath.core.gcode_api import estimate_plot_seconds
from penpath.core.output.gcode import PEN_DOWN_MARK, PEN_UP_MARK

UP = "M3 S30\nG4 P0.15"
DOWN = "M3 S90\nG4 P0.15"


def _servo(**overrides: object) -> MachineProfile:
    return MachineProfile.model_validate(
        {
            "name": "servo_test",
            "bed": {"size_mm": [100.0, 100.0]},
            "feed": {"travel_mm_s": 60.0, "draw_mm_s": 30.0},
            "pen": {"up_code": UP, "down_code": DOWN} | overrides,
            "gcode": {"start": "G21\nG90", "end": "M2"},
            "pen_change": {"mode": "between", "steps": [{"z": "up"}, {"pause": "Pen {pen}"}]},
        }
    )


def _pen_data(**pen: object) -> dict[str, object]:
    return {
        "name": "bad",
        "bed": {"size_mm": [100.0, 100.0]},
        "feed": {"travel_mm_s": 60.0, "draw_mm_s": 30.0},
        "pen": pen,
    }


class TestProfile:
    def test_commands_alone_are_a_valid_lift(self) -> None:
        profile = _servo()
        assert profile.pen.uses_commands
        assert profile.pen.z_up is None

    def test_z_heights_alone_are_a_valid_lift(self) -> None:
        profile = load_profile("generic")
        assert not profile.pen.uses_commands

    @pytest.mark.parametrize(
        ("pen", "message"),
        [
            ({}, "z_up and z_down .* or up_code and down_code"),
            ({"up_code": "M5"}, "up_code and pen.down_code must be set together"),
            ({"z_up": 5.0}, "z_up and pen.z_down must be set together"),
            (
                {"up_code": "M5", "down_code": "M3", "z_touch": 1.0},
                "z_touch and pen.z_hover need pen.z_up and pen.z_down",
            ),
            (
                {
                    "up_code": "M5",
                    "down_code": "M3",
                    "z_up": 5.0,
                    "z_down": 0.0,
                    "z_touch": 1.0,
                    "z_hover": 2.0,
                    "ramp_mm": 1.0,
                },
                "ramp_mm needs a Z-axis lift",
            ),
        ],
    )
    def test_rejects_incomplete_or_conflicting_lifts(
        self, pen: dict[str, object], message: str
    ) -> None:
        with pytest.raises(ValidationError, match=message):
            MachineProfile.model_validate(_pen_data(**pen))


class TestGcode:
    def test_strokes_use_the_codes_and_no_z(self) -> None:
        text = build_gcode([GcodeLayer("ink", [[(1.0, 1.0), (5.0, 1.0)]])], _servo(), (10.0, 10.0))
        body = text.splitlines()
        assert "lift=commands" in body[0]
        assert not [line for line in body if " Z" in line]
        down = body.index(f"; {PEN_DOWN_MARK}")
        assert body[down + 1 : down + 3] == DOWN.splitlines()
        assert body[down + 3].startswith("G1 X5.000")
        assert body.count(f"; {PEN_UP_MARK}") == 2  # before travel and after the stroke

    def test_a_tap_lowers_and_raises_with_the_codes(self) -> None:
        text = build_gcode([GcodeLayer("ink", [[(2.0, 2.0), (2.0, 2.0)]])], _servo(), (10.0, 10.0))
        body = text.splitlines()
        travel = next(i for i, line in enumerate(body) if line.startswith("G0 X"))
        assert body[travel + 1] == f"; {PEN_DOWN_MARK}"
        assert f"; {PEN_UP_MARK}" in body[travel + 2 :]

    def test_pen_change_z_up_step_uses_the_up_code(self) -> None:
        layers = [
            GcodeLayer("red", [[(1.0, 1.0), (2.0, 1.0)]]),
            GcodeLayer("blue", [[(3.0, 1.0), (4.0, 1.0)]]),
        ]
        body = build_gcode(layers, _servo(), (10.0, 10.0)).splitlines()
        change = body.index("; pen change")
        assert body[change + 1] == f"; {PEN_UP_MARK}"
        assert body[change + 2 : change + 4] == UP.splitlines()
        assert body[change + 4] == "M0 Pen blue"

    def test_codes_fill_placeholders(self) -> None:
        profile = _servo(down_code="M3 S{feed_draw}")
        text = build_gcode([GcodeLayer("ink", [[(1.0, 1.0), (5.0, 1.0)]])], profile, (10.0, 10.0))
        assert "M3 S1800" in text.splitlines()

    def test_time_estimate_has_no_z_time(self) -> None:
        total = {"drawing_length_mm": 30.0, "pen_up_travel_mm": 60.0, "num_strokes": 3}
        assert estimate_plot_seconds(_servo(), total) == pytest.approx(30.0 / 30.0 + 60.0 / 60.0)


class TestPreview:
    def test_preview_follows_the_pen_marks(self) -> None:
        points = [(1.0, 1.0), (5.0, 1.0), (5.0, 4.0)]
        other = [(7.0, 7.0), (8.0, 8.0)]
        profile = _servo()
        text = build_gcode([GcodeLayer("ink", [points, other])], profile, (10.0, 10.0))

        strokes = gcode_to_strokes(text, (10.0, 10.0), profile)

        assert [stroke.polyline for stroke in strokes] == [points, other]
