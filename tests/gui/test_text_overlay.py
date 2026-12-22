"""Texts dragged on the drawing: the overlay, the Inspector and the window (#331)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QKeyEvent
from pytestqt.qtbot import QtBot

from penpath.core.models import Paper, TextItem
from penpath.core.session import create_session, save_session, with_values
from penpath.core.text import layout_text
from penpath.gui.inspector import Inspector
from penpath.gui.main_window import MainWindow
from penpath.gui.text_overlay import TextHandle, bounds_of, moved, resized, turned

CIRCLE = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference" / "circle.png"
PAPER = Paper(name="a5", width_mm=148, height_mm=210, margin_mm=10)


def _box(item: TextItem) -> tuple[float, float, float, float]:
    box = bounds_of(layout_text(item, PAPER))
    assert box is not None
    return box


@pytest.mark.parametrize("at", ["left,top", "center,middle", "right,bottom"])
def test_moving_shifts_the_strokes_by_the_drag(at: str) -> None:
    item = TextItem(text="Owl", size_mm=12, at=at, rotation_deg=20)
    new = moved(item, PAPER, None, 7.0, -4.0)
    assert new.position is not None
    assert _box(new) == pytest.approx(
        [a + d for a, d in zip(_box(item), (7, -4, 7, -4), strict=True)], abs=0.02
    )


def test_resizing_keeps_the_anchor_and_stays_in_range() -> None:
    item = TextItem(text="Owl", size_mm=10, at="left,top")
    new = resized(item, 1.5)
    assert new.size_mm == 15 and new.position is None
    assert _box(new)[:2] == pytest.approx(_box(item)[:2])
    assert resized(item, 0).size_mm == 1
    assert resized(item, 1e6).size_mm == 500


def test_turning_keeps_the_middle_in_place() -> None:
    item = TextItem(text="Feliz Navidad", size_mm=10, at="right,bottom")
    new = turned(item, PAPER, None, 450)
    assert new.rotation_deg == 90
    (a0, b0, a1, b1), (c0, d0, c1, d1) = _box(item), _box(new)
    assert ((c0 + c1) / 2, (d0 + d1) / 2) == pytest.approx(((a0 + a1) / 2, (b0 + b1) / 2), abs=0.02)
    assert c1 - c0 < d1 - d0  # upright now


@pytest.fixture
def window(qtbot: QtBot, tmp_path: Path) -> MainWindow:
    folder = tmp_path / "s.penpath"
    session = create_session(folder, CIRCLE)
    project = with_values(
        session.active.draft(),
        {"pfm": "hatch", "paper.width_mm": 80, "paper.height_mm": 80, "paper.margin_mm": 5},
    )
    session.apply("draw", project, {"pfm": "hatch"}, label="hatch")
    save_session(session, folder)
    win = MainWindow(workers=1, use_vpype=False)
    qtbot.addWidget(win)
    win.show()
    win.ask_leave = lambda: "discard"
    win.open_session(folder)
    qtbot.waitUntil(lambda: win.canvas.source is not None, timeout=60_000)
    return win


def _add_text(window: MainWindow, qtbot: QtBot, **values: object) -> TextHandle:
    """Add a text on the open Text tab and wait for its preview."""
    window.inspector.tabs.setCurrentIndex(Inspector.TABS.index("Text"))
    window.inspector.text_list.add()
    window.inspector.edit_text(0, {"text": "Owl", "size_mm": 12.0, **values})
    qtbot.waitUntil(lambda: window._shown == ("draft", True), timeout=60_000)
    assert len(window.canvas.texts.handles) == 1
    return window.canvas.texts.handles[0]


def _press_drag(
    window: MainWindow, qtbot: QtBot, start: QPointF, end: QPointF, handle: TextHandle
) -> None:
    view = window.canvas
    first, last = (view.mapFromScene(handle.mapToScene(p)) for p in (start, end))
    port = view.viewport()
    qtbot.mousePress(port, Qt.MouseButton.LeftButton, pos=first)
    qtbot.mouseMove(port, first + QPoint(2, 2))
    qtbot.mouseMove(port, last)
    qtbot.mouseRelease(port, Qt.MouseButton.LeftButton, pos=last)


def test_a_mouse_drag_becomes_the_texts_position(window: MainWindow, qtbot: QtBot) -> None:
    handle = _add_text(window, qtbot)
    x0, y0, x1, y1 = handle.box
    middle = QPointF((x0 + x1) / 2, (y0 + y1) / 2)
    _press_drag(window, qtbot, middle, middle + QPointF(-20, -30), handle)
    item = window.inspector.draft_project().text[0]
    assert item.position is not None
    pixel = handle._screen_mm()
    assert handle.box[0] == pytest.approx(x0 - 20, abs=2 * pixel)
    assert handle.box[1] == pytest.approx(y0 - 30, abs=2 * pixel)
    # The form shows it, and Apply records one step with these settings.
    row = window.inspector.text_list.forms[0].rows["text.0.position"]
    assert tuple(row.editor.value()) == item.position  # type: ignore[arg-type]
    node = window.apply_draft()
    assert node is not None and node.project is not None
    assert node.kind == "finish" and node.project.text == [item]


def test_resize_and_turn_handles(window: MainWindow, qtbot: QtBot) -> None:
    handle = _add_text(window, qtbot, at="center,middle")
    corner = handle.handles()["size"]
    x0, y0, x1, y1 = handle.box
    middle = QPointF((x0 + x1) / 2, (y0 + y1) / 2)
    _press_drag(window, qtbot, corner, middle + (corner - middle) * 1.5, handle)
    assert window.inspector.draft_project().text[0].size_mm == pytest.approx(18, abs=1.5)
    turn = handle.handles()["turn"]
    arm = turn - middle
    _press_drag(window, qtbot, turn, middle + QPointF(-arm.y(), arm.x()), handle)
    assert window.inspector.draft_project().text[0].rotation_deg == pytest.approx(90, abs=3)


def test_arrow_keys_nudge(window: MainWindow, qtbot: QtBot) -> None:
    handle = _add_text(window, qtbot, position=[40.0, 40.0])
    for modifier in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier):
        handle.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Left, modifier))
    assert window.inspector.draft_project().text[0].position == (29.0, 40.0)


def test_shift_snaps_the_angle(window: MainWindow, qtbot: QtBot) -> None:
    handle = _add_text(window, qtbot, at="center,middle")
    x0, y0, x1, y1 = handle.box
    middle = QPointF((x0 + x1) / 2, (y0 + y1) / 2)
    handle._start_item = handle.item
    handle.drag("turn", middle + QPointF(10, 0), middle + QPointF(10, 6), snap=True)
    assert handle.item.rotation_deg == 30


def test_texts_show_only_on_the_text_tab(window: MainWindow, qtbot: QtBot) -> None:
    _add_text(window, qtbot)
    window.inspector.tabs.setCurrentIndex(0)
    assert window.canvas.texts.handles == []
    window.inspector.tabs.setCurrentIndex(Inspector.TABS.index("Text"))
    assert len(window.canvas.texts.handles) == 1
    window.inspector.discard()
    assert window.canvas.texts.handles == []


def test_a_text_relative_to_the_drawing_sits_where_it_is_plotted(
    window: MainWindow, qtbot: QtBot
) -> None:
    handle = _add_text(window, qtbot, relative_to="drawing", at="left,top")
    assert window.canvas.texts.ink is not None
    corner = [edge + handle.item.inset_mm for edge in window.canvas.texts.ink[:2]]
    assert handle.box[:2] == pytest.approx(corner, abs=0.01)


def test_fonts_have_samples(window: MainWindow, qtbot: QtBot) -> None:
    _add_text(window, qtbot)
    combo = window.inspector.text_list.forms[0].rows["text.0.font"].editor.combo  # type: ignore[attr-defined]
    assert combo.count() > 5
    assert all(not combo.itemIcon(i).isNull() for i in range(combo.count()))
