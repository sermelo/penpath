"""The History dock: the session tree with status, breadcrumb, thumbnails and diffs."""

from __future__ import annotations

import hashlib
import html
import tempfile
from collections.abc import Callable
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QHeaderView,
    QLabel,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from penpath.core.image.load import ImageLoadError, load_image
from penpath.core.session import Node, Session
from penpath.gui.language import mark, say, tr
from penpath.gui.theme import LIGHT, SPACING_SM, SPACING_XS, Palette

NODE_ROLE = Qt.ItemDataRole.UserRole
PIN_MARK = "\u2605 "
"""Shown before a pinned node's label (a star)."""

THUMBNAIL_PX = 160


_DIFF_LINES = 12


def status_text(node: Node, progress: str | None = None) -> str:
    """Return the Status column text: the status, with the running stage if known."""
    if node.status == "running" and progress:
        return tr("running: {progress}", progress=progress)
    return status_word(node.status)


STATUS_TEXT: dict[str, str] = {
    "new": mark("new"),
    "queued": mark("queued"),
    "running": mark("running"),
    "ready": mark("ready"),
    "failed": mark("failed"),
    "cancelled": mark("cancelled"),
    "stale": mark("stale"),
    "invalid": mark("invalid"),
}
KIND_TEXT: dict[str, str] = {
    "image": mark("image"),
    "draw": mark("draw"),
    "finish": mark("finish"),
}


def status_word(status: str) -> str:
    """Return a status in the app's language."""
    return say(STATUS_TEXT.get(status, status))


def kind_word(kind: str) -> str:
    """Return a kind of step in the app's language."""
    return say(KIND_TEXT.get(kind, kind))


def diff_lines(session: Session, node_id: str) -> list[str]:
    """Return what a node's step changed, ``key: before -> after``, at most 12 lines."""
    changes = session.diff(node_id)
    lines = [f"{c.key}: {c.before!r} -> {c.after!r}" for c in changes[:_DIFF_LINES]]
    if len(changes) > _DIFF_LINES:
        lines.append(tr("... and {count} more", count=len(changes) - _DIFF_LINES))
    return lines


class Thumbnails:
    """Small PNG copies of pictures, made once per file in a temporary folder."""

    def __init__(self) -> None:
        self._folder = tempfile.TemporaryDirectory(
            prefix="penpath-thumbs-", ignore_cleanup_errors=True
        )
        self._made: dict[tuple[str, int], Path | None] = {}

    def get(self, path: Path) -> Path | None:
        """Return a thumbnail of ``path``; ``None`` if it cannot be read."""
        try:
            stamp = path.stat().st_mtime_ns
        except OSError:
            return None
        key = (str(path), stamp)
        if key not in self._made:
            name = hashlib.sha256(f"{key}".encode()).hexdigest()[:16] + ".png"
            target = Path(self._folder.name) / name
            try:
                image = load_image(path)
                image.thumbnail((THUMBNAIL_PX, THUMBNAIL_PX), Image.Resampling.LANCZOS)
                image.save(target)
                self._made[key] = target
            except (ImageLoadError, OSError, ValueError):
                self._made[key] = None
        return self._made[key]


