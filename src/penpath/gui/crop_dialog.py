"""Crop and rotate a picture by dragging (#350): the GUI side of ``crop_rotate`` (#337).

The picture is shown rotated by the chosen angle (90° turns, or any angle in
the field); a crop frame with eight handles is dragged over it, or typed in
the number fields, optionally held to an aspect ratio. Coordinates are pixels
of the rotated full-size picture, as :func:`penpath.core.session.image_steps.crop_rotate`
takes them; the screen shows a smaller copy.
"""

from __future__ import annotations

from typing import ClassVar

from PIL import Image
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGraphicsObject,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsSceneHoverEvent,
    QGraphicsSceneMouseEvent,
    QGraphicsView,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStyleOptionGraphicsItem,
    QVBoxLayout,
    QWidget,
)

from penpath.core.session.image_steps import rotated
from penpath.gui.canvas import pil_to_qimage
from penpath.gui.language import mark, say, tr

PREVIEW_LONG_SIDE = 1200
"""Longest side of the on-screen copy of the picture."""

MIN_SIZE = 8
"""Smallest crop, in pixels."""

ASPECTS: dict[str, float | None] = {
    mark("Free"): None,
    mark("Original"): 0.0,  # filled in from the picture
    "1:1": 1.0,
    "4:3": 4 / 3,
    "3:4": 3 / 4,
    "3:2": 3 / 2,
    "2:3": 2 / 3,
    "16:9": 16 / 9,
    mark("A paper, landscape"): 2**0.5,
    mark("A paper, portrait"): 2**-0.5,
}
"""Aspect ratios (width / height) the frame can be held to."""

SIDES = {
    "left": mark("Left"),
    "top": mark("Top"),
    "width": mark("Width"),
    "height": mark("Height"),
}
"""The crop's fields."""

_HANDLE = 10.0  # handle size on screen, in view pixels


def rotated_size(size: tuple[int, int], angle: float) -> tuple[int, int]:
    """Size of a picture of ``size`` after :func:`~penpath.core.session.image_steps.rotated`."""
    return rotated(Image.new("1", size), angle).size


