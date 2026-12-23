"""End-to-end tests for penpath CLI."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import click
import pytest
from click.testing import CliRunner
from PIL import Image

from penpath.cli.commands.config_cmd import _editor_argv, _resolve_program
from penpath.cli.main import main


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.fixture
def temp_config_dir(monkeypatch: pytest.MonkeyPatch) -> Path:
    with tempfile.TemporaryDirectory() as tmpdir:
        config_dir = Path(tmpdir) / "penpath"
        config_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(config_dir.parent))
        yield config_dir


@pytest.fixture
def test_image(tmp_path: Path) -> Path:
    """Create a simple test image."""
    img_path = tmp_path / "test_input.png"
    img = Image.new("RGB", (100, 100), "white")
    pixels = img.load()
    for y in range(100):
        for x in range(100):
            val = int(255 * (1 - (x + y) / 200))
            if 25 < x < 75 and 25 < y < 75:
                val = int(val * 0.3)
            pixels[x, y] = (val, val, val)
    img.save(img_path)
    return img_path


_USER_PROFILE = (
    "  bed:\n"
    "    size_mm: [300.0, 210.0]\n"
    "  feed:\n"
    "    travel_mm_s: 80.0\n"
    "    draw_mm_s: 30.0\n"
    "    z_mm_s: 12.0\n"
    "  pen:\n"
    "    z_up: 6.0\n"
    "    z_down: 0.5\n"
)


class TestCLI:
    def test_help(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["--help"])
        assert result.exit_code == 0
        assert "penpath" in result.output
        assert "config" in result.output

    def test_version(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["--version"])
        assert result.exit_code == 0
        assert "penpath" in result.output
        assert "0.4.0" in result.output

    def test_no_args_shows_help(self, runner: CliRunner) -> None:
        result = runner.invoke(main, [])
        assert result.exit_code == 0
        assert "Usage:" in result.output

    def test_config_show(self, runner: CliRunner, temp_config_dir: Path) -> None:
        result = runner.invoke(main, ["config", "show"])
        assert result.exit_code == 0
        assert "Config file:" in result.output
        assert "Default pen: fine" in result.output
        assert "Default paper: a4" in result.output
        assert "Pens:" in result.output
        assert "Papers:" in result.output

    def test_config_show_with_custom_path(self, runner: CliRunner, temp_config_dir: Path) -> None:
        config_path = temp_config_dir / "custom.toml"
        config_path.write_text("""
