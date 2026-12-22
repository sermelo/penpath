"""Crop/rotate dialog, mask editor, background image steps, downloads, stale reruns (#350).

The models are replaced by stand-ins (``monkeypatch``), as in the core image
step tests; crop/rotate and denoise run for real.
"""

from __future__ import annotations

import threading
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from PySide6.QtCore import QPointF, QRectF
from pytestqt.qtbot import QtBot

from penpath.core.cancel import Cancelled
from penpath.core.image import cutout as cutout_module
from penpath.core.image import inpaint as inpaint_module
from penpath.core.image import prompt_mask as prompt_module
from penpath.core.image.depth_model import ModelFile
from penpath.core.session import create_session, edit_step, save_session
from penpath.core.session import image_steps as steps_module
from penpath.core.session.image_steps import current_image, needs_rerun
from penpath.gui.crop_dialog import CropDialog, rotated_size
from penpath.gui.main_window import MainWindow
from penpath.gui.mask_editor import MaskEditor, paint_marks
from penpath.gui.tasks import BackgroundTask, TaskControl, download_question

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference"
PHOTO = FIXTURES / "photo.jpg"  # CC0 lake, 1280x853
CIRCLE = FIXTURES / "circle.png"  # generated, 400x400
FAKE = ModelFile("fake.onnx", "https://example.invalid/fake.onnx", "0" * 64, 5_000_000, "MIT")


