"""``penpath suggest`` from the command line (#254)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from click.testing import CliRunner
from PIL import Image

from penpath.cli.main import main
from penpath.core.convert import draw_project
from penpath.core.suggest import suggest

FACE = Path(__file__).parents[1] / "fixtures" / "images" / "reference" / "face.jpg"


@pytest.fixture
def photo(tmp_path: Path) -> Path:
    path = tmp_path / "face.png"
    with Image.open(FACE) as image:
        image.resize((160, 200)).save(path)
    return path


def _run(*args: str) -> str:
    result = CliRunner().invoke(main, list(args), catch_exceptions=False)
    assert result.exit_code == 0, result.output
    return result.stdout


def test_prints_five_commands_with_reasons(photo: Path) -> None:
    lines = _run("suggest", str(photo), "--no-models").splitlines()
    assert sum(line.startswith("penpath convert ") for line in lines) == 5
    assert all(not line or line.startswith(("#", "penpath ")) for line in lines)
    assert "subject was not looked for" in lines[1]
    assert not list(photo.parent.glob("*_suggestions.png"))


@pytest.mark.parametrize("index", range(5))
def test_the_printed_command_draws_the_suggested_project(photo: Path, index: int) -> None:
    """The sheet draws ``project()``, the user runs the command: they must agree."""
    answer = json.loads(_run("suggest", str(photo), "--no-models", "--json"))
    suggestion = suggest(photo, models=False).suggestions[index]
    arguments = answer["suggestions"][index]["arguments"]
    # A small page instead of A4 (the last --paper wins) keeps this quick.
    _run(*arguments, "--paper", "60x75", "--no-vpype", "--quiet")
    written = Path(arguments[3])
    expected = written.with_name("expected.svg")
    project = replace(suggestion, paper="60x75").project(photo, expected)
    draw_project(project).to_svg(expected, use_vpype=False)
    assert written.read_bytes() == expected.read_bytes()


def test_output_draws_the_sheet(photo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sheet = photo.with_name("sheet.png")
    monkeypatch.setattr(
        "penpath.cli.commands.suggest.render_suggestions",
        lambda *_args: (Image.new("RGB", (30, 20)), {2: "ValueError: broken"}),
    )
    result = CliRunner().invoke(main, ["suggest", str(photo), "--no-models", "-o", str(sheet)])
    assert result.exit_code == 0
    assert sheet.exists()
    assert "Suggestion 2 failed" in result.stderr
    assert "failed" not in result.stdout
    CliRunner().invoke(main, ["suggest", str(photo), "--no-models", "--render"])
    assert photo.with_name("face_suggestions.png").exists()


def test_unreadable_photo_is_a_clear_error(tmp_path: Path) -> None:
    bad = tmp_path / "bad.jpg"
    bad.write_text("not a photo")
    result = CliRunner().invoke(main, ["suggest", str(bad), "--no-models"])
    assert result.exit_code == 1
    assert "Could not load image" in result.output
