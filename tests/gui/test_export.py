"""Export dialog and plot numbers in the window (#345)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from pytestqt.qtbot import QtBot

from penpath.core.drawing.pfm_stipple import StippleSettings
from penpath.core.models import make_pfm_settings
from penpath.core.session import create_session, save_session
from penpath.core.session.export import ExportError
from penpath.core.session.jobs import JobEvent
from penpath.gui.export import PROFILE_KEY, exportable_nodes, find_cards, saved_profile
from penpath.gui.main_window import MainWindow

CIRCLE = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference" / "circle.png"


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """Make root -> n2 "dots" (seed 1, active) ; root -> n3 "pinned dots" (seed 2, pinned)."""
    path = tmp_path / "s.penpath"
    session = create_session(path, CIRCLE)
    for seed, label in ((2, "pinned dots"), (1, "dots")):
        session.checkout(session.root_id)
        project = session.active.draft()
        project.pfm = make_pfm_settings("stipple", StippleSettings(seed=seed))
        node = session.apply("draw", project, {"seed": seed}, label=label)
        if seed == 2:
            session.pin(node.id)
    save_session(session, path)
    return path


@pytest.fixture
def window(qtbot: QtBot, folder: Path) -> MainWindow:
    win = MainWindow(workers=1, use_vpype=False)
    qtbot.addWidget(win)
    win.show()
    win.open_session(folder)
    return win


def test_numbers_under_the_canvas_and_the_export_dialog(
    window: MainWindow, qtbot: QtBot, tmp_path: Path
) -> None:
    session = window.session
    assert session is not None and session.active.label == "dots"
    active = session.active_id
    qtbot.waitUntil(lambda: window._shown == (active, False), timeout=120_000)
    qtbot.waitUntil(lambda: window.plot_numbers.numbers is not None, timeout=30_000)
    numbers = window.plot_numbers.numbers
    assert numbers is not None and numbers.ink_mm > 0 and numbers.profile is None
    assert window.plot_numbers.text().startswith("ink ")
    assert "choose a machine profile" in window.plot_numbers.toolTip()

    assert [n.label for n in exportable_nodes(window)] == ["dots", "pinned dots"]
    dialog = window.ask_export()
    assert dialog.node_box.count() == 2 and dialog.node_box.itemText(0) == "dots (current)"
    assert dialog.name_edit.text() == "dots"
    assert dialog.folder_edit.text() == str(window.session_folder / "exports")
    assert dialog.export_button.isEnabled()

    out = tmp_path / "out"
    dialog.folder_edit.setText(str(out))
    for fmt in ("svg", "gcode", "project"):
        dialog.format_boxes[fmt].setChecked(True)
    dialog.profile_box.setCurrentText("generic")
    assert "on generic" in dialog.numbers_label.text()
    result = dialog.export()
    assert result is not None
    assert sorted(p.name for p in out.iterdir()) == ["dots.gcode", "dots.svg", "dots.yaml"]
    assert dialog.command_edit.text().startswith("penpath convert --project")
    assert saved_profile() == "generic" == QSettings().value(PROFILE_KEY)
    qtbot.waitUntil(
        lambda: (window.plot_numbers.numbers or numbers).profile == "generic", timeout=30_000
    )
    assert " on generic" in window.plot_numbers.text()

    dialog.ask_overwrite = lambda _paths: False
    assert dialog.export() is None  # files there, not replaced
    dialog.ask_overwrite = lambda _paths: True
    assert dialog.export() is not None
    dialog.close()
    window.close()


def test_export_a_pinned_node_waits_for_its_drawing(
    window: MainWindow, qtbot: QtBot, tmp_path: Path
) -> None:
    session = window.session
    assert session is not None
    pinned = next(n.id for n in session if n.pinned)
    with pytest.raises(ExportError, match="still being drawn"):  # not drawn yet: queued now
        window.export_node(pinned, tmp_path)
    dialog = window.ask_export(pinned)
    assert dialog.node_id == pinned and dialog.name_edit.text() == "pinned dots"
    qtbot.waitUntil(lambda: window.full_svg(pinned) is not None, timeout=120_000)
    qtbot.waitUntil(dialog.export_button.isEnabled, timeout=10_000)
    assert dialog.status_label.text() == ""
    dialog.folder_edit.setText(str(tmp_path / "x"))
    assert dialog.export() is not None
    assert (tmp_path / "x" / "pinned dots.svg").is_file()

    menu = window.node_actions(pinned)
    assert "Export..." in [a.text() for a in menu.actions()]
    root_menu = window.node_actions(session.root_id)
    export = next(a for a in root_menu.actions() if a.text() == "Export...")
    assert not export.isEnabled()  # the photo has no drawing
    dialog.close()
    window.close()


def test_export_menu_and_a_session_without_drawings(qtbot: QtBot) -> None:
    window = MainWindow(workers=1, use_vpype=False)
    qtbot.addWidget(window)
    actions = [a.text() for a in window.menuBar().actions()[0].menu().actions()]
    assert "&Export..." in actions
    window.open_photo(CIRCLE)
    dialog = window.ask_export()
    assert dialog.node_box.count() == 0
    assert not dialog.export_button.isEnabled()
    assert "pick a style" in dialog.status_label.text()
    assert dialog.export() is None
    dialog.close()
    window.close()


def test_numbers_and_events_after_the_window_closed_are_ignored(
    window: MainWindow, qtbot: QtBot
) -> None:
    """A job's "ready" that arrives after close neither measures nor raises."""
    session = window.session
    assert session is not None
    active = session.active_id
    qtbot.waitUntil(lambda: window.full_svg(active) is not None, timeout=120_000)
    svg = window.full_svg(active)
    assert svg is not None and window.queue is not None
    output = window.queue.result(session.active)
    window.close()
    window.plot_numbers.show_svg(svg, None)  # the pool is shut down: no RuntimeError
    assert window.plot_numbers.numbers is None
    window._shown = None
    window._on_event(JobEvent(0, active, False, "ready", "", output))
    assert window._shown is None  # dropped, not drawn


