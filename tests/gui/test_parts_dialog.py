"""The parts window (#469): suggest, select, merge, style, undo, and the step it makes."""

from __future__ import annotations

import threading
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtWidgets import QDialog
from pytestqt.qtbot import QtBot

import penpath.gui.parts_dialog as parts_module
from penpath.core.image.depth_model import ModelFile
from penpath.core.session import create_session
from penpath.core.session.tree import SessionError
from penpath.gui.main_window import MainWindow
from penpath.gui.parts_dialog import PartsDialog, Tool, style_names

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


def _drag(qtbot: QtBot, dialog: PartsDialog, tool: Tool, *spots: tuple[int, int]) -> None:
    """Press, move and release the mouse over the photo, at photo pixels."""
    dialog.set_tool(tool)
    places: list[QPoint] = [dialog.view.mapFromScene(QPointF(*spot)) for spot in spots]
    mouse = dialog.view.viewport()
    qtbot.mousePress(mouse, Qt.MouseButton.LeftButton, pos=places[0])
    for place in places[1:]:
        qtbot.mouseMove(mouse, place)
        dialog._moved(dialog.view.mapToScene(place))  # offscreen moves carry no button
    qtbot.mouseRelease(mouse, Qt.MouseButton.LeftButton, pos=places[-1])


@pytest.fixture
def shown(qtbot: QtBot, dialog: PartsDialog) -> PartsDialog:
    dialog.show()
    qtbot.waitExposed(dialog)
    return dialog


def test_rectangle_makes_a_part_and_the_brush_goes_on_with_it(
    qtbot: QtBot, shown: PartsDialog
) -> None:
    _drag(qtbot, shown, "rect", (20, 20), (60, 40))
    assert shown.parts is not None
    assert shown.groups[0].name == "region 5" and shown.selected() == [0]
    area = int((shown.parts == 5).sum())
    assert abs(area - 800) < 100
    assert shown.target == "add"
    shown.brush_box.setValue(10)
    _drag(qtbot, shown, "brush", (60, 30), (120, 30))
    assert len(shown.groups) == 5 and shown.parts[30, 110] == 5
    assert int((shown.parts == 5).sum()) > area
    shown.undo()
    assert int((shown.parts == 5).sum()) == area
    shown.undo()
    assert len(shown.groups) == 4


def test_take_away_needs_one_selected_part(qtbot: QtBot, shown: PartsDialog) -> None:
    before = shown.parts
    shown.set_tool("brush")
    shown.set_target("erase")
    assert "Select one part" in shown.status.text()
    _drag(qtbot, shown, "brush", (90, 20), (99, 20))
    assert shown.parts is before
    shown.select([0])
    _drag(qtbot, shown, "brush", (95, 20), (99, 20))
    assert shown.parts is not None and shown.parts[20, 97] == 2
    assert shown.selected() == [0] and shown.target == "erase"