class CropFrame(QGraphicsObject):
    """A crop rectangle with eight handles, dimming what is cut away.

    ``rect`` is in scene coordinates (full-size rotated pixels); ``bounds`` the
    picture. ``aspect`` (width / height) holds the shape while dragging.
    """

    changed = Signal()

    _CURSORS: ClassVar[dict[str, Qt.CursorShape]] = {
        "move": Qt.CursorShape.SizeAllCursor,
        "l": Qt.CursorShape.SizeHorCursor,
        "r": Qt.CursorShape.SizeHorCursor,
        "t": Qt.CursorShape.SizeVerCursor,
        "b": Qt.CursorShape.SizeVerCursor,
        "tl": Qt.CursorShape.SizeFDiagCursor,
        "br": Qt.CursorShape.SizeFDiagCursor,
        "tr": Qt.CursorShape.SizeBDiagCursor,
        "bl": Qt.CursorShape.SizeBDiagCursor,
    }

    def __init__(self, bounds: QRectF) -> None:
        super().__init__()
        self.bounds = QRectF(bounds)
        self.rect = QRectF(bounds)
        self.aspect: float | None = None
        self._grab: str | None = None
        self._start = QPointF()
        self._start_rect = QRectF()
        self.setAcceptHoverEvents(True)
        self.setZValue(1)

    # -- geometry ----------------------------------------------------------------

    def boundingRect(self) -> QRectF:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Everything drawn: the dimmed picture and the handles round the frame."""
        pad = self._handle_size()
        return self.bounds.united(self.rect).adjusted(-pad, -pad, pad, pad)

    def set_rect(self, rect: QRectF) -> None:
        """Move the frame (clamped to the picture, at least :data:`MIN_SIZE`)."""
        self.prepareGeometryChange()
        self.rect = self._clamped(rect.normalized())
        self.update()
        self.changed.emit()

    def set_bounds(self, bounds: QRectF) -> None:
        """Take a new picture size (after a rotation); the frame covers the whole picture."""
        self.prepareGeometryChange()
        self.bounds = QRectF(bounds)
        self.rect = QRectF(bounds)
        if self.aspect:
            self.rect = self._fit_aspect(self.rect, "tl")
        self.update()
        self.changed.emit()

    def set_aspect(self, aspect: float | None) -> None:
        """Hold the frame to ``aspect`` (width / height): the largest such frame, centred."""
        self.aspect = aspect
        if aspect:
            centre = self.rect.center()
            width = min(self.bounds.width(), self.bounds.height() * aspect)
            height = width / aspect
            rect = QRectF(0, 0, width, height)
            rect.moveCenter(centre)
            self.set_rect(_shift_inside(rect, self.bounds))

    def _handle_size(self) -> float:
        scale = self.scene().views()[0].transform().m11() if self.scene() else 1.0
        return _HANDLE / max(scale, 1e-6)

    def _handles(self) -> dict[str, QRectF]:
        r = self.rect
        size = self._handle_size()
        points = {
            "tl": r.topLeft(),
            "t": QPointF(r.center().x(), r.top()),
            "tr": r.topRight(),
            "r": QPointF(r.right(), r.center().y()),
            "br": r.bottomRight(),
            "b": QPointF(r.center().x(), r.bottom()),
            "bl": r.bottomLeft(),
            "l": QPointF(r.left(), r.center().y()),
        }
        return {
            name: QRectF(p.x() - size / 2, p.y() - size / 2, size, size)
            for name, p in points.items()
        }

    def part_at(self, pos: QPointF) -> str | None:
        """Which handle (``tl``, ``t``, ... ) or ``move`` is at a scene point."""
        for name, handle in self._handles().items():
            if handle.adjusted(-2, -2, 2, 2).contains(pos):
                return name
        return "move" if self.rect.contains(pos) else None

    def _clamped(self, rect: QRectF) -> QRectF:
        rect = rect.intersected(self.bounds)
        if rect.width() < MIN_SIZE:
            rect.setWidth(MIN_SIZE)
        if rect.height() < MIN_SIZE:
            rect.setHeight(MIN_SIZE)
        return _shift_inside(rect, self.bounds)

    def _fit_aspect(self, rect: QRectF, part: str) -> QRectF:
        """Hold ``rect`` to the aspect, keeping the side or corner opposite ``part`` in place."""
        aspect = self.aspect
        if not aspect:
            return rect
        if part in ("l", "r"):
            height = rect.width() / aspect
            out = QRectF(rect.left(), rect.center().y() - height / 2, rect.width(), height)
        elif part in ("t", "b"):
            width = rect.height() * aspect
            out = QRectF(rect.center().x() - width / 2, rect.top(), width, rect.height())
        else:
            width = max(rect.width(), rect.height() * aspect)
            height = width / aspect
            out = QRectF(rect.left(), rect.top(), width, height)
            if "l" in part:
                out.moveRight(rect.right())
            if "t" in part:
                out.moveBottom(rect.bottom())
        # Too big for the picture: shrink about the same anchor.
        scale = min(1.0, self.bounds.width() / out.width(), self.bounds.height() / out.height())
        if scale < 1.0:
            centre = out.center()
            out.setSize(out.size() * scale)
            out.moveCenter(centre)
        return _shift_inside(out, self.bounds)

    # -- drawing -----------------------------------------------------------------

    def paint(
        self, painter: QPainter, _option: QStyleOptionGraphicsItem, _widget: QWidget | None = None
    ) -> None:
        """Dim the picture outside the frame; draw the frame, thirds and handles."""
        outside = QPainterPath()
        outside.addRect(self.bounds)
        inside = QPainterPath()
        inside.addRect(self.rect)
        painter.fillPath(outside.subtracted(inside), QColor(0, 0, 0, 120))
        pen = QPen(QColor("white"), 0)
        painter.setPen(pen)
        painter.drawRect(self.rect)
        pen.setStyle(Qt.PenStyle.DotLine)
        painter.setPen(pen)
        for k in (1, 2):
            x = self.rect.left() + self.rect.width() * k / 3
            y = self.rect.top() + self.rect.height() * k / 3
            painter.drawLine(QPointF(x, self.rect.top()), QPointF(x, self.rect.bottom()))
            painter.drawLine(QPointF(self.rect.left(), y), QPointF(self.rect.right(), y))
        painter.setPen(QPen(QColor("black"), 0))
        painter.setBrush(QBrush(QColor("white")))
        for handle in self._handles().values():
            painter.drawRect(handle)

    # -- dragging ----------------------------------------------------------------

    def drag(self, part: str, start: QPointF, now: QPointF, start_rect: QRectF) -> None:
        """Move or resize the frame as a drag of ``part`` from ``start`` to ``now`` would."""
        dx, dy = now.x() - start.x(), now.y() - start.y()
        rect = QRectF(start_rect)
        if part == "move":
            rect.translate(dx, dy)
            self.set_rect(_shift_inside(rect, self.bounds))
            return
        if "l" in part:
            rect.setLeft(min(rect.left() + dx, rect.right() - MIN_SIZE))
        if "r" in part:
            rect.setRight(max(rect.right() + dx, rect.left() + MIN_SIZE))
        if "t" in part:
            rect.setTop(min(rect.top() + dy, rect.bottom() - MIN_SIZE))
        if "b" in part:
            rect.setBottom(max(rect.bottom() + dy, rect.top() + MIN_SIZE))
        rect = rect.intersected(self.bounds)
        self.set_rect(self._fit_aspect(rect, part))

    def hoverMoveEvent(self, event: QGraphicsSceneHoverEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Show a resize or move cursor over the handles and the frame."""
        part = self.part_at(event.pos())
        self.setCursor(self._CURSORS.get(part or "", Qt.CursorShape.ArrowCursor))

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Start dragging a handle or the frame."""
        self._grab = self.part_at(event.pos())
        self._start = event.pos()
        self._start_rect = QRectF(self.rect)
        if self._grab is None:
            event.ignore()

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Drag."""
        if self._grab is not None:
            self.drag(self._grab, self._start, event.pos(), self._start_rect)

    def mouseReleaseEvent(self, _event: QGraphicsSceneMouseEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Stop dragging."""
        self._grab = None


def _shift_inside(rect: QRectF, bounds: QRectF) -> QRectF:
    """Move ``rect`` (no bigger than ``bounds``) so it lies inside ``bounds``."""
    out = QRectF(rect)
    if out.width() > bounds.width():
        out.setWidth(bounds.width())
    if out.height() > bounds.height():
        out.setHeight(bounds.height())
    if out.left() < bounds.left():
        out.moveLeft(bounds.left())
    if out.top() < bounds.top():
        out.moveTop(bounds.top())
    if out.right() > bounds.right():
        out.moveRight(bounds.right())
    if out.bottom() > bounds.bottom():
        out.moveBottom(bounds.bottom())
    return out


class _View(QGraphicsView):
    """The picture, fitted to the window; the wheel zooms."""

    def __init__(self, scene: QGraphicsScene) -> None:
        super().__init__(scene)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setMinimumSize(480, 360)

    def fit(self) -> None:
        """Show the whole picture."""
        rect = self.scene().itemsBoundingRect()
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


class CropDialog(QDialog):
    """Rotate and crop the active step's picture; :meth:`params` is the step to apply.

    Parameters
    ----------
    image : PIL.Image.Image
        The full-size picture (as :func:`~penpath.core.session.image_steps.current_image`).
    """

    def __init__(self, image: Image.Image, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Crop / rotate"))
        self.full_size = image.size
        shrink = min(1.0, PREVIEW_LONG_SIDE / max(image.size))
        self.small = image.resize(
            (max(1, round(image.width * shrink)), max(1, round(image.height * shrink)))
        )
        self.angle = 0.0
        self.scene = QGraphicsScene(self)
        self.picture = QGraphicsPixmapItem()
        self.picture.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.scene.addItem(self.picture)
        self.frame = CropFrame(QRectF(0, 0, *image.size))
        self.scene.addItem(self.frame)
        self.view = _View(self.scene)

        self.angle_box = QDoubleSpinBox()
        self.angle_box.setRange(-180.0, 180.0)
        self.angle_box.setSingleStep(0.5)
        self.angle_box.setDecimals(1)
        self.angle_box.setSuffix(" °")
        self.angle_box.setToolTip(
            tr("Counter-clockwise; any angle grows the canvas with white corners")
        )
        self.left_button = QPushButton("⟲ 90°")
        self.left_button.setToolTip(tr("Turn left (counter-clockwise)"))
        self.right_button = QPushButton("⟳ 90°")
        self.right_button.setToolTip(tr("Turn right (clockwise)"))
        self.aspect_box = QComboBox()
        for name in ASPECTS:
            self.aspect_box.addItem(say(name), name)
        self.fields = {name: QSpinBox() for name in SIDES}
        self.reset_button = QPushButton(tr("Reset"))

        tools = QFormLayout()
        turn = QHBoxLayout()
        turn.addWidget(self.left_button)
        turn.addWidget(self.right_button)
        tools.addRow(tr("Rotate"), self.angle_box)
        tools.addRow("", turn)
        tools.addRow(tr("Aspect"), self.aspect_box)
        for name, box in self.fields.items():
            box.setSuffix(" px")
            tools.addRow(say(SIDES[name]), box)
        tools.addRow("", self.reset_button)
        side = QWidget()
        side.setLayout(tools)
        side.setMinimumWidth(240)  # wider when a language's texts need it
        side.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        body = QHBoxLayout()
        body.addWidget(self.view, 1)
        body.addWidget(side)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel
        )
        self.apply_button = self.buttons.button(QDialogButtonBox.StandardButton.Apply)
        self.apply_button.clicked.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(body, 1)
        layout.addWidget(self.buttons)

        self._syncing = False
        self.angle_box.valueChanged.connect(self.set_angle)
        self.left_button.clicked.connect(lambda: self.turn(90))
        self.right_button.clicked.connect(lambda: self.turn(-90))
        self.aspect_box.currentTextChanged.connect(self.set_aspect)
        self.frame.changed.connect(self._frame_changed)
        for box in self.fields.values():
            box.valueChanged.connect(self._fields_changed)
        self.reset_button.clicked.connect(self.reset)
        self.resize(1000, 700)
        self._show_picture()

    # -- what the dialog makes --------------------------------------------------------

    @property
    def picture_size(self) -> tuple[int, int]:
        """The rotated full-size picture's size."""
        return rotated_size(self.full_size, self.angle)

    def box(self) -> tuple[int, int, int, int] | None:
        """Return the crop in rotated full-size pixels; ``None`` for the whole picture."""
        r = self.frame.rect
        box = (round(r.left()), round(r.top()), round(r.right()), round(r.bottom()))
        width, height = self.picture_size
        box = (max(0, box[0]), max(0, box[1]), min(width, box[2]), min(height, box[3]))
        return None if box == (0, 0, width, height) else box

    def params(self) -> dict[str, object] | None:
        """Return the ``crop_rotate`` step's parameters; ``None`` when nothing changes."""
        box = self.box()
        if not self.angle and box is None:
            return None
        params: dict[str, object] = {"step": "crop_rotate", "rotate": self.angle}
        if box is not None:
            params["box"] = list(box)
        return params

    # -- changing it ------------------------------------------------------------------

    def set_angle(self, angle: float) -> None:
        """Rotate the picture (counter-clockwise degrees); the frame resets to the whole picture."""
        angle = ((angle + 180.0) % 360.0) - 180.0 if abs(angle) > 180 else angle
        if angle == self.angle:
            return
        self.angle = angle
        if self.angle_box.value() != angle:
            self.angle_box.blockSignals(True)
            self.angle_box.setValue(angle)
            self.angle_box.blockSignals(False)
        self._show_picture()

    def turn(self, degrees: int) -> None:
        """Turn by a multiple of 90° (positive: counter-clockwise)."""
        angle = self.angle + degrees
        if angle > 180:
            angle -= 360
        if angle <= -180:
            angle += 360
        self.set_angle(angle)

    def set_aspect(self, name: str) -> None:
        """Hold the frame to a named aspect ratio (see :data:`ASPECTS`)."""
        aspect = ASPECTS.get(name)
        if name == "Original":
            width, height = self.picture_size
            aspect = width / height
        self.frame.set_aspect(aspect)

    def set_box(self, left: int, top: int, right: int, bottom: int) -> None:
        """Set the crop in rotated full-size pixels (clamped to the picture)."""
        self.frame.set_rect(QRectF(left, top, right - left, bottom - top))

    def reset(self) -> None:
        """No rotation, no crop, free aspect."""
        self.aspect_box.setCurrentText(tr("Free"))
        self.set_angle(0.0)
        self.frame.set_rect(QRectF(0, 0, *self.picture_size))

    def _show_picture(self) -> None:
        width, height = self.picture_size
        small = rotated(self.small, self.angle)
        self.picture.setPixmap(QPixmap.fromImage(pil_to_qimage(small)))
        self.picture.setScale(width / small.width)
        self.scene.setSceneRect(QRectF(0, 0, width, height))
        for name, box in self.fields.items():
            box.blockSignals(True)
            box.setRange(0 if name in ("left", "top") else MIN_SIZE, max(width, height))
            box.blockSignals(False)
        self.frame.set_bounds(QRectF(0, 0, width, height))
        self.view.fit()

    def _frame_changed(self) -> None:
        if self._syncing:
            return
        self._syncing = True
        r = self.frame.rect
        values = {
            "left": round(r.left()),
            "top": round(r.top()),
            "width": round(r.width()),
            "height": round(r.height()),
        }
        for name, value in values.items():
            self.fields[name].setValue(value)
        self._syncing = False
        self.apply_button.setEnabled(self.params() is not None)

    def _fields_changed(self) -> None:
        if self._syncing:
            return
        self._syncing = True
        f = {name: box.value() for name, box in self.fields.items()}
        self.set_box(f["left"], f["top"], f["left"] + f["width"], f["top"] + f["height"])
        self._syncing = False
        self._frame_changed()


__all__ = ["ASPECTS", "CropDialog", "CropFrame", "rotated_size"]