class HistoryPanel(QWidget):
    """Breadcrumb of the active path above the session tree.

    Signals
    -------
    nodeClicked(str)
        A node was selected in the tree or a breadcrumb link was clicked.
    contextRequested(str, QPoint)
        Right-click on a node (global position).
    """

    nodeClicked = Signal(str)  # ruff: ignore[mixed-case-variable-in-class-scope] (Qt signal)
    contextRequested = Signal(str, QPoint)  # ruff: ignore[mixed-case-variable-in-class-scope]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.breadcrumb = QLabel()
        self.breadcrumb.setWordWrap(True)
        self.breadcrumb.setTextFormat(Qt.TextFormat.RichText)
        self.breadcrumb.linkActivated.connect(self.nodeClicked)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([tr("Step"), tr("Status")])
        self.tree.setIndentation(SPACING_SM * 2)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context)
        self.tree.itemSelectionChanged.connect(self._selected)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING_SM, 0, SPACING_SM, SPACING_SM)
        layout.setSpacing(SPACING_XS)
        layout.addWidget(self.breadcrumb)
        layout.addWidget(self.tree)
        self.session: Session | None = None
        self.preview_of: Callable[[Node], Path | None] = lambda _node: None
        """Where a node's drawing preview is, if computed (set by the window)."""
        self._items: dict[str, QTreeWidgetItem] = {}
        self._progress: dict[str, str] = {}
        self._thumbs = Thumbnails()
        self.palette_: Palette = LIGHT
        """Colours of the status text and group tints (from the theme)."""

    # -- filling -------------------------------------------------------------------

    def set_session(self, session: Session | None) -> None:
        """Show a session's tree (or nothing)."""
        self.session = session
        self._progress.clear()
        self.refresh()

    def set_palette(self, palette: Palette) -> None:
        """Repaint statuses, group tints and breadcrumb links in a theme's colours."""
        self.palette_ = palette
        self.refresh()

    def refresh(self) -> None:
        """Rebuild the tree from the session; the active node is selected."""
        self.tree.blockSignals(True)
        try:
            self.tree.clear()
            self._items = {}
            if self.session is not None:
                for node in self.session:
                    item = QTreeWidgetItem(["", ""])
                    item.setData(0, NODE_ROLE, node.id)
                    parent = self._items.get(node.parent) if node.parent else None
                    if parent is None:
                        self.tree.addTopLevelItem(item)
                    else:
                        parent.addChild(item)
                    self._items[node.id] = item
                    self.update_node(node.id)
                self.tree.expandAll()
                self.tree.setCurrentItem(self._items[self.session.active_id])
        finally:
            self.tree.blockSignals(False)
        self._update_breadcrumb()

    def select_active(self) -> None:
        """Select the session's active node without emitting ``nodeClicked``."""
        if self.session is None or self.session.active_id not in self._items:
            return
        self.tree.blockSignals(True)
        self.tree.setCurrentItem(self._items[self.session.active_id])
        self.tree.blockSignals(False)
        self._update_breadcrumb()

    def item(self, node_id: str) -> QTreeWidgetItem | None:
        """Return a node's tree item."""
        return self._items.get(node_id)

    def set_progress(self, node_id: str, stage: str | None) -> None:
        """Show the stage a running node is in (``None`` clears it)."""
        if stage is None:
            self._progress.pop(node_id, None)
        else:
            self._progress[node_id] = stage
        self.update_node(node_id)

    def update_node(self, node_id: str) -> None:
        """Redraw one node's label, status, colours and tooltip."""
        item = self._items.get(node_id)
        if item is None or self.session is None:
            return
        try:
            node = self.session.node(node_id)
        except ValueError:
            return
        label = node.label or node.id
        item.setText(0, (PIN_MARK if node.pinned else "") + label)
        item.setText(1, status_text(node, self._progress.get(node_id)))
        colour = self.palette_.status_colour(node.status)
        item.setForeground(1, QBrush(QColor(colour)) if colour else QBrush())
        background = QBrush()
        if node.group is not None:
            groups = [g.id for g in self.session.groups]
            index = groups.index(node.group) if node.group in groups else 0
            tints = self.palette_.group_colours()
            background = QBrush(QColor(tints[index % len(tints)]))
        item.setBackground(0, background)
        tooltip = self.tooltip(node)
        item.setToolTip(0, tooltip)
        item.setToolTip(1, tooltip)

    def tooltip(self, node: Node) -> str:
        """Return a node's hover text: thumbnail, what the step changed, reason, note."""
        parts = [f"<b>{html.escape(node.label or node.id)}</b> ({kind_word(node.kind)})"]
        picture = self.preview_of(node)
        if picture is None and node.project is not None:
            picture = node.project.image.path
        thumb = self._thumbs.get(picture) if picture is not None else None
        if thumb is not None:
            parts.append(f'<img src="{html.escape(thumb.as_uri())}">')
        if self.session is not None:
            lines = diff_lines(self.session, node.id)
            if lines:
                parts.append("<br>".join(html.escape(line) for line in lines))
        if node.reason:
            parts.append(f"<i>{html.escape(node.reason)}</i>")
        if node.problem:
            parts.append(f"<i>{html.escape(node.problem)}</i>")
        if node.note:
            parts.append(html.escape(node.note))
        return "<br>".join(parts)

    def _update_breadcrumb(self) -> None:
        """Links from the root to the active node."""
        if self.session is None:
            self.breadcrumb.setText("")
            return
        path = self.session.path(self.session.active_id)
        link = f"color: {self.palette_.primary}; text-decoration: none"
        links = [
            f'<a href="{node.id}" style="{link}">{html.escape(node.label or node.id)}</a>'
            for node in path[:-1]
        ]
        last = path[-1]
        links.append(f"<b>{html.escape(last.label or last.id)}</b>")
        separator = f' <span style="color: {self.palette_.outline}">\u203a</span> '
        self.breadcrumb.setText(separator.join(links))

    # -- events --------------------------------------------------------------------

    def _selected(self) -> None:
        item = self.tree.currentItem()
        if item is not None:
            self.nodeClicked.emit(item.data(0, NODE_ROLE))

    def _context(self, pos: QPoint) -> None:
        item = self.tree.itemAt(pos)
        if item is not None:
            self.contextRequested.emit(
                item.data(0, NODE_ROLE), self.tree.viewport().mapToGlobal(pos)
            )


__all__ = ["NODE_ROLE", "PIN_MARK", "HistoryPanel", "diff_lines", "status_text"]