def test_object_and_box_use_the_model(
    qtbot: QtBot, shown: PartsDialog, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[dict[str, object]] = []

    def find(image: Image.Image, params: dict[str, object], **_options: object) -> np.ndarray:
        asked.append(params)
        mask = np.zeros((image.height, image.width))
        if len(asked) < 3:
            mask[40:60, 80:120] = 1.0
        return mask

    monkeypatch.setattr(parts_module, "cutout_mask", find)
    _drag(qtbot, shown, "object", (100, 50))
    _wait(qtbot, shown)
    assert shown.parts is not None and int((shown.parts == 5).sum()) == 800
    shown.set_target("new")
    _drag(qtbot, shown, "box", (70, 30), (130, 70))
    _wait(qtbot, shown)
    assert asked[0]["points"] and asked[1]["box"]
    assert shown.groups[0].numbers == {6} and len(shown.groups) == 5  # it took all of part 5
    _drag(qtbot, shown, "object", (10, 10))
    _wait(qtbot, shown)
    assert "No object" in shown.status.text() and len(shown.groups) == 5


def test_a_region_without_suggestions(qtbot: QtBot) -> None:
    dialog = PartsDialog(Image.new("RGB", (40, 20)), "hatch")
    qtbot.addWidget(dialog)
    dialog.mark_region({"kind": "rect", "box": (0, 0, 10, 10)})
    assert [group.name for group in dialog.groups] == ["region 2", "the rest"]


def test_suggesting_again_keeps_what_was_made_by_hand(
    qtbot: QtBot, dialog: PartsDialog, monkeypatch: pytest.MonkeyPatch
) -> None:
    given: list[np.ndarray] = []

    def suggest(image: Image.Image, *, own: list[np.ndarray], **_options: object) -> np.ndarray:
        given.extend(own)
        return np.where(own[0], 1, 1 + _quarters(image)).astype(np.int32)

    monkeypatch.setattr(parts_module, "suggest_parts", suggest)
    dialog.mark_region({"kind": "rect", "box": (0, 0, 50, 20)})
    dialog.rename(0, "hat")
    dialog.suggest()
    _wait(qtbot, dialog)
    assert int(given[0].sum()) == 1000
    assert [group.name for group in dialog.groups] == [
        "hat",
        "part 2",
        "part 3",
        "part 4",
        "part 5",
    ]


def test_undo_forgets_what_takes_too_much_memory(
    dialog: PartsDialog, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(parts_module, "_UNDO_BYTES", 3 * 200 * 100 * 4)
    for left in range(0, 60, 10):
        dialog.set_target("new")
        dialog.mark_region({"kind": "rect", "box": (left, 0, left + 10, 10)})
    assert len(dialog._undo) == 3


def test_a_part_gets_its_own_pen(dialog: PartsDialog) -> None:
    dialog.select([0])
    assert dialog.pen_box.currentText() == "main pen" and dialog.pen_list.isHidden()
    red = next(i for i in range(dialog.pen_box.count()) if "red" in dialog.pen_box.itemText(i))
    dialog.pen_box.setCurrentIndex(red)
    dialog.pen_box.activated.emit(red)
    pen = dialog.groups[0].pen
    assert pen is not None and pen.name == "red_fine"
    assert dialog.list.topLevelItem(0).text(1) == "main style, red_fine"
    assert dialog.apply_button.isEnabled() and not dialog.pen_list.isHidden()
    dialog.pen_list._set(0, "width_mm", 0.7)  # as its width box does
    changed = dialog.groups[0].pen
    assert changed is not None and (changed.width_mm, changed.color) == (0.7, "red")
    dialog.select([1])
    dialog.set_pen(changed)  # another part's pen is offered, too
    dialog.select([0, 1])
    assert dialog.pen_box.currentText() == "red fine, 0.7 mm"
    dialog.select([1, 2])
    assert dialog.pen_box.currentIndex() == -1 and dialog.pen_list.isHidden()
    dialog.set_style("contour")
    assert dialog.groups[1].pen == changed and dialog.groups[2].pen is None
    dialog.set_blank()
    assert dialog.groups[1].pen is None and not dialog.pen_box.isEnabled()


def test_advice_is_undoable_and_says_when_there_is_none(dialog: PartsDialog) -> None:
    """The photo here is one flat colour: its four parts look the same."""
    dialog.group_button.click()
    assert len(dialog.groups) == 1 and "4 parts are now 1" in dialog.status.text()
    dialog.group_button.click()
    assert "Nothing more" in dialog.status.text() and len(dialog._undo) == 2
    dialog.undo()
    dialog.select([0])
    dialog.styles_button.click()  # a photo is not left all blank
    assert all(group.plain for group in dialog.groups) and dialog.selected() == [0]


def test_advice_needs_parts(qtbot: QtBot) -> None:
    empty = PartsDialog(Image.new("RGB", (40, 20)), "hatch")
    qtbot.addWidget(empty)
    assert not empty.group_button.isEnabled() and not empty.styles_button.isEnabled()
    empty.mark_region({"kind": "rect", "box": (0, 0, 10, 10)})
    assert empty.group_button.isEnabled() and empty.styles_button.isEnabled()
