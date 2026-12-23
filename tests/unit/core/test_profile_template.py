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
    ProfileFileError,
    UnknownProfileError,
    build_gcode,
    gcode_to_strokes,
    list_profile_sources,
    load_profile,
    profile_template,
    save_profile_template,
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


def test_save_creates_the_config_folder_and_lf_file(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "penpath" / "profiles.yaml"

    saved = save_profile_template("servo", "my_plotter", path)

    assert saved == path
    raw = path.read_bytes()
    assert raw.startswith(b"my_plotter:\n")
    assert raw.endswith(b"\n")
    assert b"\r\n" not in raw
    assert load_profile("my_plotter", path).pen == load_profile("servo", path).pen


def test_save_appends_to_an_existing_file_without_dropping_it(tmp_path: Path) -> None:
    path = tmp_path / "profiles.yaml"
    path.write_text(
        profile_template("servo", "first", path).rstrip("\n"), encoding="utf-8", newline="\n"
    )

    save_profile_template("generic", "second", path)

    raw = path.read_bytes()
    assert b"first:\n" in raw
    assert b"\nsecond:\n" in raw
    assert b"\r\n" not in raw
    assert load_profile("first", path).name == "first"
    assert load_profile("second", path).name == "second"


def test_save_keeps_an_existing_crlf_file_loadable(tmp_path: Path) -> None:
    path = tmp_path / "profiles.yaml"
    existing = profile_template("servo", "first", path).replace("\n", "\r\n")
    path.write_bytes(existing.encode("utf-8"))

    save_profile_template("generic", "second", path)

    raw = path.read_bytes()
    assert raw.startswith(existing.encode("utf-8"))
    assert b"second:\n" in raw
    assert b"\r\n" not in raw.split(b"second:\n", 1)[1]
    assert load_profile("first", path).name == "first"
    assert load_profile("second", path).name == "second"


def test_save_refuses_a_name_already_in_the_user_file(tmp_path: Path) -> None:
    path = tmp_path / "profiles.yaml"
    save_profile_template("servo", "p1", path)
    before = path.read_bytes()

    with pytest.raises(ProfileFileError, match="already exists") as excinfo:
        save_profile_template("generic", "p1", path)

    assert str(path) in str(excinfo.value)
    assert path.read_bytes() == before


def test_info_profile_prints_a_copy(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        main,
        ["info", "profile", "servo", "--as", "my_plotter"],
        env={"XDG_CONFIG_HOME": str(tmp_path)},
    )
    assert result.exit_code == 0, result.output
    assert result.output.startswith("my_plotter:\n")
    assert not (tmp_path / "penpath" / "profiles.yaml").exists()


def test_info_profile_save_appends_and_prints_the_path(tmp_path: Path) -> None:
    path = tmp_path / "penpath" / "profiles.yaml"
    result = CliRunner().invoke(
        main,
        ["info", "profile", "servo", "--as", "my_plotter", "--save"],
        env={"XDG_CONFIG_HOME": str(tmp_path)},
    )

    assert result.exit_code == 0, result.output
    assert result.output.strip() == f"Saved profile 'my_plotter' to {path}"
    assert path.is_file()
    assert b"\r\n" not in path.read_bytes()
    assert load_profile("my_plotter", path).name == "my_plotter"

    again = CliRunner().invoke(
        main,
        ["info", "profile", "generic", "--as", "my_plotter", "--save"],
        env={"XDG_CONFIG_HOME": str(tmp_path)},
    )
    assert again.exit_code == 1
    assert "already exists" in again.output
    assert str(path) in again.output


def test_info_profile_unknown_name_fails_with_the_list(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        main, ["info", "profile", "nope"], env={"XDG_CONFIG_HOME": str(tmp_path)}
    )
    assert result.exit_code != 0
    assert "Available: aquila, generic, laser_grbl, marlin_pen, servo, vplotter" in result.output