def test_closing_waits_for_the_measurement_that_reads_the_cache(
    window: MainWindow, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After close no thread has a cached file open: Windows can't delete open files (#430)."""
    session = window.session
    assert session is not None
    active = session.active_id
    qtbot.waitUntil(lambda: window.full_svg(active) is not None, timeout=120_000)
    svg = window.full_svg(active)
    assert svg is not None
    reading, finished = threading.Event(), threading.Event()

    def slow_numbers(path: Path, *, profile: str | None = None) -> None:
        with path.open("rb"):
            reading.set()
            time.sleep(0.5)
        finished.set()
        raise ExportError("not measured")

    monkeypatch.setattr("penpath.gui.export.plot_numbers", slow_numbers)
    window.plot_numbers.show_svg(svg, "aquila-not-cached")
    assert reading.wait(30)
    window.close()
    assert finished.is_set()


def test_save_to_sd_card(window: MainWindow, qtbot: QtBot, tmp_path: Path) -> None:
    session = window.session
    assert session is not None
    active = session.active_id
    dialog = window.ask_export()
    qtbot.waitUntil(lambda: window.full_svg(active) is not None, timeout=120_000)
    dialog.refresh()
    assert dialog.card_button.isEnabled()
    dialog.profile_box.setCurrentText("generic")

    dialog.find_cards = list
    assert dialog.save_to_card() is None
    assert "No memory card" in dialog.status_label.text()

    card, other = tmp_path / "CARD", tmp_path / "STICK"
    card.mkdir()
    other.mkdir()
    dialog.find_cards = lambda: [other, card]
    offered: list[str] = []

    def name(where: Path, suggested: str) -> str:
        assert where == card
        offered.append(suggested)
        return suggested

    dialog.ask_card = lambda _cards: card
    dialog.ask_card_name = name
    first = dialog.save_to_card()
    assert first == card / "DOTS.gcode" and "G1" in first.read_text()
    assert "Eject" in dialog.status_label.text()
    assert dialog.save_to_card() == card / "DOTS2.gcode"
    assert offered == ["DOTS", "DOTS2"]

    first.write_text("mine")
    dialog.ask_card_name = lambda _card, _name: "DOTS.gcode"
    dialog.ask_overwrite = lambda _files: False
    assert dialog.save_to_card() is None and first.read_text() == "mine"
    dialog.ask_overwrite = lambda _files: True
    assert dialog.save_to_card() == first and first.read_text() != "mine"
    dialog.ask_card = lambda _cards: None
    assert dialog.save_to_card() is None
    assert list(other.iterdir()) == []


def test_cards_are_looked_up_in_the_system() -> None:
    """The computer's own disk is never offered (the runner may have no card)."""
    assert Path(Path.home().anchor) not in find_cards()
