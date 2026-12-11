"""Laser profiles: the ``laser`` section, its validation and the G-code it writes."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest
from pydantic import ValidationError

from penpath.core import (
    GcodeLayer,
    InvalidProfileError,
    MachineProfile,
    build_gcode,
    gcode_to_strokes,
    load_profile,
)
from penpath.core.gcode_api import estimate_plot_seconds, gcode
from penpath.core.output.gcode import PEN_DOWN_MARK, FrameSpec, pen_darkness

if TYPE_CHECKING:
    from pathlib import Path

PAGE = (100.0, 100.0)
SQUARE = [(10.0, 10.0), (30.0, 10.0), (30.0, 30.0)]
DASH = [(50.0, 50.0), (60.0, 50.0)]


def _laser(**laser: object) -> MachineProfile:
    return MachineProfile.model_validate(
        {
            "name": "laser_test",
            "bed": {"size_mm": [200.0, 200.0]},
            "feed": {"travel_mm_s": 100.0, "draw_mm_s": 20.0},
            "pen": {"up_code": "M5", "down_code": "M4 S{power}"},
            "laser": {"s_max": 1000, "power_pct": [20, 60]} | laser,
            "gcode": {
                "start": "G21\nG90\nM5",
                "end": "M5\nG0 X0 Y0 F{feed_travel}",
                "layer_start": "; {pen} {power_pct}% S{power} of {s_max} F{feed_draw}",
            },
        }
    )


def _data(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "name": "bad",
        "bed": {"size_mm": [200.0, 200.0]},
        "feed": {"travel_mm_s": 100.0, "draw_mm_s": 20.0},
        "pen": {"up_code": "M5", "down_code": "M4 S{power}"},
        "laser": {"power_pct": [20, 60]},
    }
    return data | overrides


def _layers() -> list[GcodeLayer]:
    return [
        GcodeLayer("grey", [SQUARE], "#888888"),
        GcodeLayer("black", [DASH, [(70.0, 70.0), (80.0, 80.0)]], "#000000"),
    ]


def _body(profile: MachineProfile | None = None, **kwargs: object) -> list[str]:
    text = build_gcode(_layers(), profile or _laser(), PAGE, **kwargs)  # type: ignore[arg-type]
    return text.splitlines()


class TestDarkness:
    @pytest.mark.parametrize(
        ("color", "expected"),
        [("#000000", 1.0), ("#ffffff", 0.0), ("black", 1.0), (None, 1.0), ("nonsense", 1.0)],
    )
    def test_ends_and_unknown_colours(self, color: str | None, expected: float) -> None:
        assert pen_darkness(color) == pytest.approx(expected)

    def test_mid_grey_is_about_half_dark(self) -> None:
        assert 0.4 < pen_darkness("#888888") < 0.5
        assert pen_darkness("#444444") > pen_darkness("#888888")


class TestGcode:
    def test_every_travel_has_the_beam_off(self) -> None:
        body = _body()
        beam_on = False
        for line in body:
            if line.startswith("M4"):
                beam_on = True
            elif line == "M5":
                beam_on = False
            elif line.startswith("G0"):
                assert not beam_on, line
        assert not beam_on
        assert body[-2:] == ["M5", "G0 X0 Y0 F6000"]

    def test_each_layer_burns_at_its_pen_darkness(self) -> None:
        body = _body()
        grey = round(1000 * (20 + 40 * pen_darkness("#888888")) / 100)
        grey_at = body.index("; layer 1/2 pen=grey")
        black_at = body.index("; layer 2/2 pen=black")
        assert {line for line in body[grey_at:black_at] if line.startswith("M4")} == {f"M4 S{grey}"}
        assert [line for line in body[black_at:] if line.startswith("M4")] == ["M4 S600"] * 2
        assert body[black_at + 1] == "; black 60.0% S600 of 1000 F1200"

    def test_no_pauses_pen_changes_or_z_moves(self) -> None:
        body = _body()
        assert not [line for line in body if re.match(r"^(M0|M25|M117)\b", line)]
        assert not [line for line in body if " Z" in line or line.startswith("G28")]
        assert "; pen change" not in body

    def test_header_names_the_laser(self) -> None:
        assert _body()[0].endswith("lift=laser s_max=1000")

    def test_pen_entry_overrides_power_and_speed(self) -> None:
        profile = _laser(pens={"grey": {"power_pct": 45, "draw_mm_s": 10.0}})
        body = _body(profile)
        start = body.index("; layer 1/2 pen=grey")
        assert body[start + 1] == "; grey 45.0% S450 of 1000 F600"
        down = body.index(f"; {PEN_DOWN_MARK}", start)
        assert body[down + 1] == "M4 S450"
        assert body[down + 2].endswith(" F600")
        black_start = body.index("; layer 2/2 pen=black")
        assert body[black_start + 1].endswith("F1200")

    def test_frame_uses_its_pen_power(self) -> None:
        body = _body(frame=FrameSpec(margin_mm=0.0, pen="black"))
        frame = body.index("; frame pen=black")
        assert body[frame + 1 : frame + 5] == [
            "; penpath pen up",
            "M5",
            "G0 X0.000 Y98.000 F6000",
            "; penpath pen down",
        ]
        assert body[frame + 5] == "M4 S600"

    def test_preview_follows_the_beam(self) -> None:
        text = build_gcode(_layers(), _laser(), PAGE)
        strokes = gcode_to_strokes(text, PAGE, _laser())
        assert len(strokes) == 3

    def test_unknown_colour_burns_at_the_darkest_power(self) -> None:
        text = build_gcode([GcodeLayer("ink", [SQUARE])], _laser(), PAGE)
        assert "M4 S600" in text.splitlines()

    def test_pen_profiles_are_unchanged_by_layer_colour(self) -> None:
        profile = load_profile("generic")
        coloured = build_gcode(_layers(), profile, PAGE)
        plain = build_gcode(
            [GcodeLayer(layer.pen, layer.polylines) for layer in _layers()], profile, PAGE
        )
        assert coloured == plain


class TestTemplate:
    def test_builtin_loads_and_writes_laser_gcode(self) -> None:
        profile = load_profile("laser_grbl")
        assert profile.laser is not None
        assert profile.pen_change.mode == "none"
        body = build_gcode(_layers(), profile, PAGE).splitlines()
        assert "$32=1" in "\n".join(body[:3])
        assert "M4 S600" in body
        assert body[-2:] == ["M5", "G0 X0 Y0 F6000"]

    def test_api_writes_a_svg_with_two_greys(self, tmp_path: Path) -> None:
        svg = tmp_path / "two.svg"
        svg.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" '
            'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
            'width="100mm" height="100mm" viewBox="0 0 100 100">'
            '<g inkscape:groupmode="layer" id="l1" inkscape:label="light">'
            '<polyline points="10,10 30,10" fill="none" stroke="#aaaaaa"/></g>'
            '<g inkscape:groupmode="layer" id="l2" inkscape:label="dark">'
            '<polyline points="10,20 30,20" fill="none" stroke="#000000"/></g>'
            "</svg>",
            encoding="utf-8",
        )
        result = gcode(svg, profile="laser_grbl")
        powers = [line for line in result.text.splitlines() if line.startswith("M4")]
        assert powers[-1] == "M4 S600"
        assert len(set(powers)) == 2
        assert powers[0] < powers[-1]

    def test_time_uses_a_pen_speed(self) -> None:
        profile = _laser(pens={"black": {"draw_mm_s": 10.0}})
        layers = [GcodeLayer("black", [[(0.0, 0.0), (100.0, 0.0)]])]
        total = {"drawing_length_mm": 140.0, "pen_up_travel_mm": 0.0, "num_strokes": 2}
        assert estimate_plot_seconds(profile, total, layers) == pytest.approx(10.0 + 2.0)  # type: ignore[arg-type]


class TestValidation:
    @pytest.mark.parametrize(
        ("overrides", "message"),
        [
            ({"laser": {"power_pct": [0, 60]}}, "greater than 0"),
            ({"laser": {"power_pct": [20, 120]}}, "less than or equal to 100"),
            ({"laser": {"power_pct": [70, 60]}}, "70 must not be above 60"),
            ({"laser": {"power_pct": [20, 60], "s_max": 0}}, "greater than 0"),
            ({"laser": {"power_pct": [0.01, 60], "s_max": 10}}, "rounds to S0"),
            (
                {"laser": {"power_pct": [20, 60], "pens": {"x": {"power_pct": 0.01}}}},
                "laser.pens.x.power_pct 0.01% of s_max 1000 rounds to S0",
            ),
            ({"laser": {"power_pct": [20, 60], "pens": {"x": {}}}}, "needs power_pct"),
            ({"laser": {"power_pct": [20, 60], "power": 5}}, "Extra inputs"),
            ({"pen": {"z_up": 5.0, "z_down": 0.0}}, "switches the beam with pen.up_code"),
            (
                {"pen": {"up_code": "M5", "down_code": "M4 S{power}", "z_up": 5.0, "z_down": 0.0}},
                "never moves Z",
            ),
            (
                {"pen_change": {"mode": "between", "steps": [{"z": "up"}]}},
                "never moves Z",
            ),
            ({"pen": {"up_code": "M5", "down_code": "M4 S800"}}, "must set the beam power"),
        ],
    )
    def test_rejects_impossible_laser_values(
        self, overrides: dict[str, object], message: str
    ) -> None:
        with pytest.raises(ValidationError, match=re.escape(message)):
            MachineProfile.model_validate(_data(**overrides))

    def test_power_placeholder_needs_a_laser_section(self) -> None:
        data = _data(pen={"up_code": "M5", "down_code": "M3 S{power}"})
        del data["laser"]
        with pytest.raises(ValidationError, match=r"pen.down_code uses \{power\}"):
            MachineProfile.model_validate(data)

    def test_user_file_error_names_the_key(self, tmp_path: Path) -> None:
        path = tmp_path / "profiles.yaml"
        path.write_text(
            "my_laser:\n"
            "  bed: {size_mm: [200, 200]}\n"
            "  feed: {travel_mm_s: 100, draw_mm_s: 20}\n"
            "  pen: {up_code: M5, down_code: 'M4 S{power}'}\n"
            "  laser: {power_pct: [20, 150]}\n",
            encoding="utf-8",
        )
        with pytest.raises(InvalidProfileError, match=r"laser\.power_pct\.1"):
            load_profile("my_laser", path)
