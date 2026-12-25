"""The GUI and the CLI give the same drawing for the same steps (#395).

Each scenario lists its steps once. A step knows two things: what a person
does in the window (choose a style in the Inspector, type a value in a field,
add a filter, click Apply, undo) and the ``penpath convert`` options that ask
for the same thing. The GUI side drives the real widgets; the CLI side runs
``penpath convert`` and ``penpath gcode`` in a subprocess. The CLI arguments
are written here by hand, never taken from the GUI, so the test compares two
independent routes to the same drawing.

The SVG and the G-code must be byte-identical. The ``penpath convert``
command the Export dialog shows (and writes next to the project YAML) must
reproduce the same SVG too.

On a mismatch the files of both sides are kept in the test's temporary
folder and the message shows the first differing lines.
"""

from __future__ import annotations

import difflib
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pytest
import yaml
from PIL import Image
from PySide6.QtWidgets import QDialog
from pytestqt.qtbot import QtBot

from penpath.core.models import Pen
from penpath.core.session import export_project
from penpath.gui.form import (
    ChoiceEditor,
    FloatsEditor,
    NumberEditor,
    SeedEditor,
    SwitchEditor,
    TextEditor,
)
from penpath.gui.main_window import MainWindow
from penpath.gui.parts_dialog import PartsDialog

REFERENCE = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference"
DRAW_TIMEOUT_MS = 240_000

if shutil.which("vpype") is None:
    if os.environ.get("CI"):  # CI installs the vpype extra: never skip there by accident
        raise RuntimeError("the GUI/CLI parity tests need vpype (pip install vpype)")
    pytestmark = pytest.mark.skip(reason="the parity tests compare the vpype-optimised output")

GuiAction = Callable[[MainWindow, QtBot], None]


@dataclass(frozen=True)
class Step:
    """One thing a person asks for, said both ways."""

    text: str
    gui: GuiAction
    cli: tuple[str, ...] = ()


@dataclass(frozen=True)
class Scenario:
    """A photo, the steps on it and the machine the G-code is for."""

    name: str
    photo: str
    steps: Sequence[Step]
    profile: str = "generic"
    extra_cli: tuple[str, ...] = field(default=())

    def cli_args(self) -> list[str]:
        """The ``penpath convert`` options of every step, in order."""
        return [arg for step in self.steps for arg in step.cli]


# -- GUI actions: each one goes through a widget a person would use ---------------------


def _type_into(window: MainWindow, key: str, value: object) -> None:
    """Put ``value`` in the Inspector field ``key`` through its widget."""
    inspector = window.inspector
    row = next((f.rows[key] for f in inspector.forms.values() if key in f.rows), None)
    assert row is not None, f"no field {key} in the Inspector"
    editor = row.editor
    if isinstance(editor, SeedEditor):
        editor.auto.setChecked(False)
        editor.box.setValue(int(value))  # type: ignore[call-overload]
    elif isinstance(editor, NumberEditor):
        if getattr(editor, "auto", None) is not None and editor.auto.isChecked():
            editor.auto.setChecked(False)
        editor.box.setValue(value)  # type: ignore[arg-type]
    elif isinstance(editor, SwitchEditor):
        editor.check.setChecked(bool(value))
    elif isinstance(editor, ChoiceEditor):
        index = editor.combo.findData(value)
        assert index >= 0, f"{key}: no choice {value!r}"
        editor.combo.setCurrentIndex(index)
    elif isinstance(editor, (TextEditor, FloatsEditor)):
        editor.line.setText(str(value))
        editor.line.editingFinished.emit()
    else:  # pragma: no cover - a new editor kind needs a branch here
        raise AssertionError(f"{key}: no way to type into {type(editor).__name__}")
    assert key in inspector.values or inspector.invalid is False, f"{key} did not change"


def style(pfm: str) -> Step:
    """Choose a style in the Style tab's type list."""

    def act(window: MainWindow, _qtbot: QtBot) -> None:
        combo = window.inspector.pfm_combo
        index = combo.findData(pfm)
        assert index >= 0, f"no style {pfm}"
        combo.setCurrentIndex(index)

    return Step(f"style {pfm}", act, ("--pfm", pfm))


