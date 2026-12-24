"""Mark what to keep or erase on the picture (#350): the GUI side of ``cutout`` and ``erase``.

**Cut out**: with no marks the subject model finds the subject (``people`` or
``any``); keep points, leave-out points and a box send it to MobileSAM
instead, as ``penpath cutout --point/--exclude/--box`` do. **Erase**: paint
the region with a brush or drag rectangles; it is grown by ``grow`` pixels
(auto: 0.8 % of the long side) and filled by LaMa.

The picture can be seen as it is (Original), as the mask, or as the result;
Preview computes the last two in the background (Cancel stops it), and Apply
reuses a preview that is still current. Marks have their own undo (Ctrl+Z,
Ctrl+Shift+Z) inside the editor; Apply makes one step in the session.
Coordinates are pixels of the full-size picture; the screen shows a smaller copy.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Literal, cast

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageDraw
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGraphicsItem,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from penpath.core.image.depth_model import ModelFile
from penpath.core.session.image_steps import (
    ImageResult,
    compute,
    cutout_params,
    download_models,
    missing_models,
)
from penpath.gui.canvas import pil_to_qimage
from penpath.gui.language import mark, say, tr
from penpath.gui.tasks import BackgroundTask, TaskControl

Mode = Literal["cutout", "erase"]
View = Literal["original", "mask", "result"]
Tool = Literal["subject", "keep", "exclude", "box", "brush", "rect"]

PREVIEW_LONG_SIDE = 1600
"""Longest side of the on-screen copy (the erase brush paints at full size)."""

TOOLS: dict[Mode, tuple[tuple[Tool, str, str], ...]] = {
    "cutout": (
        ("subject", mark("Whole subject"), mark("No marks: the subject model finds the subject")),
        ("keep", mark("Keep point"), mark("Click on what to keep (MobileSAM)")),
        (
            "exclude",
            mark("Leave-out point"),
            mark("Click on what to leave out (with a keep point or box)"),
        ),
        ("box", mark("Box"), mark("Drag a box round what to keep (one box)")),
    ),
    "erase": (
        ("brush", mark("Brush"), mark("Paint over what to erase")),
        ("rect", mark("Rectangle"), mark("Drag a rectangle to erase")),
    ),
}

VIEW_TEXT: dict[View, str] = {
    "original": mark("Original"),
    "mask": mark("Mask"),
    "result": mark("Result"),
}

_OVERLAY = (255, 40, 40, 140)
_KEEP = QColor("#2fbf71")
_EXCLUDE = QColor("#e5484d")


def _shrunk(image: Image.Image) -> Image.Image:
    shrink = min(1.0, PREVIEW_LONG_SIDE / max(image.size))
    if shrink >= 1.0:
        return image.copy()
    return image.resize((max(1, round(image.width * shrink)), max(1, round(image.height * shrink))))


def paint_marks(
    marks: list[dict[str, Any]], size: tuple[int, int], scale: float = 1.0
) -> Image.Image:
    """Draw erase marks (brush strokes, rectangles) as a white-on-black ``L`` picture.

    ``size`` is the picture drawn into; mark coordinates are full-size pixels,
    multiplied by ``scale`` first.
    """
    canvas = Image.new("L", size, 0)
    draw = ImageDraw.Draw(canvas)
    for drawn in marks:
        if drawn["kind"] == "rect":
            left, top, right, bottom = (v * scale for v in drawn["box"])
            # PIL fills both edges; a box's right and bottom are exclusive.
            draw.rectangle((left, top, max(left, right - 1), max(top, bottom - 1)), fill=255)
        elif drawn["kind"] == "brush":
            width = max(1.0, drawn["size"] * scale)
            points = [(x * scale, y * scale) for x, y in drawn["points"]]
            if len(points) > 1:
                draw.line(points, fill=255, width=round(width), joint="curve")
            radius = width / 2
            for x, y in (points[0], points[-1]):
                draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=255)
    return canvas


class MarkView(QGraphicsView):
    """The picture; reports mouse presses and drags in picture pixels; the wheel zooms."""

    pressed = Signal(QPointF)
    moved = Signal(QPointF)
    released = Signal(QPointF)

    def __init__(self, scene: QGraphicsScene) -> None:
        super().__init__(scene)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setMinimumSize(560, 420)
        self.setMouseTracking(False)

    def fit(self) -> None:
        """Show the whole picture."""
        rect = self.sceneRect()
        if not rect.isEmpty():
            self.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)

    def wheelEvent(self, event: QWheelEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Zoom at the cursor."""
        factor = 1.2 if event.angleDelta().y() > 0 else 1 / 1.2
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.scale(factor, factor)

    def resizeEvent(self, event: object) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Keep the picture fitted."""
        super().resizeEvent(event)  # type: ignore[arg-type]
        self.fit()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Report a left press."""
        if event.button() == Qt.MouseButton.LeftButton:
            self.pressed.emit(self.mapToScene(event.position().toPoint()))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Report a left drag."""
        if event.buttons() & Qt.MouseButton.LeftButton:
            self.moved.emit(self.mapToScene(event.position().toPoint()))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Report a left release."""
        if event.button() == Qt.MouseButton.LeftButton:
            self.released.emit(self.mapToScene(event.position().toPoint()))


