"""Set up a machine in the window: the same questions and files as the CLI (#451)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit
from pytestqt.qtbot import QtBot

from penpath.core.machine import build_machine, questions
from penpath.core.machine_files import create_machine, open_machine
from penpath.core.profiles import get_machines_dir, load_profile
from penpath.gui import language
from penpath.gui.export import PROFILE_KEY
from penpath.gui.machine_dialog import PAGES, MachineDialog, picture_profile
from penpath.gui.main_window import MainWindow

PRINTER = {"type": "printer", "name": "mine", "firmware": "marlin", "bed": "220x200"}
KINDS: dict[str, dict[str, object]] = {
    "printer": PRINTER,
    "klipper printer": PRINTER | {"firmware": "klipper", "pause_code": "PAUSE_BASE"},
    "plotter": {
        "type": "plotter",
        "name": "mine",
        "firmware": "grbl",
        "area": "300x200",
        "origin": "back-left",
        "y_away": False,
        "homes": False,
        "lift": "servo",
        "servo_up": "30",
        "servo_down": "90",
    },
    "z plotter": {
        "type": "plotter",
        "name": "mine",
        "firmware": "marlin",
        "area": "300x200",
        "homes": True,
        "lift": "z",
        "z_up": "5",
        "z_down": "0",
    },
    "v-plotter": {
        "type": "vplotter",
        "name": "mine",
        "firmware": "fluidnc",
        "motor_distance": "1000",
        "motor_height": "200",
        "servo_up": "30",
        "servo_down": "90",
    },
}


@pytest.fixture(autouse=True)
def _own_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


@pytest.fixture
def dialog(qtbot: QtBot) -> MachineDialog:
    made = MachineDialog()
    qtbot.addWidget(made)
    made.show()
    return made


def put(dialog: MachineDialog, key: str, value: object) -> None:
    """Answer a question the way a person does: choose, or type and leave the field."""
    field = dialog.rows[key].field
    if isinstance(field, QComboBox):
        index = field.findData(value)
        assert index >= 0, (key, value)
        field.setCurrentIndex(index)
        field.activated.emit(index)
    else:
        field.setText(str(value))
        field.editingFinished.emit()


def fill(dialog: MachineDialog, answers: dict[str, object]) -> None:
    """Go through the pages to the summary, answering what is asked."""
    for _ in PAGES:
        if dialog.at_end:
            break
        done: set[str] = set()
        while waiting := [k for k in dialog.rows if k in answers and k not in done]:
            put(dialog, waiting[0], answers[waiting[0]])
            done.add(waiting[0])
        dialog.next()
    assert dialog.at_end, (dialog.title.text(), dialog.banner.text())


def shown(dialog: MachineDialog) -> str:
    return "\n".join(label.text() for label in dialog.findChildren(QLabel))


@pytest.mark.parametrize("kind", KINDS)
def test_the_window_makes_the_same_machine_as_the_command(dialog: MachineDialog, kind: str) -> None:
    fill(dialog, KINDS[kind])
    assert dialog.save() == "mine"
    wanted = build_machine(KINDS[kind])
    assert load_profile("mine") == wanted.profile
    assert open_machine("mine").assumed == wanted.assumed  # a default left alone is no answer


def test_every_question_is_on_a_page() -> None:
    on_pages = {key for _, keys in PAGES for key in keys}
    for answers in KINDS.values():
        assert {question.key for question in questions(answers)} <= on_pages


def test_a_page_waits_for_what_it_needs(dialog: MachineDialog) -> None:
    dialog.next()
    assert dialog.page == 0
    assert dialog.rows["type"].error.text() == "This one needs an answer."
    put(dialog, "type", "printer")
    assert list(dialog.rows) == ["type", "name", "firmware"]
    for name in ("generic", "a/b"):  # taken; not a file name
        put(dialog, "name", name)
        assert "already used" in dialog.rows["name"].error.text()
    put(dialog, "name", "mine")
    assert dialog.rows["name"].error.isHidden()
    put(dialog, "firmware", "marlin")
    dialog.next()
    put(dialog, "bed", "big")
    assert "220x220" in dialog.rows["bed"].error.text()
    dialog.next()
    assert dialog.page == 1
    assert dialog.rows["bed"].field.text() == "big"  # still there to correct


def test_going_back_keeps_the_answers(dialog: MachineDialog) -> None:
    fill(dialog, PRINTER)
    assert "Before the first plot:" in shown(dialog)
    assert "How fast should it draw? 25 mm/s" in shown(dialog)
    while dialog.back_button.isEnabled():
        dialog.back()
    assert dialog.page == 0
    name = dialog.rows["name"].field
    assert isinstance(name, QLineEdit)
    assert name.text() == "mine"
    # Another kind of machine starts again, with its name.
    put(dialog, "type", "vplotter")
    assert dialog.answers == {"name": "mine", "type": "vplotter"}


def test_answers_that_do_not_fit_are_shown_where_they_are(dialog: MachineDialog) -> None:
    answers = KINDS["z plotter"] | {"z_up": "0", "z_down": "5"}
    while dialog.page < 3:
        for key in list(dialog.rows):
            if key in answers and key in dialog.rows:
                put(dialog, key, answers[key])
        dialog.next()
    dialog.next()
    assert not dialog.at_end
    assert {k for k, row in dialog.rows.items() if not row.error.isHidden()} == {"z_up", "z_down"}
    assert "z_down" in dialog.banner.text()
    put(dialog, "z_up", "5")
    put(dialog, "z_down", "0")
    dialog.next()
    dialog.next()
    assert dialog.at_end
    assert not dialog.banner.text()


def test_changing_a_machine(qtbot: QtBot) -> None:
    create_machine(build_machine(PRINTER | {"pen_press": "0.5"}))
    dialog = MachineDialog(name="mine")
    qtbot.addWidget(dialog)
    dialog.show()
    assert list(dialog.rows) == ["firmware"]  # the kind and the name stay
    fill(dialog, {"pen_offset": "-22.7,-28.6"})
    path = get_machines_dir() / "mine.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "# mine\n", encoding="utf-8")
    dialog.saved = open_machine("mine")
    dialog.confirm_hand_edits = lambda: False
    assert dialog.save() is None
    dialog.confirm_hand_edits = lambda: True
    assert dialog.save() == "mine"
    assert load_profile("mine").bed.pen_offset_mm == (-22.7, -28.6)
    assert open_machine("mine").answers["pen_press"] == 0.5


@pytest.mark.parametrize("kind", KINDS)
def test_the_picture_follows_the_answers(dialog: MachineDialog, kind: str) -> None:
    assert picture_profile({}) is None
    dialog.answers = dict(KINDS[kind])
    dialog._show_picture()
    assert dialog.picture.profile is not None
    assert "Coloured" in dialog.caption.text()
    assert not dialog.picture.grab().isNull()


def test_from_the_menu_and_the_export_dialog(qtbot: QtBot) -> None:
    window = MainWindow(workers=1, use_vpype=False)
    qtbot.addWidget(window)
    window.show()
    made = window.ask_machine()
    assert made is not None
    fill(made, PRINTER)
    made.save()
    assert QSettings().value(PROFILE_KEY) == "mine"
    export = window.ask_export()
    assert export.profile_box.currentText() == "mine"
    assert export.edit_machine_button.isEnabled()
    export.new_machine_button.click()
    other = export.findChildren(MachineDialog)[-1]
    fill(other, PRINTER | {"name": "second"})
    other.save()
    assert export.profile_box.currentText() == "second"
    assert export.format_boxes["gcode"].isChecked()
    export.profile_box.setCurrentText("generic")
    assert not export.edit_machine_button.isEnabled()  # it has no answers to change
    (get_machines_dir() / "mine.yaml").write_text("nonsense: 1\n", encoding="utf-8")
    assert window.ask_machine("mine") is None
    assert "mine.yaml" in window.statusBar().currentMessage()


def test_in_spanish(dialog: MachineDialog, qtbot: QtBot) -> None:
    language.use("es")
    spanish = MachineDialog()
    qtbot.addWidget(spanish)
    fill(spanish, KINDS["v-plotter"])
    text = shown(spanish)
    assert "El WallPlotter de FluidNC necesita left_anchor_x: -500" in text
    assert "¿A qué velocidad quieres que dibuje? 25 mm/s" in text


def test_a_pasted_report_fills_in_answers(dialog: MachineDialog) -> None:
    assert dialog.report_button.isHidden()  # the kind says what a report can answer
    put(dialog, "type", "plotter")
    assert not dialog.report_button.isHidden()
    dialog.ask_report = lambda: "hello"
    dialog.report_button.click()
    assert "no machine report" in dialog.banner.text()
    dialog.ask_report = lambda: None  # cancelled
    dialog.report_button.click()
    assert dialog.answers == {"type": "plotter"}
    dialog.ask_report = lambda: "Grbl 1.1h ['$' for help]\n$20=0\n$22=1\n$130=300\n$131=200\n"
    dialog.report_button.click()
    assert dialog.answers == {"type": "plotter", "firmware": "grbl", "homes": True}
    assert dialog.banner.isHidden()
    assert "Which firmware does it run? GRBL" in dialog.found.text()
    assert "soft limits" in dialog.found.text()
    field = dialog.rows["firmware"].field
    assert isinstance(field, QComboBox)
    assert field.currentData() == "grbl"
    put(dialog, "name", "mine")
    dialog.next()
    assert dialog.found.isHidden()
    assert dialog.report_button.isHidden()
    dialog.back()
    dialog.report_button.click()
    put(dialog, "type", "printer")  # what was found was about a plotter
    assert dialog.found.isHidden()