def setting(name: str, value: object, cli_value: str | None = None) -> Step:
    """Type a style setting (``-s name=value``)."""

    def act(window: MainWindow, _qtbot: QtBot) -> None:
        _type_into(window, f"pfm.settings.{name}", value)

    text = cli_value if cli_value is not None else str(value)
    return Step(f"{name}={text}", act, ("-s", f"{name}={text}"))


def page(width: float, height: float, margin_mm: float) -> Step:
    """Type a page size and margin in the Page tab (``--paper WxH,M``)."""

    def act(window: MainWindow, _qtbot: QtBot) -> None:
        _type_into(window, "paper.width_mm", width)
        _type_into(window, "paper.height_mm", height)
        _type_into(window, "paper.margin_mm", margin_mm)

    return Step(
        f"page {width:g}x{height:g}", act, ("--paper", f"{width:g}x{height:g},{margin_mm:g}")
    )


def margin(mm: float) -> Step:
    """Type the paper margin in the Page tab."""

    def act(window: MainWindow, _qtbot: QtBot) -> None:
        _type_into(window, "paper.margin_mm", mm)

    return Step(f"margin {mm}", act, ("--margin", f"{mm:g}"))


def filter_step(name: str, arguments: str = "") -> Step:
    """Add a filter to the Image tab's chain and type its arguments."""

    def act(window: MainWindow, _qtbot: QtBot) -> None:
        chain = window.inspector.filters
        action = next(a for a in chain.add_menu.actions() if a.text() == name)
        action.trigger()
        if arguments:
            chain = window.inspector.filters  # the tab is rebuilt after each edit
            chain.list.setCurrentRow(len(chain.steps) - 1)
            chain.args.setText(arguments)
            chain.args.editingFinished.emit()

    spec = f"{name}:{arguments.replace(', ', ',')}" if arguments else name
    return Step(f"filter {spec}", act, ("-f", spec))


def palette(name: str) -> Step:
    """Choose a palette in the Pens tab."""

    def act(window: MainWindow, _qtbot: QtBot) -> None:
        combo = window.inspector.palette_combo
        index = combo.findData(name)
        assert index >= 0, f"no palette {name}"
        combo.setCurrentIndex(index)

    return Step(f"palette {name}", act, ("--palette", name))


def apply() -> Step:
    """Click Apply: the draft becomes a step in the history."""

    def act(window: MainWindow, qtbot: QtBot) -> None:
        button = window.inspector.apply_button
        assert button.isEnabled(), "nothing to apply"
        before = window.session.active_id if window.session else None
        button.click()
        qtbot.waitUntil(lambda: window.session is not None and window.session.active_id != before)

    return Step("apply", act)


def undo() -> Step:
    """Edit > Undo (the CLI side asks for nothing: the undone step must leave no trace)."""

    def act(window: MainWindow, _qtbot: QtBot) -> None:
        window.undo()

    return Step("undo", act)


# -- running both sides ---------------------------------------------------------------


def split_command(command: str) -> list[str]:
    """Split a command line as the user's shell would (cmd.exe quoting on Windows)."""
    if os.name != "nt":
        return shlex.split(command)
    import ctypes
    from ctypes import wintypes

    split = ctypes.windll.shell32.CommandLineToArgvW  # type: ignore[attr-defined]
    split.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    split.restype = ctypes.POINTER(wintypes.LPWSTR)
    count = ctypes.c_int()
    argv = split(command, ctypes.byref(count))
    try:
        return [argv[i] for i in range(count.value)]
    finally:
        ctypes.windll.kernel32.LocalFree(argv)  # type: ignore[attr-defined]


