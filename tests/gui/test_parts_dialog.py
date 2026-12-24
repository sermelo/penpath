"""The parts window (#469): suggest, select, merge, style, undo, and the step it makes."""

from __future__ import annotations

import threading
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QDialog
from pytestqt.qtbot import QtBot

import penpath.gui.parts_dialog as parts_module
from penpath.core.image.depth_model import ModelFile
from penpath.core.session import create_session
from penpath.core.session.tree import SessionError
from penpath.gui.main_window import MainWindow
from penpath.gui.parts_dialog import PartsDialog, style_names

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference"
CIRCLE = FIXTURES / "circle.png"  # generated, 400x400
FAKE = ModelFile("fake.onnx", "https://example.invalid/fake.onnx", "0" * 64, 5_000_000, "MIT")


def _quarters(image: Image.Image, **_options: object) -> np.ndarray:
    parts = np.ones((image.height, image.width), dtype=np.int32)
    parts[:, image.width // 2 :] += 1
    parts[image.height // 2 :] += 2
    return parts


@pytest.fixture(autouse=True)
def _stand_ins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parts_module, "suggest_parts", _quarters)
    monkeypatch.setattr(parts_module, "missing_models", lambda params: [])


def _wait(qtbot: QtBot, dialog: PartsDialog) -> None:
    task = dialog.task
    assert task is not None
    qtbot.waitUntil(lambda: not task.running, timeout=30_000)
    qtbot.wait(50)


@pytest.fixture
def dialog(qtbot: QtBot) -> PartsDialog:
    dialog = PartsDialog(Image.new("RGB", (200, 100), "gray"), "hatch")
    qtbot.addWidget(dialog)
    dialog.start()
    _wait(qtbot, dialog)
    return dialog


@pytest.fixture
def window(qtbot: QtBot, tmp_path: Path) -> MainWindow:
    folder = tmp_path / "s.penpath"
    create_session(folder, CIRCLE)
    win = MainWindow(workers=1, use_vpype=False)
    qtbot.addWidget(win)
    win.open_session(folder)
    win.ask_leave = lambda: "discard"
    return win


def test_clicks_select_and_merge(dialog: PartsDialog) -> None:
    assert [group.name for group in dialog.groups] == ["part 1", "part 2", "part 3", "part 4"]
    assert not dialog.apply_button.isEnabled() and not dialog.merge_button.isEnabled()
    dialog.click(QPointF(10, 10))
    dialog.click(QPointF(190, 10))
    dialog.click(QPointF(190, 90))
    dialog.click(QPointF(190, 90))  # again: not that one
    dialog.click(QPointF(500, 10))  # outside the photo
    assert dialog.selected() == [0, 1]
    dialog.merge_button.click()
    assert [sorted(group.numbers) for group in dialog.groups] == [[1, 2], [3], [4]]
    assert dialog.selected() == [0]
    dialog.list.topLevelItem(0).setText(0, "sky")  # as typing in the list does
    assert dialog.groups[0].name == "sky"
    dialog.split_button.click()
    assert len(dialog.groups) == 4 and dialog.selected() == [0, 1]


def test_treatment_and_undo(dialog: PartsDialog) -> None:
    dialog.select([0, 1])
    dialog.style_box.setCurrentIndex(dialog.style_box.findData("flow_hatch"))
    dialog.style_box.activated.emit(dialog.style_box.currentIndex())
    dialog.density_box.setValue(50)
    assert [(g.style, g.density) for g in dialog.groups[:2]] == [("flow_hatch", 0.5)] * 2
    assert dialog.list.topLevelItem(0).text(1) == "flow hatch, 50%"
    assert dialog.apply_button.isEnabled()
    dialog.set_style("contour")  # its spacing does not follow the pen: all its lines
    assert dialog.groups[0].density == 1.0 and not dialog.density_box.isEnabled()
    dialog.set_blank()
    assert dialog.groups[0].blank and not dialog.density_box.isEnabled()
    for _ in range(4):
        dialog.undo()
    assert all(group.plain for group in dialog.groups) and not dialog.apply_button.isEnabled()
    dialog.redo()
    assert dialog.groups[0].style == "flow_hatch"


def test_a_new_suggestion_can_be_undone(
    qtbot: QtBot, dialog: PartsDialog, monkeypatch: pytest.MonkeyPatch
) -> None:
    looked = threading.Event()

    def slow(image: Image.Image, **_options: object) -> np.ndarray:
        assert looked.wait(30)
        return _quarters(image)

    monkeypatch.setattr(parts_module, "suggest_parts", slow)
    dialog.select([0, 1])
    dialog.merge()
    dialog.suggest()
    assert not dialog.suggest_button.isEnabled()
    looked.set()
    _wait(qtbot, dialog)
    assert len(dialog.groups) == 4
    dialog.undo()
    assert len(dialog.groups) == 3


def test_model_is_only_downloaded_when_agreed(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(parts_module, "missing_models", lambda params: [FAKE])
    monkeypatch.setattr(parts_module, "find_spec", lambda name: object())
    asked: list[list[ModelFile]] = []
    dialog = PartsDialog(
        Image.new("RGB", (20, 20)), "hatch", ask_download=lambda m: bool(asked.append(m))
    )
    qtbot.addWidget(dialog)
    dialog.start()
    assert dialog.task is None and asked == []  # opening the window asks nothing
    assert dialog.suggest() is None and asked == [[FAKE]]
    dialog.method_box.setCurrentIndex(dialog.method_box.findData("colour"))
    assert dialog.suggest() is not None
    _wait(qtbot, dialog)
    assert len(dialog.groups) == 4


def test_failure_is_shown(qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(image: Image.Image, **_options: object) -> np.ndarray:
        raise ValueError("no luck")

    monkeypatch.setattr(parts_module, "suggest_parts", fail)
    dialog = PartsDialog(Image.new("RGB", (20, 20)), "hatch")
    qtbot.addWidget(dialog)
    dialog.suggest()
    _wait(qtbot, dialog)
    assert "no luck" in dialog.status.text() and dialog.suggest_button.isEnabled()


def test_every_style_can_be_chosen() -> None:
    names = style_names()
    assert "hatch" in names and "flow_hatch:single" in names and len(names) == len(set(names))


def test_apply_makes_a_step_that_opens_again(qtbot: QtBot, window: MainWindow) -> None:
    def choose(dialog: QDialog) -> bool:
        assert isinstance(dialog, PartsDialog)
        _wait(qtbot, dialog)
        dialog.select([0, 1])
        dialog.merge()
        dialog.rename(0, "sky")
        dialog.set_blank()
        return True

    window.run_dialog = choose
    window.inspector.parts_button.click()
    assert window.session is not None
    node = window.session.active
    assert node.label == "parts: sky blank"
    assert [layer.name for layer in node.draft().layers] == ["sky"]
    qtbot.waitUntil(lambda: node.status == "ready", timeout=60_000)

    def look(dialog: QDialog) -> bool:
        assert isinstance(dialog, PartsDialog) and dialog.task is None
        assert [group.name for group in dialog.groups] == ["sky", "part 3", "part 4"]
        assert not dialog.apply_button.isEnabled()
        dialog.select([0])
        dialog.set_style(None)
        assert dialog.apply_button.isEnabled()
        return True

    window.run_dialog = look
    cleared = window.open_parts()
    assert cleared is not None and cleared.draft().layers == []


def test_cancel_makes_no_step(window: MainWindow) -> None:
    window.run_dialog = lambda dialog: False
    assert window.open_parts() is None
    assert window.session is not None and window.session.active is window.session.root


def test_several_pens_are_refused_before_the_window_opens(window: MainWindow) -> None:
    window.inspector.palette_combo.setCurrentIndex(1)
    window.apply_draft()
    window.run_dialog = lambda dialog: pytest.fail("the window opened")
    with pytest.raises(SessionError, match="several pens"):
        window.open_parts()