class MaskEditor(QDialog):
    """Cut out or erase with marks on the picture; Apply makes the step.

    Parameters
    ----------
    image : PIL.Image.Image
        The active step's full-size picture.
    mode : Mode
        ``cutout`` or ``erase``.
    ask_download : Callable[[list[ModelFile]], bool] | None, optional
        Asks before Preview downloads missing models; ``None`` never downloads.
    """

    def __init__(
        self,
        image: Image.Image,
        mode: Mode,
        *,
        ask_download: Callable[[list[ModelFile]], bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Cut out") if mode == "cutout" else tr("Erase"))
        self.image = image
        self.mode: Mode = mode
        self.ask_download = ask_download
        self.small = _shrunk(image)
        self.scale_down = self.small.width / image.width
        self.marks: list[dict[str, Any]] = []
        self.redo_marks: list[dict[str, Any]] = []
        self.tool: Tool = TOOLS[mode][0][0]
        self.view_mode: View = "original"
        self._preview: tuple[str, ImageResult] | None = None
        """The last preview and the marks/options it was made from."""
        self.task: BackgroundTask | None = None
        self._drag_start: QPointF | None = None
        self._stroke: dict[str, Any] | None = None

        self.scene = QGraphicsScene(self)
        self.picture = QGraphicsPixmapItem()
        self.picture.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.overlay = QGraphicsPixmapItem()
        self.overlay.setZValue(1)
        for item in (self.picture, self.overlay):
            self.scene.addItem(item)
        self._mark_items: list[QGraphicsItem] = []
        self._rubber = self.scene.addRect(QRectF(), QPen(QColor("white"), 0, Qt.PenStyle.DashLine))
        self._rubber.setZValue(3)
        self._rubber.hide()
        self.scene.setSceneRect(QRectF(0, 0, image.width, image.height))
        self.view = MarkView(self.scene)
        self.view.pressed.connect(self._pressed)
        self.view.moved.connect(self._moved)
        self.view.released.connect(self._released)

        side = QFormLayout()
        self.tool_group = QButtonGroup(self)
        tools_box = QVBoxLayout()
        for name, text, tip in TOOLS[mode]:
            button = QRadioButton(say(text))
            button.setToolTip(say(tip))
            button.setProperty("tool", name)
            button.setChecked(name == self.tool)
            self.tool_group.addButton(button)
            tools_box.addWidget(button)
        self.tool_group.buttonClicked.connect(lambda b: self.set_tool(b.property("tool")))
        side.addRow(tr("Tool"), tools_box)
        if mode == "cutout":
            self.subject_box = QComboBox()
            self.subject_box.addItems(["people", "any"])
            self.subject_box.setToolTip(tr("people: U2-Net; any: IS-Net (toys, animals, objects)"))
            self.part_box = QComboBox()
            self.part_box.addItems(["auto", "whole", "part", "detail"])
            self.part_box.setToolTip(tr("With marks: which of MobileSAM's answers"))
            self.refine_box = QCheckBox(tr("Snap edges to the photo"))
            self.refine_box.setChecked(True)
            side.addRow(tr("Subject"), self.subject_box)
            side.addRow(tr("Part"), self.part_box)
            side.addRow("", self.refine_box)
            for signal in (
                self.subject_box.currentTextChanged,
                self.part_box.currentTextChanged,
                self.refine_box.toggled,
            ):
                signal.connect(self._options_changed)
        else:
            self.brush_box = QSpinBox()
            self.brush_box.setRange(2, 1000)
            self.brush_box.setValue(max(8, round(max(image.size) * 0.03)))
            self.brush_box.setSuffix(" px")
            self.grow_box = QSpinBox()
            self.grow_box.setRange(-1, 500)
            self.grow_box.setValue(-1)
            self.grow_box.setSpecialValueText("auto")
            self.grow_box.setSuffix(" px")
            self.grow_box.setToolTip(tr("Grow the region first; auto: 0.8 % of the long side"))
            self.grow_box.valueChanged.connect(self._options_changed)
            side.addRow(tr("Brush"), self.brush_box)
            side.addRow(tr("Grow"), self.grow_box)

        self.view_group = QButtonGroup(self)
        views = QHBoxLayout()
        for view_name, view_text in VIEW_TEXT.items():
            view_button = QRadioButton(say(view_text))
            view_button.setProperty("view", view_name)
            view_button.setChecked(view_name == "original")
            self.view_group.addButton(view_button)
            views.addWidget(view_button)
        self.view_group.buttonClicked.connect(lambda b: self.set_view(b.property("view")))
        side.addRow(tr("Show"), views)
        self.undo_button = QPushButton(tr("Undo"))
        self.redo_button = QPushButton(tr("Redo"))
        self.clear_button = QPushButton(tr("Clear"))
        self.undo_button.clicked.connect(self.undo)
        self.redo_button.clicked.connect(self.redo)
        self.clear_button.clicked.connect(self.clear)
        history = QHBoxLayout()
        for history_button in (self.undo_button, self.redo_button, self.clear_button):
            history.addWidget(history_button)
        side.addRow(tr("Marks"), history)
        self.preview_button = QPushButton(tr("Preview"))
        self.preview_button.setToolTip(tr("Compute the mask and the result (runs the model)"))
        self.preview_button.clicked.connect(self.preview)
        side.addRow("", self.preview_button)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setProperty("class", "muted")
        side.addRow(self.status)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.hide()
        self.stop_button = QPushButton(tr("Cancel preview"))
        self.stop_button.hide()
        self.stop_button.clicked.connect(self._stop)
        side.addRow(self.progress)
        side.addRow(self.stop_button)
        panel = QWidget()
        panel.setLayout(side)
        panel.setMinimumWidth(300)  # wider when a language's texts need it
        panel.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)

        body = QHBoxLayout()
        body.addWidget(self.view, 1)
        body.addWidget(panel)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel
        )
        self.apply_button = self.buttons.button(QDialogButtonBox.StandardButton.Apply)
        self.apply_button.clicked.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(body, 1)
        layout.addWidget(self.buttons)
        QShortcut(QKeySequence.StandardKey.Undo, self, self.undo)
        QShortcut(QKeySequence.StandardKey.Redo, self, self.redo)
        self.resize(1100, 760)
        self._refresh()

    # -- what the editor makes -----------------------------------------------------

    def params(self) -> dict[str, object]:
        """Return the step's parameters (an erase's mask is not stored yet: see :meth:`region`)."""
        if self.mode == "erase":
            return {"step": "erase", "grow": self.grow()}
        points = [(m["x"], m["y"]) for m in self.marks if m["kind"] == "keep"]
        exclude = [(m["x"], m["y"]) for m in self.marks if m["kind"] == "exclude"]
        boxes = [m["box"] for m in self.marks if m["kind"] == "box"]
        return cutout_params(
            subject=cast("Any", self.subject_box.currentText()),
            points=points,
            exclude=exclude if (points or boxes) else [],
            box=tuple(boxes[-1]) if boxes else None,
            part=cast("Any", self.part_box.currentText()),
            refine=self.refine_box.isChecked(),
        )

    def grow(self) -> int | None:
        """Return an erase's growth in pixels; ``None`` for auto."""
        value = self.grow_box.value()
        return None if value < 0 else value

    def region(self) -> NDArray[np.bool_]:
        """Return the painted erase region at the picture's full size (True = erase)."""
        return np.asarray(paint_marks(self.marks, self.image.size)) >= 128

    def ready(self) -> bool:
        """Whether Apply can run: a cut-out always can, an erase needs a painted region."""
        if self.mode == "cutout":
            marked = self.params().get("points") or self.params().get("box") is not None
            return bool(marked) or not any(m["kind"] == "exclude" for m in self.marks)
        return bool(self.marks)

    def preview_result(self) -> ImageResult | None:
        """Return the preview, if it was made from the current marks and options."""
        if self._preview is not None and self._preview[0] == self._key():
            return self._preview[1]
        return None

    def _key(self) -> str:
        return json.dumps([self.params(), self.marks], default=str, sort_keys=True)

    # -- marks -------------------------------------------------------------------------

    def set_tool(self, tool: Tool) -> None:
        """Choose what a click or drag on the picture does."""
        self.tool = tool
        for button in self.tool_group.buttons():
            button.setChecked(button.property("tool") == tool)

    def add_mark(self, mark: dict[str, Any]) -> None:
        """Add a mark (undoable); a new box replaces the old one when undone back."""
        self.marks.append(mark)
        self.redo_marks.clear()
        self._refresh()

    def add_point(self, x: float, y: float, *, keep: bool = True) -> None:
        """Mark a keep (or leave-out) point, in full-size pixels."""
        self.add_mark({"kind": "keep" if keep else "exclude", "x": round(x), "y": round(y)})

    def add_box(self, left: float, top: float, right: float, bottom: float) -> None:
        """Mark a box (a cut-out keeps what is inside; an erase erases it)."""
        box = [round(min(left, right)), round(min(top, bottom))]
        box += [round(max(left, right)), round(max(top, bottom))]
        if box[2] - box[0] < 2 or box[3] - box[1] < 2:
            return
        self.add_mark({"kind": "box" if self.mode == "cutout" else "rect", "box": box})

    def add_stroke(self, points: list[tuple[float, float]], size: int | None = None) -> None:
        """Add a brush stroke through ``points`` (full-size pixels)."""
        if not points:
            return
        width = size if size is not None else self.brush_box.value()
        stroke = [(round(x), round(y)) for x, y in points]
        self.add_mark({"kind": "brush", "size": width, "points": stroke})

    def undo(self) -> None:
        """Take back the last mark."""
        if self.marks:
            self.redo_marks.append(self.marks.pop())
            self._refresh()

    def redo(self) -> None:
        """Put back the last mark taken back."""
        if self.redo_marks:
            self.marks.append(self.redo_marks.pop())
            self._refresh()

    def clear(self) -> None:
        """Remove every mark (undoable one by one is not kept: Clear is a fresh start)."""
        if self.marks:
            self.redo_marks = list(reversed(self.marks))
            self.marks = []
            self._refresh()

    # -- mouse ---------------------------------------------------------------------------

    def _inside(self, point: QPointF) -> QPointF:
        return QPointF(
            min(max(point.x(), 0.0), self.image.width - 1.0),
            min(max(point.y(), 0.0), self.image.height - 1.0),
        )

    def _pressed(self, point: QPointF) -> None:
        point = self._inside(point)
        if self.tool in ("keep", "exclude"):
            self.add_point(point.x(), point.y(), keep=self.tool == "keep")
        elif self.tool in ("box", "rect"):
            self._drag_start = point
            self._rubber.setRect(QRectF(point, point))
            self._rubber.show()
        elif self.tool == "brush":
            self._stroke = {
                "kind": "brush",
                "size": self.brush_box.value(),
                "points": [(round(point.x()), round(point.y()))],
            }
            self._draw_overlay([*self.marks, self._stroke])
        elif self.tool == "subject":
            self.status.setText(tr("Whole subject needs no marks: press Preview or Apply."))

    def _moved(self, point: QPointF) -> None:
        point = self._inside(point)
        if self._drag_start is not None:
            self._rubber.setRect(QRectF(self._drag_start, point).normalized())
        elif self._stroke is not None:
            self._stroke["points"].append((round(point.x()), round(point.y())))
            self._draw_overlay([*self.marks, self._stroke])

    def _released(self, point: QPointF) -> None:
        point = self._inside(point)
        if self._drag_start is not None:
            start, self._drag_start = self._drag_start, None
            self._rubber.hide()
            self.add_box(start.x(), start.y(), point.x(), point.y())
        elif self._stroke is not None:
            stroke, self._stroke = self._stroke, None
            self.add_stroke(stroke["points"], stroke["size"])

    # -- showing -------------------------------------------------------------------------

    def set_view(self, view: View) -> None:
        """Show the picture as it is, the mask, or the result (the last two need a preview)."""
        self.view_mode = view
        for button in self.view_group.buttons():
            button.setChecked(button.property("view") == view)
        self._refresh()

    def _refresh(self) -> None:
        """Redraw the picture, overlay and marks; update the buttons."""
        result = self.preview_result()
        shown = self.small
        overlay = True
        if self.view_mode == "mask":
            if self.mode == "erase":
                shown = paint_marks(self.marks, self.small.size, self.scale_down)
                overlay = False
            elif result is not None and result.mask is not None:
                mask = Image.fromarray((np.clip(result.mask, 0, 1) * 255).astype(np.uint8))
                shown = mask.resize(self.small.size)
                overlay = False
        elif self.view_mode == "result" and result is not None:
            shown = _shrunk(_on_checks(result.image))
            overlay = False
        self.picture.setPixmap(QPixmap.fromImage(pil_to_qimage(shown)))
        self.picture.setScale(self.image.width / shown.width)
        if self.mode == "erase" and overlay:
            self._draw_overlay(self.marks)
        else:
            self.overlay.setPixmap(QPixmap())
        self._draw_marks(visible=overlay)
        needs = self.view_mode != "original" and result is None
        needs = needs and not (self.mode == "erase" and self.view_mode == "mask")
        if self.task is not None and self.task.running:
            pass
        elif needs:
            self.status.setText(tr("Press Preview to compute the mask and the result."))
        elif self.mode == "cutout" and self.marks and not self.params().get("points"):
            if not self.params().get("box"):
                self.status.setText(tr("Leave-out points need a keep point or a box."))
            else:
                self.status.setText("")
        elif self.mode == "cutout" and not self.marks:
            self.status.setText(tr("No marks: the subject model finds the subject."))
        else:
            self.status.setText("")
        self.undo_button.setEnabled(bool(self.marks))
        self.redo_button.setEnabled(bool(self.redo_marks))
        self.clear_button.setEnabled(bool(self.marks))
        busy = self.task is not None and self.task.running
        self.preview_button.setEnabled(self.ready() and not busy)
        self.apply_button.setEnabled(self.ready() and not busy)

    def _draw_overlay(self, marks: list[dict[str, Any]]) -> None:
        painted = paint_marks(marks, self.small.size, self.scale_down)
        colour = Image.new("RGBA", self.small.size, _OVERLAY)
        clear = Image.new("RGBA", self.small.size, (0, 0, 0, 0))
        layer = Image.composite(colour, clear, painted)
        self.overlay.setPixmap(QPixmap.fromImage(pil_to_qimage(layer)))
        self.overlay.setScale(self.image.width / self.small.width)

    def _draw_marks(self, *, visible: bool) -> None:
        for old in self._mark_items:
            self.scene.removeItem(old)
        self._mark_items = []
        if not visible or self.mode != "cutout":
            return
        radius = max(self.image.size) / 120
        for drawn in self.marks:
            item: QGraphicsItem
            if drawn["kind"] == "box":
                left, top, right, bottom = drawn["box"]
                item = self.scene.addRect(
                    QRectF(left, top, right - left, bottom - top), QPen(_KEEP, radius / 3)
                )
            else:
                colour = _KEEP if drawn["kind"] == "keep" else _EXCLUDE
                item = self.scene.addEllipse(
                    QRectF(drawn["x"] - radius, drawn["y"] - radius, 2 * radius, 2 * radius),
                    QPen(QColor("white"), radius / 4),
                    QBrush(colour),
                )
            item.setZValue(2)
            self._mark_items.append(item)

    # -- preview -------------------------------------------------------------------------

    def preview(self) -> BackgroundTask | None:
        """Compute the mask and result in the background; shown when done."""
        if not self.ready() or (self.task is not None and self.task.running):
            return None
        params = self.params()
        missing = missing_models(params)
        if missing and (self.ask_download is None or not self.ask_download(missing)):
            self.status.setText(tr("The preview needs a model that is not downloaded."))
            return None
        key = self._key()
        image = self.image
        region = self.region() if self.mode == "erase" else None

        def work(control: TaskControl) -> ImageResult:
            if missing:
                download_models(missing, control.download_progress)
            control.progress(tr("computing the preview..."))
            if region is not None:
                from penpath.core.image.inpaint import erase as erase_image

                grow = cast("int | None", params.get("grow"))
                filled = erase_image(image, region, grow=grow, download=False)
                return ImageResult(filled, dict(params), "erase")
            return compute(image, params, download=False)

        task = BackgroundTask(work, "preview", self)
        self.task = task
        task.progressed.connect(self._progress)
        task.finished.connect(lambda done: self._previewed(key, done))
        task.failed.connect(lambda error: self._ended(tr("Preview failed: {error}", error=error)))
        task.cancelled.connect(lambda: self._ended(tr("Preview cancelled.")))
        self.progress.setRange(0, 0)
        self.progress.show()
        self.stop_button.show()
        task.start()
        self._refresh()
        return task

    def _progress(self, text: str, done: int, total: int) -> None:
        self.status.setText(text)
        if total > 0:
            self.progress.setRange(0, 1000)
            self.progress.setValue(int(1000 * done / total))
        else:
            self.progress.setRange(0, 0)

    def _previewed(self, key: str, result: ImageResult) -> None:
        self._preview = (key, result)
        self._ended("")
        if self.view_mode == "original":
            self.set_view("result")

    def _ended(self, message: str) -> None:
        self.progress.hide()
        self.stop_button.hide()
        self._refresh()
        if message:
            self.status.setText(message)

    def _stop(self) -> None:
        if self.task is not None:
            self.task.cancel()

    def _options_changed(self, *_args: object) -> None:
        self._refresh()

    def done(self, result: int) -> None:
        """Close; a running preview is stopped."""
        if self.task is not None and self.task.running:
            self.task.cancel()
        super().done(result)


def _on_checks(image: Image.Image) -> Image.Image:
    """Show transparency as a light checkerboard."""
    if "A" not in image.getbands():
        return image
    tile = 16
    small = Image.new("L", (2, 2), 255)
    small.putpixel((0, 0), 225)
    small.putpixel((1, 1), 225)
    checks = small.resize(
        (image.width // tile + 2, image.height // tile + 2), Image.Resampling.NEAREST
    )
    checks = checks.resize((checks.width * tile, checks.height * tile), Image.Resampling.NEAREST)
    background = checks.crop((0, 0, image.width, image.height)).convert("RGBA")
    background.alpha_composite(image.convert("RGBA"))
    return background


__all__ = ["TOOLS", "MarkView", "MaskEditor", "paint_marks"]
