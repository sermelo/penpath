"""Texts on the canvas that can be dragged, resized and turned (#331).

The overlay draws every text item of the Inspector's Text tab over the
drawing, from the same strokes ``penpath convert`` plots. A drag only changes
the item's settings (``position``, ``size_mm``, ``rotation_deg``), so the
project file and the command line give the same drawing.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from itertools import starmap
from typing import Any

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsScene,
    QGraphicsSceneHoverEvent,
    QGraphicsSceneMouseEvent,
    QStyleOptionGraphicsItem,
    QWidget,
)
from shapely import LineString, MultiLineString

from penpath.core.models import Paper, TextItem
from penpath.core.text import layout_text, text_anchor_mm
from penpath.gui.theme import LIGHT, Palette

Bounds = tuple[float, float, float, float]

HANDLE_PX = 10.0
"""Side of a handle on the screen."""
TURN_PX = 26.0
"""Distance of the turning handle above the text on the screen."""
MIN_SIZE_MM = 1.0
MAX_SIZE_MM = 500.0
SNAP_DEG = 15.0
"""Turning with Shift held stops at multiples of this."""
NUDGE_MM = 1.0
"""An arrow key moves the selected text this far (ten times with Shift)."""


def bounds_of(strokes: Sequence[LineString]) -> Bounds | None:
    """Return the box round strokes in millimetres, ``None`` without strokes."""
    if not strokes:
        return None
    x0, y0, x1, y1 = MultiLineString(list(strokes)).bounds
    return x0, y0, x1, y1


def moved(item: TextItem, paper: Paper, ink: Bounds | None, dx: float, dy: float) -> TextItem:
    """Return the text moved by ``(dx, dy)`` millimetres, now at an explicit position."""
    x, y = text_anchor_mm(item, paper, ink)
    return item.model_copy(update={"position": (round(x + dx, 2), round(y + dy, 2))})


def resized(item: TextItem, factor: float) -> TextItem:
    """Return the text made ``factor`` times larger; its anchor stays where it is."""
    size = min(MAX_SIZE_MM, max(MIN_SIZE_MM, item.size_mm * factor))
    return item.model_copy(update={"size_mm": round(size, 2)})


def turned(item: TextItem, paper: Paper, ink: Bounds | None, degrees: float) -> TextItem:
    """Return the text turned to ``degrees`` (clockwise) about its middle."""
    degrees = round((degrees + 180) % 360 - 180, 1)
    before = bounds_of(layout_text(item, paper, ink))
    new = item.model_copy(update={"rotation_deg": degrees})
    after = bounds_of(layout_text(new, paper, ink))
    if before is None or after is None:
        return new
    dx = (before[0] + before[2] - after[0] - after[2]) / 2
    dy = (before[1] + before[3] - after[1] - after[3]) / 2
    return moved(new, paper, ink, dx, dy)


class TextHandle(QGraphicsItem):
    """One text: its strokes, a box, a resize handle and a turning handle."""

    def __init__(self, overlay: TextOverlay, index: int, item: TextItem) -> None:
        super().__init__()
        self.overlay = overlay
        self.index = index
        self.item = item
        self.strokes: list[LineString] = []
        self.box: Bounds = (0.0, 0.0, 0.0, 0.0)
        self._grab: str | None = None
        self._start = QPointF()
        self._start_item = item
        self.setAcceptHoverEvents(True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsFocusable)
        self.setZValue(10)
        self.set_item(item)

    # -- geometry (in millimetres; the item is scaled to the picture) --------------

    def set_item(self, item: TextItem) -> None:
        """Show changed settings."""
        self.prepareGeometryChange()
        self.item = item
        self.strokes = layout_text(item, self.overlay.paper, self.overlay.ink)
        self.box = bounds_of(self.strokes) or (0.0, 0.0, 0.0, 0.0)
        self.update()

    def _screen_mm(self) -> float:
        """Millimetres of one screen pixel at the current zoom."""
        scene = self.scene()
        views = scene.views() if scene is not None else []
        zoom = float(views[0].transform().m11()) if views else 1.0
        return 1.0 / max(zoom * self.scale(), 1e-6)

    def handles(self) -> dict[str, QPointF]:
        """Return where the handles are: ``size`` and ``turn``."""
        x0, y0, x1, y1 = self.box
        ax, ay = text_anchor_mm(self.item, self.overlay.paper, self.overlay.ink)
        # The corner farthest from the anchor: the anchor stays put while resizing.
        corner = max(
            ((x, y) for y in (y1, y0) for x in (x1, x0)), key=lambda p: math.dist(p, (ax, ay))
        )
        up = TURN_PX * self._screen_mm()
        turn_y = y0 - up if y0 - up > 0 else y1 + up  # below when there is no paper above
        return {"size": QPointF(*corner), "turn": QPointF((x0 + x1) / 2, turn_y)}

    def boundingRect(self) -> QRectF:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Return the box with room for the handles at any sensible zoom."""
        x0, y0, x1, y1 = self.box
        pad = (TURN_PX + HANDLE_PX) * self._screen_mm()
        return QRectF(x0, y0, x1 - x0, y1 - y0).adjusted(-pad, -pad, pad, pad)

    def shape(self) -> QPainterPath:
        """Return the area that takes the mouse: the box and the handles."""
        path = QPainterPath()
        x0, y0, x1, y1 = self.box
        slack = HANDLE_PX / 2 * self._screen_mm()
        path.addRect(QRectF(x0, y0, x1 - x0, y1 - y0).adjusted(-slack, -slack, slack, slack))
        for point in self.handles().values():
            path.addRect(self._square(point))
        path.setFillRule(Qt.FillRule.WindingFill)
        return path

    def _square(self, point: QPointF) -> QRectF:
        side = HANDLE_PX * self._screen_mm()
        return QRectF(point.x() - side / 2, point.y() - side / 2, side, side)

    def part_at(self, point: QPointF) -> str | None:
        """Return what is at a point: ``size``, ``turn``, ``move`` or nothing."""
        for name, handle in self.handles().items():
            if self._square(handle).contains(point):
                return name
        return "move" if self.shape().contains(point) else None

    # -- painting ------------------------------------------------------------------

    def paint(
        self,
        painter: QPainter,
        _option: QStyleOptionGraphicsItem,
        _widget: QWidget | None = None,
    ) -> None:
        """Draw the text's strokes, its box and its handles in the theme's colour."""
        colour = QColor(self.overlay.palette.primary)
        x0, y0, x1, y1 = self.box
        # A light backing, so the text can be read over dense hatching.
        painter.fillRect(QRectF(x0, y0, x1 - x0, y1 - y0), QColor(255, 255, 255, 190))
        pen = QPen(colour, 2)
        pen.setCosmetic(True)
        painter.setPen(pen)
        path = QPainterPath()
        for stroke in self.strokes:
            points = list(starmap(QPointF, stroke.coords))
            path.moveTo(points[0])
            for point in points[1:]:
                path.lineTo(point)
        painter.drawPath(path)
        pen.setStyle(Qt.PenStyle.DashLine)
        pen.setWidth(1)
        painter.setPen(pen)
        painter.drawRect(QRectF(x0, y0, x1 - x0, y1 - y0))
        handles = self.handles()
        turn = handles["turn"]
        painter.drawLine(turn, QPointF(turn.x(), y0 if turn.y() < y0 else y1))
        pen.setStyle(Qt.PenStyle.SolidLine)
        painter.setPen(pen)
        painter.setBrush(colour if self.hasFocus() else QColor("white"))
        painter.drawRect(self._square(handles["size"]))
        painter.drawEllipse(self._square(turn))

    # -- mouse and keys ------------------------------------------------------------

    def drag(self, part: str, start: QPointF, now: QPointF, *, snap: bool = False) -> None:
        """Show the text as a drag of ``part`` from ``start`` to ``now`` leaves it."""
        paper, ink, item = self.overlay.paper, self.overlay.ink, self._start_item
        if part == "move":
            self.set_item(moved(item, paper, ink, now.x() - start.x(), now.y() - start.y()))
        elif part == "size":
            anchor = text_anchor_mm(item, paper, ink)
            before = math.dist((start.x(), start.y()), anchor)
            if before > 0:
                self.set_item(resized(item, math.dist((now.x(), now.y()), anchor) / before))
        else:
            x0, y0, x1, y1 = bounds_of(layout_text(item, paper, ink)) or self.box
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            first = math.atan2(start.y() - cy, start.x() - cx)
            last = math.atan2(now.y() - cy, now.x() - cx)
            degrees = item.rotation_deg + math.degrees(last - first)
            if snap:
                degrees = round(degrees / SNAP_DEG) * SNAP_DEG
            self.set_item(turned(item, paper, ink, degrees))

    def hoverMoveEvent(self, event: QGraphicsSceneHoverEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Show what a press would do."""
        shapes = {
            "size": Qt.CursorShape.SizeFDiagCursor,
            "turn": Qt.CursorShape.CrossCursor,
            "move": Qt.CursorShape.SizeAllCursor,
        }
        self.setCursor(shapes.get(self.part_at(event.pos()) or "", Qt.CursorShape.ArrowCursor))

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Select the text and start a drag."""
        self._grab = self.part_at(event.pos())
        if self._grab is None or event.button() != Qt.MouseButton.LeftButton:
            self._grab = None
            event.ignore()
            return
        self.setFocus()
        self._start = event.pos()
        self._start_item = self.item

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Drag."""
        if self._grab is not None:
            snap = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self.drag(self._grab, self._start, event.pos(), snap=snap)

    def mouseReleaseEvent(self, _event: QGraphicsSceneMouseEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Keep the result of the drag."""
        if self._grab is not None:
            self._grab = None
            self.overlay.commit(self, self._start_item)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Move the selected text with the arrow keys."""
        steps = {
            Qt.Key.Key_Left: (-1, 0),
            Qt.Key.Key_Right: (1, 0),
            Qt.Key.Key_Up: (0, -1),
            Qt.Key.Key_Down: (0, 1),
        }
        step = steps.get(Qt.Key(event.key()))
        if step is None:
            event.ignore()
            return
        far = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
        before = self.item
        dx, dy = (NUDGE_MM * far * s for s in step)
        self.set_item(moved(before, self.overlay.paper, self.overlay.ink, dx, dy))
        self.overlay.commit(self, before)

    @property
    def dragging(self) -> bool:
        """Whether the mouse holds this text."""
        return self._grab is not None


class TextOverlay(QObject):
    """The texts shown over the drawing on a canvas.

    Signals
    -------
    edited(int, object)
        A drag or key changed a text: its index and the changed settings.
    """

    edited = Signal(int, object)

    def __init__(self, scene: QGraphicsScene, palette: Palette = LIGHT) -> None:
        super().__init__(scene)
        self._scene = scene
        self.palette = palette
        self.paper = Paper(name="none", width_mm=210, height_mm=297)
        self.ink: Bounds | None = None
        self.handles: list[TextHandle] = []

    @property
    def dragging(self) -> bool:
        """Whether a text is being dragged (it must not be replaced then)."""
        return any(handle.dragging for handle in self.handles)

    def set_palette(self, palette: Palette) -> None:
        """Use a theme's colour."""
        self.palette = palette
        for handle in self.handles:
            handle.update()

    def show_texts(
        self,
        items: Sequence[Mapping[str, Any]],
        paper: Paper,
        ink: Bounds | None,
        px_per_mm: float,
    ) -> None:
        """Show these text items on the page (none: hide the overlay).

        Parameters
        ----------
        items : Sequence[Mapping[str, Any]]
            Valid text item settings, as in the project.
        paper : Paper
            The page the drawing is on.
        ink : tuple[float, float, float, float] | None
            The drawing's ink box, for texts placed relative to the drawing.
        px_per_mm : float
            The scale of the picture on the canvas.
        """
        if self.dragging:
            return
        self.paper, self.ink = paper, ink
        texts = [TextItem.model_validate(item) for item in items]
        while len(self.handles) > len(texts):
            self._scene.removeItem(self.handles.pop())
        for index, text in enumerate(texts):
            if index < len(self.handles):
                self.handles[index].set_item(text)
            else:
                handle = TextHandle(self, index, text)
                self._scene.addItem(handle)
                self.handles.append(handle)
            self.handles[index].setScale(px_per_mm)

    def commit(self, handle: TextHandle, before: TextItem) -> None:
        """Report what a drag changed."""
        old, new = before.model_dump(mode="json"), handle.item.model_dump(mode="json")
        changed = {key: value for key, value in new.items() if value != old[key]}
        if changed:
            self.edited.emit(handle.index, changed)


__all__ = ["TextHandle", "TextOverlay", "bounds_of", "moved", "resized", "turned"]