default_pen = "bold"
default_paper = "a3"
""")
        result = runner.invoke(main, ["config", "show", "--path", str(config_path)])
        assert result.exit_code == 0
        assert "Default pen: bold" in result.output
        assert "Default paper: a3" in result.output

    def test_config_init(self, runner: CliRunner, temp_config_dir: Path) -> None:
        config_path = temp_config_dir / "config.toml"
        result = runner.invoke(main, ["config", "init", "--path", str(config_path)])
        assert result.exit_code == 0
        assert config_path.exists()
        assert "Created config file" in result.output

    def test_config_init_existing_without_force(
        self, runner: CliRunner, temp_config_dir: Path
    ) -> None:
        config_path = temp_config_dir / "config.toml"
        config_path.write_text("default_pen = 'fine'")
        result = runner.invoke(main, ["config", "init", "--path", str(config_path)], input="n\n")
        assert result.exit_code == 1
        assert "Overwrite" in result.output

    def test_config_init_existing_with_force(
        self, runner: CliRunner, temp_config_dir: Path
    ) -> None:
        config_path = temp_config_dir / "config.toml"
        config_path.write_text("default_pen = 'fine'")
        result = runner.invoke(main, ["config", "init", "--path", str(config_path), "--force"])
        assert result.exit_code == 0
        assert "Created config file" in result.output

    def test_config_path(self, runner: CliRunner, temp_config_dir: Path) -> None:
        result = runner.invoke(main, ["config", "path"])
        assert result.exit_code == 0
        assert str(temp_config_dir / "config.toml") in result.output

    def test_config_edit_creates_if_missing(
        self, runner: CliRunner, temp_config_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config_path = temp_config_dir / "config.toml"
        monkeypatch.setenv("EDITOR", "touch")
        result = runner.invoke(main, ["config", "edit", "--path", str(config_path)], input="y\n")
        assert result.exit_code == 0
        assert config_path.exists()

    def test_config_edit_existing(
        self, runner: CliRunner, temp_config_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config_path = temp_config_dir / "config.toml"
        config_path.write_text("default_pen = 'fine'")
        monkeypatch.setenv("EDITOR", "touch")
        result = runner.invoke(main, ["config", "edit", "--path", str(config_path)])
        assert result.exit_code == 0

    def test_config_edit_editor_precedence(
        self, runner: CliRunner, temp_config_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """VISUAL wins over EDITOR; the platform default is the last resort."""
        config_path = temp_config_dir / "config.toml"
        config_path.write_text("default_pen = 'fine'")
        calls: list[list[str]] = []

        def fake_run(cmd: list[str], **kwargs: object) -> None:
            calls.append(cmd)

        monkeypatch.setattr(subprocess, "run", fake_run)
        monkeypatch.setattr(shutil, "which", lambda _name: None)  # keep names as typed

        monkeypatch.setenv("VISUAL", "myvisual")
        monkeypatch.setenv("EDITOR", "myeditor")
        runner.invoke(main, ["config", "edit", "--path", str(config_path)])
        assert calls[-1] == ["myvisual", str(config_path)]

        monkeypatch.delenv("VISUAL")
        runner.invoke(main, ["config", "edit", "--path", str(config_path)])
        assert calls[-1] == ["myeditor", str(config_path)]

        monkeypatch.delenv("EDITOR")
        runner.invoke(main, ["config", "edit", "--path", str(config_path)])
        assert calls[-1][0] in ("vi", "notepad")
        assert calls[-1][1:] == [str(config_path)]

    def test_config_edit_splits_editor_arguments(
        self, runner: CliRunner, temp_config_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """EDITOR="code --wait" runs code with --wait, not a program of that name (#325)."""
        config_path = temp_config_dir / "config.toml"
        config_path.write_text("default_pen = 'fine'")
        calls: list[list[str]] = []

        def fake_run(cmd: list[str], **kwargs: object) -> None:
            calls.append(cmd)

        monkeypatch.setattr(subprocess, "run", fake_run)
        monkeypatch.setattr(shutil, "which", lambda _name: None)  # keep names as typed
        monkeypatch.delenv("VISUAL", raising=False)
        monkeypatch.setenv("EDITOR", "code --wait")

        result = runner.invoke(main, ["config", "edit", "--path", str(config_path)])

        assert result.exit_code == 0
        assert calls[-1] == ["code", "--wait", str(config_path)]

    def test_config_edit_quoted_editor_name(
        self, runner: CliRunner, temp_config_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A quoted program name with a space stays one argument."""
        config_path = temp_config_dir / "config.toml"
        config_path.write_text("default_pen = 'fine'")
        calls: list[list[str]] = []

        def fake_run(cmd: list[str], **kwargs: object) -> None:
            calls.append(cmd)

        monkeypatch.setattr(subprocess, "run", fake_run)
        monkeypatch.setattr(shutil, "which", lambda _name: None)  # keep names as typed
        monkeypatch.delenv("VISUAL", raising=False)
        monkeypatch.setenv("EDITOR", '"my editor" --wait')

        result = runner.invoke(main, ["config", "edit", "--path", str(config_path)])

        assert result.exit_code == 0
        assert calls[-1] == ["my editor", "--wait", str(config_path)]

    def test_config_edit_windows_keeps_quoted_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """On Windows the quoted program path is one argument, backslashes intact."""
        monkeypatch.setattr(os, "name", "nt")
        editor = r'"C:\Program Files\Notepad++\notepad++.exe" -n'

        assert _editor_argv(editor) == [r"C:\Program Files\Notepad++\notepad++.exe", "-n"]

    def test_editor_argv_on_posix(self) -> None:
        assert _editor_argv("code --wait") == ["code", "--wait"]
        assert _editor_argv('"my editor" --wait') == ["my editor", "--wait"]
        assert _editor_argv("   ") == []

    def test_config_edit_passes_arguments_to_a_real_editor(
        self,
        runner: CliRunner,
        temp_config_dir: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """End to end: the arguments and the config path reach the editor."""
        config_path = temp_config_dir / "config.toml"
        config_path.write_text("default_pen = 'fine'")
        script = tmp_path / "editor.py"
        recorded = tmp_path / "argv.txt"
        script.write_text(
            "import sys\n"
            "from pathlib import Path\n"
            "Path(sys.argv[1]).write_text(repr(sys.argv[2:]))\n"
        )
        monkeypatch.delenv("VISUAL", raising=False)
        monkeypatch.setenv("EDITOR", f'"{sys.executable}" "{script}" "{recorded}"')

        result = runner.invoke(main, ["config", "edit", "--path", str(config_path)])

        assert result.exit_code == 0
        assert recorded.read_text() == repr([str(config_path)])

    def test_config_edit_rejects_an_empty_editor(
        self, runner: CliRunner, temp_config_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config_path = temp_config_dir / "config.toml"
        config_path.write_text("default_pen = 'fine'")
        monkeypatch.delenv("VISUAL", raising=False)
        monkeypatch.setenv("EDITOR", "   ")

        result = runner.invoke(main, ["config", "edit", "--path", str(config_path)])

        assert result.exit_code != 0
        assert "VISUAL/EDITOR is empty" in result.output

    def test_config_edit_unbalanced_quote_is_a_clear_error(
        self, runner: CliRunner, temp_config_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A missing closing quote ends with a message, not a traceback (#325)."""
        config_path = temp_config_dir / "config.toml"
        config_path.write_text("default_pen = 'fine'")
        monkeypatch.setenv("VISUAL", 'code "--wait')

        result = runner.invoke(main, ["config", "edit", "--path", str(config_path)])

        assert result.exit_code != 0
        assert not isinstance(result.exception, ValueError)
        assert "could not be read" in result.output
        assert "Check its quotes" in result.output

    def test_resolve_program_uses_which_on_windows_only(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """On Windows a ``.cmd`` shim on PATH is found; the name stays if nothing is (#325)."""
        found = {"code": r"C:\Tools\code.cmd"}
        monkeypatch.setattr(shutil, "which", found.get)

        monkeypatch.setattr(os, "name", "nt")
        assert _resolve_program("code") == r"C:\Tools\code.cmd"
        assert _resolve_program("missing") == "missing"

        monkeypatch.setattr(os, "name", "posix")
        assert _resolve_program("code") == "code"

    def test_config_edit_not_found_names_the_original_program(
        self, runner: CliRunner, temp_config_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config_path = temp_config_dir / "config.toml"
        config_path.write_text("default_pen = 'fine'")
        monkeypatch.setenv("VISUAL", "penpath-no-such-editor --wait")

        result = runner.invoke(main, ["config", "edit", "--path", str(config_path)])

        assert result.exit_code != 0
        assert "Editor 'penpath-no-such-editor' not found" in result.output

    @pytest.mark.skipif(
        sys.platform != "win32", reason="PATHEXT lookup of .cmd shims is Windows-only"
    )
    def test_config_edit_runs_a_cmd_shim_from_path_on_windows(
        self,
        runner: CliRunner,
        temp_config_dir: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """EDITOR="fakeedit --wait" finds fakeedit.cmd on PATH, like VS Code's code.cmd (#325)."""
        config_path = temp_config_dir / "config.toml"
        config_path.write_text("default_pen = 'fine'")
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        script = tmp_path / "editor.py"
        recorded = tmp_path / "argv.txt"
        script.write_text(
            "import sys\n"
            "from pathlib import Path\n"
            "Path(sys.argv[1]).write_text(repr(sys.argv[2:]))\n"
        )
        (bin_dir / "fakeedit.cmd").write_text(f'@"{sys.executable}" "{script}" "{recorded}" %*\r\n')
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setenv("VISUAL", "fakeedit --wait")

        result = runner.invoke(main, ["config", "edit", "--path", str(config_path)])

        assert result.exit_code == 0, result.output
        assert recorded.read_text() == repr(["--wait", str(config_path)])


class TestConvertCommand:
    """Tests for the convert command."""

    def test_convert_basic(self, runner: CliRunner, test_image: Path, tmp_path: Path) -> None:
        """Test basic convert command with --no-vpype."""
        output_path = tmp_path / "output.svg"
        args = ["convert", str(test_image), "-o", str(output_path), "--no-vpype"]
        result = runner.invoke(main, args)
        assert result.exit_code == 0
        assert output_path.exists()
        assert "SVG saved to:" in result.output

        # Verify SVG content
        svg_content = output_path.read_text()
        assert "<svg" in svg_content
        assert "</svg>" in svg_content
        assert 'viewBox="0 0 210 297"' in svg_content
        assert 'id="layer1"' in svg_content  # Layer for the used pen

    def test_convert_positional_output(
        self, runner: CliRunner, test_image: Path, tmp_path: Path
    ) -> None:
        """The optional positional OUTPUT_PATH writes the SVG at the given path."""
        output_path = tmp_path / "positional.svg"
        result = runner.invoke(main, ["convert", str(test_image), str(output_path), "--no-vpype"])
        assert result.exit_code == 0
        assert output_path.exists()
        svg_content = output_path.read_text()
        assert "<svg" in svg_content
        assert "</svg>" in svg_content

    def test_convert_positional_and_option_land_on_same_file(
        self, runner: CliRunner, test_image: Path, tmp_path: Path
    ) -> None:
        """The positional form and -o/--output both write the requested file."""
        shared_path = tmp_path / "shared.svg"
        positional = runner.invoke(
            main, ["convert", str(test_image), str(shared_path), "--no-vpype"]
        )
        assert positional.exit_code == 0
        assert shared_path.exists()
        option = runner.invoke(
            main, ["convert", str(test_image), "-o", str(shared_path), "--no-vpype"]
        )
        assert option.exit_code == 0
        assert "<svg" in shared_path.read_text()

    def test_convert_conflicting_output_paths(
        self, runner: CliRunner, test_image: Path, tmp_path: Path
    ) -> None:
        """Different positional and -o paths are a usage error naming both."""
        positional_path = tmp_path / "a.svg"
        option_path = tmp_path / "b.svg"
        result = runner.invoke(
            main,
            [
                "convert",
                str(test_image),
                str(positional_path),
                "-o",
                str(option_path),
                "--no-vpype",
            ],
        )
        assert result.exit_code == 2
        assert "Conflicting output paths" in result.output
        assert str(positional_path) in result.output
        assert str(option_path) in result.output
        assert not positional_path.exists()
        assert not option_path.exists()

    def test_convert_same_output_path_from_both_forms(
        self, runner: CliRunner, test_image: Path, tmp_path: Path
    ) -> None:
        """Giving the same path both ways is accepted."""
        output_path = tmp_path / "same.svg"
        result = runner.invoke(
            main,
            ["convert", str(test_image), str(output_path), "-o", str(output_path), "--no-vpype"],
        )
        assert result.exit_code == 0
        assert output_path.exists()

    def test_convert_help_shows_optional_positional_output(self, runner: CliRunner) -> None:
        """--help documents [INPUT_PATH] [OUTPUT_PATH] (the photo is optional with --project)."""
        result = runner.invoke(main, ["convert", "--help"])
        assert result.exit_code == 0
        assert "[INPUT_PATH] [OUTPUT_PATH]" in result.output
        assert "optional with" in result.output

    def test_convert_with_filters(
        self, runner: CliRunner, test_image: Path, tmp_path: Path
    ) -> None:
        """Test convert with explicit filters."""
        output_path = tmp_path / "output.svg"
        args = [
            "convert",
            str(test_image),
            "-o",
            str(output_path),
            "--no-vpype",
            "-f",
            "grayscale",
            "-f",
            "threshold:level=128",
        ]
        result = runner.invoke(main, args)
        assert result.exit_code == 0
        assert output_path.exists()

    def test_convert_with_pen_paper(
        self, runner: CliRunner, test_image: Path, tmp_path: Path
    ) -> None:
        """Test convert with custom pen and paper."""
        output_path = tmp_path / "output.svg"
        args = [
            "convert",
            str(test_image),
            "-o",
            str(output_path),
            "--no-vpype",
            "--pen",
            "bold",
            "--paper",
            "a3",
        ]
        result = runner.invoke(main, args)
        assert result.exit_code == 0
        assert output_path.exists()

    def test_convert_with_builtin_palette_draws_the_nearest_pen(
        self, runner: CliRunner, test_image: Path, tmp_path: Path
    ) -> None:
        """A palette splits by colour; this greyscale image's dark pixels pick black."""
        output_path = tmp_path / "palette.svg"
        result = runner.invoke(
            main,
            [
                "convert",
                str(test_image),
                "-o",
                str(output_path),
                "--no-vpype",
                "-s",
                "seed=42",
                "--palette",
                "stabilo_88",
            ],
        )
        assert result.exit_code == 0, result.output
        svg = output_path.read_text()
        assert 'inkscape:label="stabilo_88_black"' in svg
        assert 'stroke="#000000"' in svg
        assert "stabilo_88_yellow" not in svg
        assert svg.count('inkscape:groupmode="layer"') >= 1  # unused pens get no layer
        assert 'id="layer1"' in svg

    def test_convert_with_inline_palette_keeps_user_order(
        self, runner: CliRunner, test_image: Path, tmp_path: Path
    ) -> None:
        output_path = tmp_path / "inline.svg"
        result = runner.invoke(
            main,
            [
                "convert",
                str(test_image),
                "-o",
                str(output_path),
                "--no-vpype",
                "-s",
                "seed=42",
                "--palette",
                "red=0.5,#FF0000;blue=0.4,#0000FF",
                # nearest: every grey pixel goes to red; mix would also use blue.
                "--palette-split",
                "nearest",
            ],
        )
        assert result.exit_code == 0, result.output
        svg = output_path.read_text()
        assert 'inkscape:label="red"' in svg
        assert 'stroke="#FF0000"' in svg
        assert "blue" not in svg

    def test_convert_pen_and_palette_is_a_clear_error(
        self, runner: CliRunner, test_image: Path, tmp_path: Path
    ) -> None:
        output_path = tmp_path / "conflict.svg"
        result = runner.invoke(
            main,
            [
                "convert",
                str(test_image),
                "-o",
                str(output_path),
                "--pen",
                "fine",
                "--palette",
                "stabilo_88",
            ],
        )
        assert result.exit_code == 2
        assert "mutually exclusive" in result.output
        assert not output_path.exists()

    @pytest.mark.parametrize(
        ("palette", "message"),
        [
            ("nonsense", "Invalid palette pen 1"),
            ("red=wide,#FF0000", "Invalid palette pen 1"),
        ],
    )
    def test_convert_invalid_palette_is_a_clear_error(
        self,
        runner: CliRunner,
        test_image: Path,
        tmp_path: Path,
        palette: str,
        message: str,
    ) -> None:
        output_path = tmp_path / "bad_palette.svg"
        result = runner.invoke(
            main,
            [
                "convert",
                str(test_image),
                "-o",
                str(output_path),
                "--no-vpype",
                "--palette",
                palette,
            ],
        )
        assert result.exit_code == 2
        assert message in result.output
        assert not output_path.exists()

    def test_convert_invalid_input(self, runner: CliRunner, tmp_path: Path) -> None:
        """Test convert with non-existent input file."""
        output_path = tmp_path / "output.svg"
        result = runner.invoke(main, ["convert", "nonexistent.png", "-o", str(output_path)])
        assert result.exit_code != 0
        assert "not found" in result.output.lower() or "error" in result.output.lower()

    def test_convert_invalid_pen(self, runner: CliRunner, test_image: Path, tmp_path: Path) -> None:
        """Test convert with invalid pen preset."""
        output_path = tmp_path / "output.svg"
        args = [
            "convert",
            str(test_image),
            "-o",
            str(output_path),
            "--no-vpype",
            "--pen",
            "nonexistent",
        ]
        result = runner.invoke(main, args)
        assert result.exit_code == 2
        assert "width_mm" in result.output
        assert "Accepted:" in result.output


class TestPaletteResolution:
    def test_inline_palette_resolves_to_ordered_pens(self) -> None:
        from penpath.cli.commands.convert import _resolve_palette

        palette = _resolve_palette("first=0.5,#FF0000;second=0.4,#0000FF")
        assert palette.name == "inline"
        assert [pen.name for pen in palette.pens] == ["first", "second"]
        assert [pen.width_mm for pen in palette.pens] == [0.5, 0.4]
        assert [pen.color for pen in palette.pens] == ["#FF0000", "#0000FF"]

    def test_bad_inline_palette_is_a_clear_error(self) -> None:
        from penpath.cli.commands.convert import _resolve_palette

        with pytest.raises(click.BadParameter, match="NAME=WIDTH,#HEX"):
            _resolve_palette("first")


class TestInfoCommand:
    """Tests for the info command."""

    def test_info_pens(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["info", "pens"])
        assert result.exit_code == 0
        assert "fine" in result.output
        assert "bold" in result.output
        assert "builtin" in result.output
        assert "config" in result.output

    def test_info_pens_json(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["info", "pens", "--format", "json"])
        assert result.exit_code == 0
        import json

        data = json.loads(result.output)
        assert "builtin_pens" in data
        assert "config_pens" in data

    def test_info_papers(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["info", "papers"])
        assert result.exit_code == 0
        assert "a4" in result.output
        assert "a3" in result.output

    def test_info_palettes_lists_pens_in_drawing_order(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["info", "palettes", "--format", "json"])
        assert result.exit_code == 0, result.output
        import json

        data = json.loads(result.output)
        assert [p["name"] for p in data["builtin_palettes"]] == ["stabilo_88"]
        rows = data["palette_pens"]
        assert len(rows) == 12
        assert [row["order"] for row in rows] == list(range(1, 13))
        assert [row["name"] for row in rows][:3] == [
            "stabilo_88_yellow",
            "stabilo_88_light_blue",
            "stabilo_88_light_green",
        ]
        assert [row["name"] for row in rows][-1] == "stabilo_88_black"
        assert all(row["width_mm"] == 0.4 for row in rows)

    def test_info_palettes_table(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["info", "palettes", "--format", "table"])
        assert result.exit_code == 0, result.output
        assert "stabilo_88" in result.output
        assert "stabilo_88_yellow" in result.output
        assert "stabilo_88_green" in result.output

    def test_info_palettes_yaml(self, runner: CliRunner) -> None:
        import yaml

        result = runner.invoke(main, ["info", "palettes", "--format", "yaml"])
        assert result.exit_code == 0, result.output
        data = yaml.safe_load(result.output)
        assert [p["name"] for p in data["builtin_palettes"]] == ["stabilo_88"]
        assert [row["name"] for row in data["palette_pens"]][:3] == [
            "stabilo_88_yellow",
            "stabilo_88_light_blue",
            "stabilo_88_light_green",
        ]

    def test_info_pfms(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["info", "pfms"])
        assert result.exit_code == 0
        assert "sketch_lines" in result.output

    def test_info_profiles_marks_builtin_and_user_sources(
        self, runner: CliRunner, temp_config_dir: Path
    ) -> None:
        (temp_config_dir / "profiles.yaml").write_text(
            "shop_plotter:\n  description: The small plotter in the shop\n" + _USER_PROFILE,
            encoding="utf-8",
        )

        result = runner.invoke(main, ["info", "profiles"])
        assert result.exit_code == 0, result.output
        assert "generic" in result.output
        assert "built-in" in result.output
        assert "shop_plotter" in result.output
        assert "user" in result.output
        assert "small" in result.output

    def test_info_profiles_table_shows_margin(
        self, runner: CliRunner, temp_config_dir: Path
    ) -> None:
        (temp_config_dir / "profiles.yaml").write_text(
            "shop_plotter:\n"
            "  description: The small plotter\n"
            "  bed:\n    size_mm: [300.0, 210.0]\n    margin_mm: 10\n"
            "  feed:\n    travel_mm_s: 80.0\n    draw_mm_s: 30.0\n    z_mm_s: 12.0\n"
            "  pen:\n    z_up: 6.0\n    z_down: 0.5\n",
            encoding="utf-8",
        )

        result = runner.invoke(main, ["info", "profiles"])
        assert result.exit_code == 0, result.output
        assert "Margin (mm)" in result.output
        shop_row = next(line for line in result.output.splitlines() if "shop_plotter" in line)
        assert "10" in shop_row

    def test_info_profiles_json_reports_bed_feeds_and_user_override(
        self, runner: CliRunner, temp_config_dir: Path
    ) -> None:
        (temp_config_dir / "profiles.yaml").write_text(
            "generic:\n"
            "  description: My own generic machine\n"
            "  bed:\n    size_mm: [300.0, 200.0]\n    margin_mm: 10\n"
            "  feed:\n    travel_mm_s: 120.0\n    draw_mm_s: 40.0\n"
            "  pen:\n    z_up: 7.0\n    z_down: 1.0\n"
            "shop_plotter:\n  description: The small plotter\n" + _USER_PROFILE,
            encoding="utf-8",
        )

        result = runner.invoke(main, ["info", "profiles", "--format", "json"])
        assert result.exit_code == 0, result.output
        import json

        data = json.loads(result.output)
        rows = {row["name"]: row for row in data["profiles"]}
        assert list(rows) == [
            "aquila",
            "generic",
            "laser_grbl",
            "marlin_pen",
            "servo",
            "shop_plotter",
            "vplotter",
        ]
        assert "margin_mm" in rows["aquila"]
        assert rows["generic"]["source"] == "user"
        assert rows["generic"]["description"] == "My own generic machine"
        assert rows["generic"]["bed_width_mm"] == 300.0
        assert rows["generic"]["bed_height_mm"] == 200.0
        assert rows["generic"]["margin_mm"] == 10
        assert rows["generic"]["travel_mm_s"] == 120.0
        assert rows["shop_plotter"]["source"] == "user"
        assert rows["shop_plotter"]["bed_height_mm"] == 210.0
        assert rows["shop_plotter"]["z_mm_s"] == 12.0
        assert rows["shop_plotter"]["margin_mm"] == 0

    def test_info_profiles_yaml_includes_margin(
        self, runner: CliRunner, temp_config_dir: Path
    ) -> None:
        (temp_config_dir / "profiles.yaml").write_text(
            "shop_plotter:\n"
            "  bed:\n    size_mm: [300.0, 210.0]\n    margin_mm: 10\n"
            "  feed:\n    travel_mm_s: 80.0\n    draw_mm_s: 30.0\n"
            "  pen:\n    z_up: 6.0\n    z_down: 0.5\n",
            encoding="utf-8",
        )

        result = runner.invoke(main, ["info", "profiles", "--format", "yaml"])
        assert result.exit_code == 0, result.output
        import yaml

        rows = {row["name"]: row for row in yaml.safe_load(result.output)["profiles"]}
        assert rows["shop_plotter"]["margin_mm"] == 10

    def test_info_profiles_json_reports_raw_per_side_margin(
        self, runner: CliRunner, temp_config_dir: Path
    ) -> None:
        (temp_config_dir / "profiles.yaml").write_text(
            "shop_plotter:\n"
            "  bed:\n    size_mm: [300.0, 210.0]\n    margin_mm: [10, 5, 10, 5]\n"
            "  feed:\n    travel_mm_s: 80.0\n    draw_mm_s: 30.0\n"
            "  pen:\n    z_up: 6.0\n    z_down: 0.5\n",
            encoding="utf-8",
        )

        result = runner.invoke(main, ["info", "profiles", "--format", "json"])
        assert result.exit_code == 0, result.output
        import json

        rows = {row["name"]: row for row in json.loads(result.output)["profiles"]}
        assert rows["shop_plotter"]["margin_mm"] == [10, 5, 10, 5]

    def test_info_profiles_broken_user_file_reports_error(
        self, runner: CliRunner, temp_config_dir: Path
    ) -> None:
        (temp_config_dir / "profiles.yaml").write_text(
            "shop_plotter:\n  bed: [\n", encoding="utf-8"
        )

        result = runner.invoke(main, ["info", "profiles"])
        assert result.exit_code != 0
        assert "Invalid YAML" in result.output
        assert "Traceback" not in result.output

    def test_info_filters(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["info", "filters"])
        assert result.exit_code == 0
        assert "grayscale" in result.output
        assert "threshold" in result.output

    def test_info_config(self, runner: CliRunner) -> None:
        result = runner.invoke(main, ["info", "config"])
        assert result.exit_code == 0
        assert "default_pen" in result.output
        assert "default_paper" in result.output

    def test_info_image(self, runner: CliRunner, test_image: Path) -> None:
        result = runner.invoke(main, ["info", "image", str(test_image)])
        assert result.exit_code == 0
        assert "100" in result.output  # Image dimensions
        assert "RGB" in result.output or "L" in result.output


class TestInfoPaletteMatch:
    """End-to-end tests for `penpath info palette-match`."""

    PALETTE = "red=0.4,#FF0000;blue=0.4,#0000FF;green=0.4,#00FF00"

    @pytest.fixture
    def red_blue_image(self, tmp_path: Path) -> Path:
        image = Image.new("RGB", (40, 20), "red")
        image.paste("blue", (20, 0, 40, 20))
        path = tmp_path / "red_blue.png"
        image.save(path)
        return path

    @pytest.fixture
    def red_blue_paper_image(self, tmp_path: Path) -> Path:
        image = Image.new("RGB", (30, 10), "white")
        image.paste("red", (0, 0, 10, 10))
        image.paste("blue", (10, 0, 20, 10))
        path = tmp_path / "red_blue_paper.png"
        image.save(path)
        return path

    def test_info_palette_match_table_shows_every_pen_and_unassigned(
        self, runner: CliRunner, red_blue_image: Path
    ) -> None:
        result = runner.invoke(
            main,
            ["info", "palette-match", str(red_blue_image), "--palette", self.PALETTE],
        )

        assert result.exit_code == 0, result.output
        for header in ("Order", "Pen name", "Colour", "Pixels", "Percent"):
            assert header in result.output
        for name in ("red", "blue", "green", "(unassigned)"):
            assert name in result.output
        assert "50.0%" in result.output
        assert "0.0%" in result.output  # unused green and no paper pixels

    def test_info_palette_match_formats_agree(
        self, runner: CliRunner, red_blue_image: Path
    ) -> None:
        import json

        import yaml

        json_result = runner.invoke(
            main,
            [
                "info",
                "palette-match",
                str(red_blue_image),
                "--palette",
                self.PALETTE,
                "--format",
                "json",
            ],
        )
        assert json_result.exit_code == 0, json_result.output
        data = json.loads(json_result.output)

        assert data["path"] == str(red_blue_image)
        assert data["palette"] == "inline"
        assert (data["width"], data["height"]) == (40, 20)
        assert [row["name"] for row in data["rows"]] == ["red", "blue", "green"]
        assert [row["pixels"] for row in data["rows"]] == [400, 400, 0]
        assert [row["percent"] for row in data["rows"]] == [50.0, 50.0, 0.0]
        assert data["unassigned_pixels"] == 0
        assert data["unassigned_percent"] == 0.0
        assert sum([row["percent"] for row in data["rows"]] + [data["unassigned_percent"]]) == 100

        table_result = runner.invoke(
            main, ["info", "palette-match", str(red_blue_image), "--palette", self.PALETTE]
        )
        assert table_result.exit_code == 0, table_result.output
        for row in data["rows"]:
            assert str(row["pixels"]) in table_result.output
            assert f"{row['percent']:.1f}%" in table_result.output

        yaml_result = runner.invoke(
            main,
            [
                "info",
                "palette-match",
                str(red_blue_image),
                "--palette",
                self.PALETTE,
                "--format",
                "yaml",
            ],
        )
        assert yaml_result.exit_code == 0, yaml_result.output
        yaml_data = yaml.safe_load(yaml_result.output)
        assert yaml_data == data

    def test_info_palette_match_reports_unassigned_and_full_precision(
        self, runner: CliRunner, red_blue_paper_image: Path
    ) -> None:
        import json

        result = runner.invoke(
            main,
            [
                "info",
                "palette-match",
                str(red_blue_paper_image),
                "--palette",
                self.PALETTE,
                "--format",
                "json",
            ],
        )
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)

        assert [row["pixels"] for row in data["rows"]] == [100, 100, 0]
        assert data["unassigned_pixels"] == 100
        assert data["rows"][0]["percent"] == pytest.approx(100 / 3)
        assert data["unassigned_percent"] == pytest.approx(100 / 3)
        total = sum(row["percent"] for row in data["rows"]) + data["unassigned_percent"]
        assert total == pytest.approx(100.0)

        table_result = runner.invoke(
            main,
            ["info", "palette-match", str(red_blue_paper_image), "--palette", self.PALETTE],
        )
        assert table_result.exit_code == 0, table_result.output
        assert "33.3%" in table_result.output
        assert "33.333" not in table_result.output

    def test_info_palette_match_default_palette_reports_twelve_rows(
        self, runner: CliRunner, red_blue_image: Path
    ) -> None:
        result = runner.invoke(main, ["info", "palette-match", str(red_blue_image)])
        assert result.exit_code == 0, result.output
        assert result.output.count("stabilo_88_") >= 12

    def test_info_palette_match_unknown_palette_is_usage_error(
        self, runner: CliRunner, red_blue_image: Path
    ) -> None:
        result = runner.invoke(
            main, ["info", "palette-match", str(red_blue_image), "--palette", "nonsense"]
        )
        assert result.exit_code == 2
        assert "Invalid palette pen 1" in result.output
        assert "NAME=WIDTH,#HEX" in result.output

    def test_info_palette_match_unreadable_image_is_clean_error(
        self, runner: CliRunner, tmp_path: Path
    ) -> None:
        broken = tmp_path / "broken.png"
        broken.write_bytes(b"not an image")

        result = runner.invoke(main, ["info", "palette-match", str(broken)])

        assert result.exit_code == 1
        assert "Failed to load image" in result.output
        assert "Traceback" not in result.output


class TestMainModule:
    CWD = Path(__file__).resolve().parents[3]

    def test_main_module_execution(self) -> None:
        import subprocess

        result = subprocess.run(
            [sys.executable, "-m", "penpath", "--help"],
            capture_output=True,
            text=True,
            check=False,
            cwd=self.CWD,
        )
        assert result.returncode == 0
        assert "penpath" in result.stdout

    def test_penpath_command(self) -> None:
        import subprocess

        penpath_script = Path(sys.executable).parent / "penpath"
        result = subprocess.run(
            [penpath_script, "--help"],
            capture_output=True,
            text=True,
            check=False,
            cwd=self.CWD,
        )
        assert result.returncode == 0
        assert "penpath" in result.stdout
