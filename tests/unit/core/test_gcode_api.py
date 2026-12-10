"""Unit tests for the public ``gcode()`` API."""

from __future__ import annotations

from pathlib import Path

import pytest

import penpath
from penpath.api import gcode as api_gcode
from penpath.core import (
    GcodeError,
    GcodeInputError,
    GcodeOriginOutsideError,
    GcodeOutputError,
    GcodePlacementError,
    GcodeResult,
    PointOutsideBedError,
    ProfileFileError,
    UnknownProfileError,
    gcode,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
SIMPLE_SVG = FIXTURES / "svg" / "gcode" / "simple.svg"
AQUILA_SVG = FIXTURES / "svg" / "gcode" / "aquila_card.svg"
GOLDEN = (FIXTURES / "golden" / "gcode" / "generic.gcode").read_text(encoding="utf-8")


def test_public_exports_expose_gcode_and_result() -> None:
    assert penpath.gcode is gcode
    assert penpath.api.gcode is api_gcode
    assert penpath.GcodeResult is GcodeResult


def test_gcode_returns_the_same_text_as_the_cli_golden() -> None:
    result = gcode(SIMPLE_SVG, profile="generic")

    assert isinstance(result, GcodeResult)
    assert result.text == GOLDEN
    assert result.output_path is None


def test_gcode_writes_only_when_output_is_given(tmp_path: Path) -> None:
    destination = tmp_path / "nested" / "card.gcode"

    result = gcode(SIMPLE_SVG, profile="generic", output=destination)

    assert result.output_path == destination
    assert destination.read_text(encoding="utf-8") == result.text
    assert gcode(SIMPLE_SVG, profile="generic").output_path is None


def test_gcode_summary_describes_the_emitted_geometry() -> None:
    result = gcode(
        AQUILA_SVG,
        profile="aquila",
        place="center",
        frame=True,
        frame_pause=True,
    )

    assert result.profile_name == "aquila"
    assert result.bed_size_mm == (220.0, 220.0)
    assert result.layers == 1
    assert result.frame_requested is True
    assert result.shifted is False
    assert result.placement.place == "center"
    assert result.machine_cost["num_strokes"] >= 2
    assert result.machine_cost["drawing_length_mm"] > 0
    assert result.estimated_seconds > 0
    assert result.fit_result is not None
    assert result.fit_result.frame is not None
    (x_min, y_min), (x_max, y_max) = result.page_bounds_pen
    assert 0 <= x_min < x_max <= 220
    assert 0 <= y_min < y_max <= 220


def test_gcode_no_fit_outside_the_bed_raises_point_outside_bed() -> None:
    with pytest.raises(PointOutsideBedError, match="usable area") as exc_info:
        gcode(AQUILA_SVG, profile="aquila", at=(300.0, 0.0), fit=False)

    assert isinstance(exc_info.value, GcodeOriginOutsideError)
    assert "choose a different placement" in str(exc_info.value)
    assert "Pass --fit" not in str(exc_info.value)


def test_gcode_unknown_profile_raises_with_available_names() -> None:
    with pytest.raises(UnknownProfileError, match="Unknown profile"):
        gcode(SIMPLE_SVG, profile="nope")


def test_gcode_missing_profile_raises_with_a_fix() -> None:
    with pytest.raises(GcodeError, match="profile is required") as exc_info:
        gcode(SIMPLE_SVG)

    assert "generic" in str(exc_info.value)


def test_gcode_missing_profiles_file_raises_profile_error(tmp_path: Path) -> None:
    missing = tmp_path / "missing.yaml"

    with pytest.raises(ProfileFileError, match="no such file"):
        gcode(SIMPLE_SVG, profile="generic", profiles_path=missing)


def test_gcode_unreadable_input_raises_input_error(tmp_path: Path) -> None:
    empty = tmp_path / "empty.svg"
    empty.write_text('<svg width="10mm" height="10mm"/>', encoding="utf-8")

    with pytest.raises(GcodeInputError, match="No pen strokes found"):
        gcode(empty, profile="generic")


def test_gcode_place_with_at_raises_placement_error() -> None:
    with pytest.raises(GcodePlacementError, match="not both"):
        gcode(SIMPLE_SVG, profile="generic", place="center", at=(20.0, 10.0))


def test_gcode_unwritable_output_raises_output_error(tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("occupied", encoding="utf-8")

    with pytest.raises(GcodeOutputError, match="Could not write G-code"):
        gcode(SIMPLE_SVG, profile="generic", output=blocker / "card.gcode")


def test_gcode_unwritable_output_carries_the_result_for_warnings(tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("occupied", encoding="utf-8")

    with pytest.raises(GcodeOutputError) as exc_info:
        gcode(AQUILA_SVG, profile="aquila", at=(300.0, 0.0), output=blocker / "card.gcode")

    assert exc_info.value.result is not None
    assert exc_info.value.result.shifted
    assert exc_info.value.result.requested_origin_mm == (300.0, 0.0)
