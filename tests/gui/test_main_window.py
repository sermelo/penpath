"""The first window (#342): open a photo, a session, a drawing; zoom, pan, fit; layers."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QWheelEvent
from PySide6.QtWidgets import QMenu
from pytestqt.qtbot import QtBot

from penpath.core.convert import draw_project
from penpath.core.preview import PreviewError
from penpath.core.resolve import build_project
from penpath.core.session import SessionError, create_session, load_session, save_session
from penpath.gui.app import open_path
from penpath.gui.canvas import MAX_ZOOM, PreviewCanvas
from penpath.gui.help_panel import WordsDialog
from penpath.gui.main_window import MainWindow

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference"
CIRCLE = FIXTURES / "circle.png"
PHOTO = FIXTURES / "photo.jpg"

TWO_LAYERS = """<svg xmlns="http://www.w3.org/2000/svg"
 xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
 width="40mm" height="30mm" viewBox="0 0 40 30">
 <g inkscape:groupmode="layer" id="layer1" inkscape:label="red">
  <path d="M 5 5 L 35 5 M 5 20 L 35 20" stroke="#ff0000" stroke-width="1" fill="none"/>
 </g>
 <g inkscape:groupmode="layer" id="layer2" inkscape:label="blue">
  <path d="M 10 2 L 10 28" stroke="#0000ff" stroke-width="1" fill="none"/>
 </g>
