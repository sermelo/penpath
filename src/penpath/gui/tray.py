"""Options tray: pinned steps and open variant groups as thumbnails, at the bottom (#348).

One tile per step: its drawing's preview (or the photo until it is drawn),
label and status. Groups that are not resolved come first, one section per
group in the order they were made, then the pinned steps outside them.
Clicking a tile shows that step; right-click opens the window's step menu.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QPixmap
from PySide6.QtWidgets import QLabel, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from penpath.core.session import Node, Session
from penpath.gui.history import PIN_MARK, Thumbnails, status_text
from penpath.gui.language import mark, say, tr
from penpath.gui.theme import LIGHT, SPACING_SM, Palette

TILE_PX = 120
"""Size of a tile's picture."""
EMPTY_TEXT = mark("Pin steps or try variations to see them here.")
NODE_ROLE = Qt.ItemDataRole.UserRole


def tray_nodes(session: Session) -> list[tuple[str, list[Node]]]:
    """Return the tray's sections: ``(title, nodes)`` per open group, then pinned steps.

    A pinned step in an open group shows in its group only.
    """
    sections: list[tuple[str, list[Node]]] = []
    shown: set[str] = set()
    for group in session.groups:
        if group.resolved:
            continue
        members = [node for node in session if node.group == group.id]
        if members:
            sections.append((group.name or group.id, members))
            shown.update(node.id for node in members)
    pinned = [node for node in session if node.pinned and node.id not in shown]
    if pinned:
        sections.append((tr("Pinned"), pinned))
    return sections


class OptionsTray(QWidget):
    """Thumbnails of pinned steps and open variant groups.

    Signals
    -------
    nodeClicked(str)
        A tile was clicked.
    contextRequested(str, QPoint)
        Right-click on a tile (global position).
    """

    nodeClicked = Signal(str)  # ruff: ignore[mixed-case-variable-in-class-scope] (Qt signal)
    contextRequested = Signal(str, QPoint)  # ruff: ignore[mixed-case-variable-in-class-scope]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.empty = QLabel(say(EMPTY_TEXT))
        self.empty.setProperty("class", "placeholder")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.tiles = QListWidget()
        self.tiles.setViewMode(QListWidget.ViewMode.IconMode)
        self.tiles.setFlow(QListWidget.Flow.LeftToRight)
        self.tiles.setWrapping(False)
        self.tiles.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.tiles.setMovement(QListWidget.Movement.Static)
        self.tiles.setIconSize(QSize(TILE_PX, TILE_PX))
        self.tiles.setSpacing(SPACING_SM)
        self.tiles.setWordWrap(True)
        self.tiles.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tiles.customContextMenuRequested.connect(self._context)
        self.tiles.itemClicked.connect(self._clicked)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING_SM, 0, SPACING_SM, SPACING_SM)
        layout.addWidget(self.empty)
        layout.addWidget(self.tiles)
        self.session: Session | None = None
        self.preview_of: Callable[[Node], Path | None] = lambda _node: None
        """Where a node's drawing preview is, if computed (set by the window)."""
        self.palette_: Palette = LIGHT
        self._thumbs = Thumbnails()
        self._items: dict[str, QListWidgetItem] = {}
        self._progress: dict[str, str] = {}
        self.refresh()

    def set_session(self, session: Session | None) -> None:
        """Show another session's options."""
        self.session = session
        self._progress.clear()
        self.refresh()

    def set_palette(self, palette: Palette) -> None:
        """Recolour the status text."""
        self.palette_ = palette
        self.refresh()

    def refresh(self) -> None:
        """Rebuild the tiles from the session."""
        self.tiles.clear()
        self._items.clear()
        sections = tray_nodes(self.session) if self.session is not None else []
        for title, nodes in sections:
            header = QListWidgetItem(title)
            header.setFlags(Qt.ItemFlag.NoItemFlags)
            header.setToolTip(title)
            header.setSizeHint(QSize(TILE_PX // 2, TILE_PX + 40))
            header.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tiles.addItem(header)
            for node in nodes:
                item = QListWidgetItem()
                item.setData(NODE_ROLE, node.id)
                item.setSizeHint(QSize(TILE_PX + 16, TILE_PX + 40))
                self.tiles.addItem(item)
                self._items[node.id] = item
                self.update_node(node.id)
        self.empty.setVisible(not sections)
        self.tiles.setVisible(bool(sections))

    def tile(self, node_id: str) -> QListWidgetItem | None:
        """Return a step's tile, if it is in the tray."""
        return self._items.get(node_id)

    def node_ids(self) -> list[str]:
        """Return the steps in the tray, in order."""
        return list(self._items)

    def set_progress(self, node_id: str, stage: str | None) -> None:
        """Show (or clear) the running stage of a step's job."""
        if stage is None:
            self._progress.pop(node_id, None)
        else:
            self._progress[node_id] = stage
        self.update_node(node_id)

    def update_node(self, node_id: str) -> None:
        """Redraw one tile: picture, label, status."""
        item = self._items.get(node_id)
        if item is None or self.session is None:
            return
        try:
            node = self.session.node(node_id)
        except ValueError:
            return
        label = (PIN_MARK if node.pinned else "") + (node.label or node.id)
        status = status_text(node, self._progress.get(node_id))
        item.setText(f"{label}\n{status}" if status != "ready" else label)
        item.setToolTip(f"{node.label or node.id}: {status}")
        colour = self.palette_.status_colour(node.status)
        item.setForeground(QBrush(QColor(colour)) if colour else QBrush())
        picture = self.preview_of(node)
        if picture is None and node.project is not None:
            picture = node.project.image.path
        thumb = self._thumbs.get(picture) if picture is not None else None
        item.setIcon(QIcon(QPixmap(str(thumb))) if thumb is not None else QIcon())
        if self.session.active_id == node_id:
            self.tiles.setCurrentItem(item)

    def _clicked(self, item: QListWidgetItem) -> None:
        node_id = item.data(NODE_ROLE)
        if node_id:
            self.nodeClicked.emit(str(node_id))

    def _context(self, pos: QPoint) -> None:
        item = self.tiles.itemAt(pos)
        node_id = item.data(NODE_ROLE) if item is not None else None
        if node_id:
            self.contextRequested.emit(str(node_id), self.tiles.viewport().mapToGlobal(pos))


__all__ = ["EMPTY_TEXT", "OptionsTray", "tray_nodes"]