def _left_half(image: Image.Image) -> np.ndarray:
    mask = np.zeros((image.height, image.width))
    mask[:, : image.width // 2] = 1.0
    return mask


@pytest.fixture
def lake() -> Image.Image:
    return Image.open(PHOTO).convert("RGB")


@pytest.fixture
def window(qtbot: QtBot, tmp_path: Path) -> MainWindow:
    folder = tmp_path / "s.penpath"
    create_session(folder, CIRCLE)
    win = MainWindow(workers=1, use_vpype=False)
    qtbot.addWidget(win)
    win.open_session(folder)
    win.ask_leave = lambda: "discard"
    return win


def _no_downloads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every model counts as downloaded (the models themselves are stand-ins)."""
    import penpath.gui.main_window as window_module
    import penpath.gui.mask_editor as editor_module

    for module in (window_module, editor_module):
        monkeypatch.setattr(module, "missing_models", lambda params: [])


def _finish(qtbot: QtBot, task: BackgroundTask | None) -> None:
    assert task is not None
    qtbot.waitUntil(lambda: not task.running, timeout=60_000)
    qtbot.wait(50)  # let the queued signals arrive


# -- background tasks -------------------------------------------------------------------


def test_task_reports_progress_then_its_result(qtbot: QtBot) -> None:
    def work(control: TaskControl) -> int:
        control.progress("half", 1, 2)
        return 42

    task = BackgroundTask(work, "test")
    seen: list[tuple[str, int, int]] = []
    task.progressed.connect(lambda *args: seen.append(args))
    with qtbot.waitSignal(task.finished) as done:
        task.start()
    assert done.args == [42] and seen == [("half", 1, 2)]


def test_task_failures_and_cancel(qtbot: QtBot) -> None:
    failing = BackgroundTask(lambda c: 1 / 0, "fail")
    with qtbot.waitSignal(failing.failed) as error:
        failing.start()
    assert isinstance(error.args[0], ZeroDivisionError)

    started = threading.Event()

    def polite(control: TaskControl) -> None:
        started.set()
        while True:
            control.check()

    task = BackgroundTask(polite, "loop")
    with qtbot.waitSignal(task.cancelled):
        task.start()
        started.wait(5)
        task.cancel()
    assert task.wait(5)


def test_download_progress_stops_on_cancel() -> None:
    task = BackgroundTask(lambda c: None, "x")
    task.control.download_progress(1, 2)
    task.cancel()
    with pytest.raises(Cancelled):
        task.control.download_progress(2, 2)


def test_download_question_names_size_and_licence() -> None:
    text = download_question([FAKE])
    assert "fake.onnx: 5 MB, licence MIT" in text


# -- crop / rotate -----------------------------------------------------------------------


def test_crop_dialog_starts_unchanged(qtbot: QtBot, lake: Image.Image) -> None:
    dialog = CropDialog(lake)
    qtbot.addWidget(dialog)
    assert dialog.params() is None
    assert not dialog.apply_button.isEnabled()
    assert dialog.fields["width"].value() == 1280


def test_turns_and_free_angles(qtbot: QtBot, lake: Image.Image) -> None:
    dialog = CropDialog(lake)
    qtbot.addWidget(dialog)
    dialog.right_button.click()
    assert dialog.angle == -90 and dialog.picture_size == (853, 1280)
    assert dialog.params() == {"step": "crop_rotate", "rotate": -90}
    dialog.turn(180)
    assert dialog.angle == 90
    dialog.angle_box.setValue(10.0)
    assert dialog.picture_size == rotated_size((1280, 853), 10.0)
    assert dialog.picture_size[0] > 1280  # the canvas grows


def test_box_fields_drag_and_aspect(qtbot: QtBot, lake: Image.Image) -> None:
    dialog = CropDialog(lake)
    qtbot.addWidget(dialog)
    dialog.set_box(100, 50, 500, 450)
    assert dialog.box() == (100, 50, 500, 450)
    assert [dialog.fields[k].value() for k in ("left", "top", "width", "height")] == [
        100,
        50,
        400,
        400,
    ]
    dialog.fields["width"].setValue(300)
    assert dialog.box() == (100, 50, 400, 450)
    # Drag the bottom-right handle 50 px right; past the picture it stops at the edge.
    frame = dialog.frame
    frame.drag("br", QPointF(400, 450), QPointF(450, 450), QRectF(frame.rect))
    assert dialog.box() == (100, 50, 450, 450)
    frame.drag("move", QPointF(0, 0), QPointF(5000, 0), QRectF(frame.rect))
    assert dialog.box() == (930, 50, 1280, 450)
    dialog.aspect_box.setCurrentText("1:1")
    left, top, right, bottom = dialog.box() or (0, 0, 0, 0)
    assert right - left == bottom - top == 853
    frame.drag("r", QPointF(0, 0), QPointF(-200, 0), QRectF(frame.rect))
    left, top, right, bottom = dialog.box() or (0, 0, 0, 0)
    assert abs((right - left) - (bottom - top)) <= 1
    dialog.reset()
    assert dialog.params() is None


def test_crop_in_the_window_makes_one_step(window: MainWindow, qtbot: QtBot) -> None:
    def accept(dialog: object) -> bool:
        assert isinstance(dialog, CropDialog)
        dialog.turn(90)
        dialog.set_box(0, 0, 200, 100)
        return True

    window.run_dialog = accept  # type: ignore[assignment]
    _finish(qtbot, window.open_editor("crop"))
    node = window.session.active  # type: ignore[union-attr]
    assert node.params["box"] == [0, 0, 200, 100] and node.params["rotate"] == 90
    assert current_image(node).size == (200, 100)


def test_cancelled_editor_makes_nothing(window: MainWindow) -> None:
    window.run_dialog = lambda dialog: False  # type: ignore[assignment]
    assert window.open_editor("crop") is None
    assert len(window.session) == 1  # type: ignore[arg-type]


# -- mask editor: cut out -------------------------------------------------------------------


def test_cutout_marks_and_their_undo(qtbot: QtBot, lake: Image.Image) -> None:
    editor = MaskEditor(lake, "cutout")
    qtbot.addWidget(editor)
    assert editor.params() == {"step": "cutout", "refine": True, "subject": "people"}
    editor.subject_box.setCurrentText("any")
    assert editor.params()["subject"] == "any"
    editor.add_point(10, 20)
    editor.add_point(30, 40, keep=False)
    editor.add_box(500, 400, 100, 50)
    params = editor.params()
    assert params["points"] == [[10, 20]] and params["exclude"] == [[30, 40]]
    assert params["box"] == [100, 50, 500, 400] and "subject" not in params
    editor.undo()
    assert editor.params()["box"] is None
    editor.redo()
    assert editor.params()["box"] == [100, 50, 500, 400]
    editor.clear()
    assert editor.marks == [] and editor.redo_button.isEnabled()


def test_leave_out_points_alone_cannot_apply(qtbot: QtBot, lake: Image.Image) -> None:
    editor = MaskEditor(lake, "cutout")
    qtbot.addWidget(editor)
    editor.add_point(5, 5, keep=False)
    assert not editor.ready() and not editor.apply_button.isEnabled()
    editor.add_point(50, 50)
    assert editor.ready()


def test_clicks_place_marks(qtbot: QtBot, lake: Image.Image) -> None:
    editor = MaskEditor(lake, "cutout")
    qtbot.addWidget(editor)
    editor.set_tool("keep")
    editor.view.pressed.emit(QPointF(100, 100))
    editor.set_tool("box")
    editor.view.pressed.emit(QPointF(10, 10))
    editor.view.moved.emit(QPointF(200, 150))
    editor.view.released.emit(QPointF(200, 150))
    assert [m["kind"] for m in editor.marks] == ["keep", "box"]
    assert editor.params()["box"] == [10, 10, 200, 150]


def test_cutout_preview_shows_mask_and_result(
    qtbot: QtBot, lake: Image.Image, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_downloads(monkeypatch)
    monkeypatch.setattr(cutout_module, "subject_mask", lambda image, *a, **k: _left_half(image))
    editor = MaskEditor(lake, "cutout")
    qtbot.addWidget(editor)
    editor.set_view("mask")
    assert "Preview" in editor.status.text()
    _finish(qtbot, editor.preview())
    result = editor.preview_result()
    assert result is not None and result.mask is not None
    assert editor.view_mode == "mask"
    editor.set_view("result")
    editor.refine_box.setChecked(False)  # the preview no longer matches
    assert editor.preview_result() is None


def test_preview_asks_before_downloading(
    qtbot: QtBot, lake: Image.Image, monkeypatch: pytest.MonkeyPatch
) -> None:
    import penpath.gui.mask_editor as editor_module

    monkeypatch.setattr(editor_module, "missing_models", lambda params: [FAKE])
    downloaded: list[list[ModelFile]] = []
    monkeypatch.setattr(editor_module, "download_models", lambda m, p: downloaded.append(m))
    monkeypatch.setattr(prompt_module, "prompt_mask", lambda image, *a, **k: _left_half(image))
    editor = MaskEditor(lake, "cutout", ask_download=lambda models: False)
    qtbot.addWidget(editor)
    editor.add_point(10, 10)
    assert editor.preview() is None and "not downloaded" in editor.status.text()
    editor.ask_download = lambda models: True
    _finish(qtbot, editor.preview())
    assert downloaded == [[FAKE]] and editor.preview_result() is not None


def test_cutout_in_the_window_reuses_the_preview(
    window: MainWindow, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def fake(image: Image.Image, *args: object, **kwargs: object) -> np.ndarray:
        calls.append("mask")
        return _left_half(image)

    _no_downloads(monkeypatch)
    monkeypatch.setattr(cutout_module, "subject_mask", fake)

    def accept(dialog: object) -> bool:
        assert isinstance(dialog, MaskEditor)
        _finish(qtbot, dialog.preview())
        return True

    window.run_dialog = accept  # type: ignore[assignment]
    assert window.open_editor("cutout") is None  # applied at once
    node = window.session.active  # type: ignore[union-attr]
    assert calls == ["mask"]
    assert node.label == "cut out (people)" and current_image(node).mode == "RGBA"


# -- mask editor: erase ----------------------------------------------------------------------


def test_paint_marks_draws_strokes_and_rectangles() -> None:
    marks = [
        {"kind": "brush", "size": 10, "points": [(20, 20), (60, 20)]},
        {"kind": "rect", "box": [100, 100, 120, 130]},
    ]
    full = np.asarray(paint_marks(marks, (200, 200))) > 0
    assert full[20, 40] and full[110, 110] and not full[150, 20]
    half = np.asarray(paint_marks(marks, (100, 100), 0.5)) > 0
    assert half[10, 20] and half[55, 55]


def test_erase_brush_region_and_grow(qtbot: QtBot, lake: Image.Image) -> None:
    editor = MaskEditor(lake, "erase")
    qtbot.addWidget(editor)
    assert not editor.ready() and editor.grow() is None
    editor.set_tool("brush")
    editor.view.pressed.emit(QPointF(100, 100))
    editor.view.moved.emit(QPointF(300, 100))
    editor.view.released.emit(QPointF(300, 100))
    editor.add_box(600, 600, 700, 700)
    region = editor.region()
    assert region.shape == (853, 1280)
    assert region[100, 200] and region[650, 650] and not region[400, 400]
    editor.grow_box.setValue(12)
    assert editor.params() == {"step": "erase", "grow": 12}
    editor.set_view("mask")  # the painted mask, no model needed
    assert "Preview" not in editor.status.text()
    editor.undo()
    assert not editor.region()[650, 650]


def test_erase_in_the_window_stores_the_mask(
    window: MainWindow, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_downloads(monkeypatch)
    seen: dict[str, object] = {}

    def fake_erase(image: Image.Image, region: np.ndarray, **kwargs: object) -> Image.Image:
        seen["pixels"] = int(region.sum())
        seen.update(kwargs)
        return Image.new("RGB", image.size, "green")

    monkeypatch.setattr(inpaint_module, "erase", fake_erase)

    def accept(dialog: object) -> bool:
        assert isinstance(dialog, MaskEditor)
        dialog.add_box(10, 10, 50, 50)
        dialog.grow_box.setValue(3)
        return True

    window.run_dialog = accept  # type: ignore[assignment]
    _finish(qtbot, window.open_editor("erase"))
    node = window.session.active  # type: ignore[union-attr]
    assert node.params["step"] == "erase" and node.params["grow"] == 3
    assert Path(str(node.params["mask"])).is_file()
    assert seen["grow"] == 3 and seen["pixels"] == 40 * 40
    assert current_image(node).getpixel((0, 0)) == (0, 128, 0)


# -- downloads and reruns in the window --------------------------------------------------------


def test_missing_models_are_offered_first(
    window: MainWindow, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    import penpath.gui.main_window as window_module

    monkeypatch.setattr(window_module, "missing_models", lambda params: [FAKE])
    got: list[list[ModelFile]] = []
    monkeypatch.setattr(window_module, "download_models", lambda m, p: got.append(m))
    asked: list[list[ModelFile]] = []
    window.ask_download = lambda models: asked.append(models) or False  # type: ignore[assignment,func-returns-value]
    assert window.start_image_step({"step": "denoise"}) is None
    assert asked == [[FAKE]] and len(window.session) == 1  # type: ignore[arg-type]
    window.ask_download = lambda models: True
    _finish(qtbot, window.start_image_step({"step": "denoise"}))
    assert got == [[FAKE]] and len(window.session) == 2  # type: ignore[arg-type]


def test_one_background_task_at_a_time(window: MainWindow, qtbot: QtBot) -> None:
    first = window.start_image_step({"step": "denoise"})
    assert window.start_image_step({"step": "denoise"}) is None
    assert "still running" in window.statusBar().currentMessage()
    _finish(qtbot, first)


@pytest.mark.parametrize("instant", [False, True], ids=["thread", "instant"])
def test_stale_steps_run_again_when_shown(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, instant: bool
) -> None:
    """The step runs once and its drawing follows, also when it ends before start returns."""
    runs: list[str] = []
    start = BackgroundTask.start

    def counted(task: BackgroundTask) -> None:
        runs.append(task.name)
        assert len(runs) < 5, "the step runs again and again"
        if instant:
            task.running = True
            task._run()
        else:
            start(task)

    monkeypatch.setattr(BackgroundTask, "start", counted)
    folder = tmp_path / "s.penpath"
    session = create_session(folder, CIRCLE)
    turned = session.root.draft()
    turned.image.auto_orient = False
    first = session.apply("image", turned, label="no orient")
    clean = steps_module.denoise(session, folder, strength=0.5)
    session.apply("draw", session.active.draft(), label="draw")
    replayed = edit_step(session, first.id, {"image.auto_orient": True})
    stale_id = replayed.nodes[clean.id].id
    draw_id = session.active_id
    save_session(session, folder)

    win = MainWindow(workers=1, use_vpype=False)
    qtbot.addWidget(win)
    win.ask_leave = lambda: "discard"
    win.open_session(folder)
    assert win.session is not None and win.session.active_id == draw_id
    assert win.full_svg(draw_id) is None  # never drawn from the placeholder picture
    qtbot.waitUntil(lambda: not needs_rerun(win.session.node(stale_id)), timeout=60_000)  # type: ignore[union-attr]
    node = win.session.node(stale_id)
    assert node.status in ("new", "ready")
    assert win.session.node(draw_id).draft().image.path == node.draft().image.path
    assert win.queue is not None
    qtbot.waitUntil(lambda: win.full_svg(draw_id) is not None, timeout=120_000)
    assert len(runs) == 1
