"""Copying a machine profile into the user's profiles.yaml."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import pytest
from click.testing import CliRunner

from penpath.cli.main import main
from penpath.core import (
    GcodeLayer,
    InvalidProfileError,
    UnknownProfileError,
    build_gcode,
    gcode_to_strokes,
    list_profile_sources,
    load_profile,
    profile_template,
)

if TYPE_CHECKING:
    from pathlib import Path

BUILTINS = sorted(name for name, source in list_profile_sources().items() if source == "built-in")


@pytest.mark.parametrize("name", BUILTINS)
def test_builtin_copy_loads_as_the_same_machine(name: str, tmp_path: Path) -> None:
    path = tmp_path / "profiles.yaml"
    path.write_text(profile_template(name, "mine", path), encoding="utf-8")

    copy = load_profile("mine", path)

    assert copy.name == "mine"
    assert copy.model_dump(exclude={"name"}) == load_profile(name, path).model_dump(
        exclude={"name"}
    )


def test_builtin_copy_keeps_the_file_comments(tmp_path: Path) -> None:
    text = profile_template("marlin_pen", "my_printer", tmp_path / "none.yaml")
    assert text.startswith("my_printer:\n  # ")
    assert "  name: my_printer\n" in text
    assert "# your printer's bed" in text


def test_user_profile_copy_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "profiles.yaml"
    path.write_text(profile_template("servo", "first", path), encoding="utf-8")
    with path.open("a", encoding="utf-8") as handle:
        handle.write(profile_template("first", "second", path))

    assert load_profile("second", path).pen == load_profile("servo", path).pen


def test_unknown_or_empty_names_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "none.yaml"
    with pytest.raises(UnknownProfileError, match="Unknown profile 'nope'"):
        profile_template("nope", None, path)
    with pytest.raises(InvalidProfileError, match="must not be empty"):
        profile_template("generic", " ", path)


@pytest.mark.parametrize("name", BUILTINS)
def test_every_builtin_writes_gcode_that_previews_as_drawn(name: str) -> None:
    profile = load_profile(name)
    points = [(20.0, 20.0), (60.0, 20.0), (60.0, 50.0)]
    page = (120.0, 120.0)

    text = build_gcode([GcodeLayer("black", [points])], profile, page)
    strokes = gcode_to_strokes(text, page, profile)

    # A landing ramp adds points where Z reaches the paper; the corners stay.
    assert len(strokes) == 1
    drawn = iter(strokes[0].polyline)
    for x, y in points:
        assert any(math.dist((x, y), point) < 1e-3 for point in drawn), (x, y)


def test_info_profile_prints_a_copy(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        main,
        ["info", "profile", "servo", "--as", "my_plotter"],
        env={"XDG_CONFIG_HOME": str(tmp_path)},
    )
    assert result.exit_code == 0, result.output
    assert result.output.startswith("my_plotter:\n")


def test_info_profile_unknown_name_fails_with_the_list(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        main, ["info", "profile", "nope"], env={"XDG_CONFIG_HOME": str(tmp_path)}
    )
    assert result.exit_code != 0
    assert "Available: aquila, generic, laser_grbl, marlin_pen, servo" in result.output