def _penpath(*args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    done = subprocess.run(
        [sys.executable, "-m", "penpath", *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert done.returncode == 0, f"penpath {shlex.join(args)} failed:\n{done.stderr}"
    return done


def run_cli(scenario: Scenario, out: Path, seed: int | None = None) -> tuple[Path, Path]:
    """Make the scenario's SVG and G-code with the CLI.

    ``seed`` is the one the session fixed for a style whose seed the scenario
    leaves unset (#408); ``convert`` would otherwise run with no seed.
    """
    out.mkdir(parents=True, exist_ok=True)
    svg, gcode = out / "drawing.svg", out / "drawing.gcode"
    photo = REFERENCE / scenario.photo
    args = scenario.cli_args()
    if seed is not None and not any(arg.startswith("seed=") for arg in args):
        args += ["-s", f"seed={seed}"]
    _penpath("convert", str(photo), "-o", str(svg), "--quiet", *args)
    _penpath("gcode", str(svg), "--profile", scenario.profile, "-o", str(gcode))
    return svg, gcode


def run_gui(
    scenario: Scenario, window: MainWindow, qtbot: QtBot, out: Path
) -> tuple[Path, Path, str]:
    """Do the scenario in the window, export SVG, G-code and project; return the shown command."""
    window.open_photo(REFERENCE / scenario.photo)
    for step in scenario.steps:
        step.gui(window, qtbot)
    session = window.session
    assert session is not None
    assert not window.inspector.has_draft, "the scenario must end with Apply"
    node = session.active_id
    window.want_full_result(node)
    qtbot.waitUntil(lambda: window.full_svg(node) is not None, timeout=DRAW_TIMEOUT_MS)

    dialog = window.ask_export()
    dialog.folder_edit.setText(str(out))
    dialog.name_edit.setText("drawing")
    for fmt in ("svg", "gcode", "project"):
        dialog.format_boxes[fmt].setChecked(True)
    dialog.profile_box.setCurrentText(scenario.profile)
    qtbot.waitUntil(dialog.export_button.isEnabled, timeout=30_000)
    result = dialog.export()
    assert result is not None, dialog.status_label.text()
    command = dialog.command_edit.text()
    dialog.close()
    return out / "drawing.svg", out / "drawing.gcode", command


def _parts(text: str) -> list[str]:
    """Lines, or one SVG element per line (penpath writes the SVG on one line)."""
    lines = text.splitlines()
    return re.split(r"(?<=>)", text) if len(lines) < 10 else lines


def _strokes_per_layer(text: str) -> dict[str, int]:
    """Count ``<path`` elements under each Inkscape layer label."""
    counts: dict[str, int] = {}
    for chunk in text.split(r'inkscape:label="')[1:]:
        label, _, rest = chunk.partition('"')
        counts[label] = rest.split("</g>", 1)[0].count("<path")
    return counts


def assert_same(kind: str, gui: Path, cli: Path) -> None:
    """Byte-identical, else show where the two first differ."""
    a, b = gui.read_bytes(), cli.read_bytes()
    if a == b:
        return
    gui_text, cli_text = a.decode("utf-8", "replace"), b.decode("utf-8", "replace")
    gui_parts, cli_parts = _parts(gui_text), _parts(cli_text)
    diff = list(difflib.unified_diff(gui_parts, cli_parts, "gui", "cli", n=1, lineterm=""))
    first = "\n".join(line[:160] for line in diff[:30])
    layers = ""
    if gui.suffix == ".svg":
        layers = (
            f"\nstrokes per layer: GUI {_strokes_per_layer(gui_text)}"
            f"\n                   CLI {_strokes_per_layer(cli_text)}"
        )
    pytest.fail(
        f"{kind} differs: GUI {gui} ({len(gui_parts)} parts) vs CLI {cli} "
        f"({len(cli_parts)} parts){layers}\n{first}",
        pytrace=False,
    )


# -- scenarios --------------------------------------------------------------------------

# Small pages keep each drawing to a few seconds; every scenario ends with one
# Apply so the window makes one full drawing.
SMALL = page(100, 100, 5)

SCENARIOS = [
    Scenario(
        "stipple_seed",
        "santa.jpg",
        [SMALL, style("stipple"), setting("seed", 3), apply()],
    ),
    Scenario(
        "hatch_filters",
        "face.jpg",
        [
            filter_step("box_blur", "radius=1"),
            filter_step("contrast", "factor=1.4"),
            apply(),  # an image step, then a draw step on it
            SMALL,
            style("hatch"),
            setting("spacing", 0.8),
            apply(),
        ],
    ),
    Scenario(
        "palette_on_aquila",
        "santa.jpg",
        [SMALL, style("hatch"), palette("stabilo_88"), apply()],
        profile="aquila",
    ),
    Scenario(
        "margin_flow_hatch",
        "photo.jpg",
        [page(120, 90, 5), margin(12), style("flow_hatch"), apply()],
    ),
    Scenario(
        "undo_then_edit",
        "santa.jpg",
        [
            SMALL,
            style("hatch"),
            apply(),
            Step("spacing 2 (undone)", lambda w, q: _type_into(w, "pfm.settings.spacing", 2.0)),
            apply(),
            undo(),
            setting("spacing", 1.3),
            apply(),
        ],
    ),
]


@pytest.fixture
def window(qtbot: QtBot) -> MainWindow:
    win = MainWindow(workers=1)
    qtbot.addWidget(win)
    win.show()
    win.ask_leave = lambda: "discard"  # type: ignore[method-assign]
    return win


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_gui_and_cli_give_the_same_files(
    scenario: Scenario, window: MainWindow, qtbot: QtBot, tmp_path: Path
) -> None:
    gui_svg, gui_gcode, command = run_gui(scenario, window, qtbot, tmp_path / "gui")
    assert window.session is not None and window.session.active.project is not None
    seed = window.session.active.project.pfm.settings.seed  # type: ignore[union-attr]
    assert seed is not None  # the session fixes an unset seed (#408)
    cli_svg, cli_gcode = run_cli(scenario, tmp_path / "cli", seed)
    assert_same("SVG", gui_svg, cli_svg)
    assert_same("G-code", gui_gcode, cli_gcode)

    # The command shown in the Export dialog reproduces the drawing.
    args = split_command(command)
    assert args[:2] == ["penpath", "convert"], command
    replay = tmp_path / "replay.svg"
    _penpath(*args[1:], "-o", str(replay), "--quiet")
    assert_same("SVG from the exported command", gui_svg, replay)
    window.close()


def test_parts_draw_as_a_layers_section(window: MainWindow, qtbot: QtBot, tmp_path: Path) -> None:
    """The parts window draws the same as a ``layers`` section written by hand (#469)."""
    with Image.open(REFERENCE / "santa.jpg") as photo:
        width, height = photo.size
    numbers = np.ones((height, width), dtype=np.int32)
    numbers[:, width // 3 :] = 2
    numbers[height // 2 :] = 3

    def choose(dialog: QDialog) -> bool:
        assert isinstance(dialog, PartsDialog)
        dialog._suggested(numbers)
        dialog.select([0])
        dialog.set_blank()
        dialog.select([1])
        dialog.set_style("flow_hatch")
        dialog.set_density(0.5)
        dialog.set_pen(Pen(name="0.5-#2E7D32", width_mm=0.5, color="#2E7D32"))
        return True

    def parts(window: MainWindow, _qtbot: QtBot) -> None:
        window.run_dialog = choose
        window.inspector.parts_button.click()

    steps = [SMALL, style("hatch"), setting("seed", 3), apply()]
    gui = Scenario("parts", "santa.jpg", [*steps, Step("parts", parts)])
    gui_svg, _gcode, command = run_gui(gui, window, qtbot, tmp_path / "gui")
    assert window.session is not None
    seed = window.session.active.draft().layers[1].pfm.settings.seed  # type: ignore[union-attr]

    layers = [
        {"name": "part 1", "masks": ["1.png"], "blank": True},
        {
            "name": "part 2",
            "masks": ["2.png"],
            "pfm": {"pfm_type": "flow_hatch", "settings": {"seed": seed}},
            "density": 0.5,
            "pen": "0.5,#2E7D32",
        },
    ]
    for layer in layers:
        file = tmp_path / str(layer["masks"][0])  # type: ignore[index]
        Image.fromarray((numbers == int(file.stem)).astype(np.uint8) * 255).save(file)
        layer["masks"] = [str(file)]
    before = window.session.active.parent
    assert before is not None
    project = tmp_path / "parts.yaml"
    export_project(window.session, before, project)  # the drawing without parts
    text = project.read_text(encoding="utf-8") + "\n" + yaml.safe_dump({"layers": layers})
    project.write_text(text, encoding="utf-8")
    cli_svg = tmp_path / "cli.svg"
    _penpath("convert", "--project", str(project), "-o", str(cli_svg), "--quiet")
    assert_same("SVG", gui_svg, cli_svg)
    replay = tmp_path / "replay.svg"
    _penpath(*split_command(command)[1:], "-o", str(replay), "--quiet")
    assert_same("SVG from the exported command", gui_svg, replay)