</svg>
"""


@pytest.fixture
def window(qtbot: QtBot) -> MainWindow:
    win = MainWindow()
    qtbot.addWidget(win)
    win.show()
    return win


@pytest.fixture
def two_layers(tmp_path: Path) -> Path:
    path = tmp_path / "two.svg"
    path.write_text(TWO_LAYERS, encoding="utf-8")
    return path


def _pixel(canvas: PreviewCanvas, x_mm: float, y_mm: float) -> QColor:
    image = canvas._item.mipmap.image
    return image.pixelColor(round(x_mm * canvas.px_per_mm), round(y_mm * canvas.px_per_mm))


def test_the_window_starts_with_its_docks_and_menus(window: MainWindow) -> None:
    assert window.windowTitle() == "penpath"
    docks = {
        d.windowTitle() for d in (window.history_dock, window.inspector_dock, window.options_dock)
    }
    assert docks == {"History", "Inspector", "Options"}
    menus = [a.text() for a in window.menuBar().actions()]
    assert menus == ["&File", "&Edit", "&View", "&Help"]
    help_menu = window.menuBar().actions()[-1].menu()
    assert isinstance(help_menu, QMenu)
    help_menu.actions()[0].trigger()
    (words,) = window.findChildren(WordsDialog)
    assert words.isVisible()
    words.close()
    file_actions = [a.text() for a in window.menuBar().actions()[0].menu().actions() if a.text()]
    assert file_actions[:3] == ["&Open photo...", "Open &session...", "Open &drawing..."]
    assert window.canvas.image_size() == (0, 0)


def test_open_photo_shows_it_fitted_and_starts_an_unsaved_session(window: MainWindow) -> None:
    window.open_photo(PHOTO)
    from PIL import Image

    with Image.open(PHOTO) as photo:
        assert window.canvas.image_size() == photo.size
    assert window.session is not None
    assert window.session_folder is None
    assert "(not saved)" in window.windowTitle()
    assert window.history.tree.topLevelItemCount() == 1
    rect = window.canvas.mapFromScene(window.canvas._item.full_rect()).boundingRect()
    viewport = window.canvas.viewport().rect()
    assert rect.width() <= viewport.width() + 2
    assert rect.height() <= viewport.height() + 2


def test_zoom_wheel_and_fit(window: MainWindow) -> None:
    window.open_photo(CIRCLE)
    canvas = window.canvas
    fitted = canvas.zoom
    canvas.zoom_in()
    assert canvas.zoom == pytest.approx(fitted * 1.25)
    canvas.zoom_out()
    assert canvas.zoom == pytest.approx(fitted)
    centre = QPointF(canvas.viewport().rect().center())
    wheel = QWheelEvent(
        centre,
        canvas.mapToGlobal(centre.toPoint()).toPointF(),
        QPoint(0, 0),
        QPoint(0, 240),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    canvas.wheelEvent(wheel)
    assert canvas.zoom == pytest.approx(fitted * 1.25**2)
    for _ in range(100):
        canvas.zoom_in()
    assert canvas.zoom == pytest.approx(MAX_ZOOM)
    canvas.actual_size()
    assert canvas.zoom == pytest.approx(1.0)
    canvas.fit()
    assert canvas.zoom == pytest.approx(fitted)


def test_dragging_pans(window: MainWindow, qtbot: QtBot) -> None:
    window.open_photo(PHOTO)
    canvas = window.canvas
    for _ in range(4):
        canvas.zoom_in()
    bar = canvas.horizontalScrollBar()
    before = bar.value()
    start = canvas.viewport().rect().center()
    qtbot.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(canvas.viewport(), start + QPoint(-80, 0))
    qtbot.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=start + QPoint(-80, 0))
    assert bar.value() != before


def test_open_drawing_layers_and_travel(window: MainWindow, two_layers: Path) -> None:
    window.open_drawing(two_layers)
    canvas = window.canvas
    assert [(layer.id, layer.label) for layer in canvas.layers] == [
        ("layer1", "red"),
        ("layer2", "blue"),
    ]
    assert canvas.image_size() == (160, 120)
    assert _pixel(canvas, 20, 5).red() > 200 and _pixel(canvas, 20, 5).blue() < 80
    assert _pixel(canvas, 10, 25).blue() > 200
    labels = [a.text() for a in window.layers_menu.actions()]
    assert labels == ["red", "blue"]

    window.layers_menu.actions()[0].setChecked(False)
    assert not canvas.is_layer_visible("layer1")
    assert _pixel(canvas, 20, 5).name() == "#ffffff"
    assert _pixel(canvas, 10, 25).blue() > 200

    # Pen-up travel from the end of the first red line to the start of the second.
    canvas.set_layer_visible("layer1", True)
    assert _pixel(canvas, 20, 12.5).name() == "#ffffff"
    window.travel_action.setChecked(True)
    assert canvas.travel
    travel = _pixel(canvas, 20, 12.5)
    assert travel.name() != "#ffffff"


def test_an_empty_layer_shows_as_blank_paper(window: MainWindow, tmp_path: Path) -> None:
    path = tmp_path / "empty_layer.svg"
    path.write_text(TWO_LAYERS.replace('<path d="M 10 2 L 10 28"', '<desc d="M 10 2 L 10 28"'))
    window.open_drawing(path)
    assert len(window.canvas.layers) == 2
    assert _pixel(window.canvas, 20, 5).red() > 200


def test_a_penpath_svg_opens(window: MainWindow, tmp_path: Path) -> None:
    drawing = draw_project(build_project(CIRCLE, pfm="stipple", settings={"seed": 1}))
    svg = drawing.to_svg(tmp_path / "circle.svg", use_vpype=False)
    open_path(window, svg)
    assert len(window.canvas.layers) == 1
    assert window.windowTitle() == "circle.svg - penpath"
    bad = tmp_path / "bad.svg"
    bad.write_text("<svg", encoding="utf-8")
    with pytest.raises(PreviewError):
        window.open_drawing(bad)


def test_save_as_then_open_session(window: MainWindow, tmp_path: Path) -> None:
    window.open_photo(CIRCLE)
    folder = window.save_session_as(tmp_path / "circle")
    assert folder == tmp_path / "circle.penpath"
    assert (folder / "session.json").is_file()
    assert window.windowTitle() == "circle.penpath - penpath"
    assert window.save() == folder

    other = MainWindow()
    try:
        assert other.open_session(folder) == []
        assert other.session is not None
        assert other.canvas.image_size() == window.canvas.image_size()
    finally:
        other.close()


def test_a_session_tree_shows_in_history_and_selecting_a_node_checks_it_out(
    window: MainWindow, tmp_path: Path
) -> None:
    folder = tmp_path / "s.penpath"
    session = create_session(folder, CIRCLE)
    session.apply("draw", session.active.draft(), {"x": 1}, label="stipple")
    session.checkout(session.root_id)
    session.apply("draw", session.active.draft(), {"x": 2}, label="hatch")
    save_session(session, folder)

    open_path(window, folder)
    root = window.history.tree.topLevelItem(0)
    assert [root.child(i).text(0) for i in range(root.childCount())] == ["stipple", "hatch"]
    assert window.history.tree.currentItem().text(0) == "hatch"
    window.history.tree.setCurrentItem(root.child(0))
    assert window.session is not None
    assert window.session.active.label == "stipple"
    window.close()  # saves
    assert load_session(folder).session.active.label == "stipple"


def test_save_as_refuses_without_a_photo_or_into_a_full_folder(
    window: MainWindow, tmp_path: Path
) -> None:
    with pytest.raises(SessionError, match="open a photo"):
        window.save_session_as(tmp_path / "x")
    window.open_photo(CIRCLE)
    full = tmp_path / "full.penpath"
    full.mkdir()
    (full / "file").write_text("x", encoding="utf-8")
    with pytest.raises(SessionError, match="not empty"):
        window.save_session_as(full)
