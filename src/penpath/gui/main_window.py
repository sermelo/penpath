"""The main window: canvas in the middle, history / inspector / options docks, File menu."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence
from PySide6.QtWidgets import (
    QDockWidget,
    QFileDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from penpath.core.image.load import ImageLoadError
from penpath.core.preview import PreviewError
from penpath.core.resolve import build_project
from penpath.core.session import (
    Session,
    SessionError,
    create_session,
    load_session,
    save_session,
)
from penpath.gui.canvas import PreviewCanvas

PHOTO_FILTER = "Pictures (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp);;All files (*)"
DRAWING_FILTER = "Drawings (*.svg *.gcode);;All files (*)"
SESSION_SUFFIX = ".penpath"
_NODE_ROLE = Qt.ItemDataRole.UserRole
T = TypeVar("T")


def _placeholder(text: str) -> QLabel:
    """Return a grey centred note for a dock that later tickets fill."""
    label = QLabel(text)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setWordWrap(True)
    label.setEnabled(False)
    return label


class MainWindow(QMainWindow):
    """penpath's main window.

    The ``open_*`` and ``save_*`` methods do the work without dialogs (tests and
    ``penpath gui PATH`` call them); the menu actions ask for a path first and
    show errors in a message box.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session: Session | None = None
        self.session_folder: Path | None = None
        self.canvas = PreviewCanvas(self)
        self.setCentralWidget(self.canvas)
        self.history = QTreeWidget()
        self.history.setHeaderLabels(["Step", "Status"])
        self.history.itemSelectionChanged.connect(self._history_selected)
        self.inspector = _placeholder("Settings of the selected step will show here.")
        self.options = _placeholder("Style options and variants will show here.")
        self.history_dock = self._dock(
            "History", self.history, Qt.DockWidgetArea.LeftDockWidgetArea
        )
        self.inspector_dock = self._dock(
            "Inspector", self.inspector, Qt.DockWidgetArea.RightDockWidgetArea
        )
        self.options_dock = self._dock(
            "Options", self.options, Qt.DockWidgetArea.BottomDockWidgetArea
        )
        self.layers_menu = QMenu("&Layers", self)
        self.travel_action = QAction("Show &travel", self, checkable=True)
        self.travel_action.toggled.connect(self.canvas.set_travel)
        self._menus()
        self.canvas.zoomChanged.connect(self._show_zoom)
        self.resize(1200, 800)
        self._update_title()

    # -- doing things (no dialogs) -------------------------------------------------

    def open_photo(self, path: str | Path) -> None:
        """Start an unsaved session on a photo and show it.

        Raises
        ------
        ImageLoadError
            If the file is not a picture penpath can read.
        """
        path = Path(path)
        self.canvas.show_photo(path)
        self.session = Session(build_project(path), params={"photo": path.name})
        self.session_folder = None
        self._after_load()

    def open_session(self, folder: str | Path) -> list[str]:
        """Load a session folder and show its active node; return its snapshot problems.

        Raises
        ------
        SessionError
            If the folder holds no readable session.
        """
        folder = Path(folder)
        loaded = load_session(folder)
        self.session = loaded.session
        self.session_folder = folder
        self._after_load()
        self.show_node(self.session.active_id)
        return [f"{p.node_id}: {p.message}" for p in loaded.problems]

    def open_drawing(self, path: str | Path) -> None:
        """Show an SVG or a penpath G-code file as a simulated plot.

        Raises
        ------
        PreviewError
            If the file cannot be rendered.
        """
        self.canvas.show_drawing(path)
        self._fill_layers()
        self._update_title(Path(path).name)

    def save_session_as(self, folder: str | Path) -> Path:
        """Save the open session into a new folder (``NAME.penpath``) and keep using it.

        Raises
        ------
        SessionError
            If there is no session, or the folder already holds files.
        """
        if self.session is None:
            raise SessionError("nothing to save: open a photo first")
        folder = Path(folder)
        if folder.suffix != SESSION_SUFFIX:
            folder = folder.with_name(folder.name + SESSION_SUFFIX)
        root = self.session.root
        if root.project is None:
            raise SessionError("the session's photo is missing")
        if len(self.session) > 1:
            raise SessionError("saving a new session with more than the photo is not supported yet")
        self.session = create_session(folder, root.project.image.path, project=root.project)
        self.session_folder = folder
        self._after_load()
        return folder

    def save(self) -> Path | None:
        """Save the session into its folder; ``None`` if it has none yet (use save-as)."""
        if self.session is None or self.session_folder is None:
            return None
        save_session(self.session, self.session_folder)
        return self.session_folder

    def show_node(self, node_id: str) -> None:
        """Show a node: its picture (its drawing once the job queue makes one)."""
        if self.session is None:
            return
        node = self.session.node(node_id)
        if node.project is None:
            self.canvas.clear()
            self.statusBar().showMessage(f"{node.label or node.id}: {node.problem}")
            return
        self.canvas.show_photo(node.project.image.path)
        self._fill_layers()

    # -- menus -------------------------------------------------------------------------

    def _menus(self) -> None:
        """Build the File and View menus."""
        file_menu = self.menuBar().addMenu("&File")
        self._action(file_menu, "&Open photo...", self._ask_photo, QKeySequence.StandardKey.Open)
        self._action(file_menu, "Open &session...", self._ask_session, "Ctrl+Shift+O")
        self._action(file_menu, "Open &drawing...", self._ask_drawing, "Ctrl+D")
        file_menu.addSeparator()
        self._action(file_menu, "&Save", self._save_clicked, QKeySequence.StandardKey.Save)
        self._action(file_menu, "Save &as...", self._ask_save_as, QKeySequence.StandardKey.SaveAs)
        file_menu.addSeparator()
        self._action(file_menu, "&Quit", self.close, QKeySequence.StandardKey.Quit)

        view = self.menuBar().addMenu("&View")
        self._action(view, "Zoom &in", self.canvas.zoom_in, QKeySequence.StandardKey.ZoomIn)
        self._action(view, "Zoom &out", self.canvas.zoom_out, QKeySequence.StandardKey.ZoomOut)
        self._action(view, "&Fit", self.canvas.fit, "Ctrl+0")
        self._action(view, "&Actual size", self.canvas.actual_size, "Ctrl+1")
        view.addSeparator()
        view.addAction(self.travel_action)
        view.addMenu(self.layers_menu)
        view.addSeparator()
        for dock in (self.history_dock, self.inspector_dock, self.options_dock):
            view.addAction(dock.toggleViewAction())
        self._fill_layers()

    def _action(
        self,
        menu: QMenu,
        text: str,
        slot: object,
        shortcut: QKeySequence.StandardKey | str | None = None,
    ) -> QAction:
        """Add a menu action."""
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(slot)
        menu.addAction(action)
        return action

    def _dock(self, title: str, widget: QWidget, area: Qt.DockWidgetArea) -> QDockWidget:
        """Add a dock."""
        dock = QDockWidget(title, self)
        dock.setObjectName(f"{title.lower()}_dock")
        dock.setWidget(widget)
        self.addDockWidget(area, dock)
        return dock

    def _fill_layers(self) -> None:
        """One checkable entry per layer of the drawing shown."""
        self.layers_menu.clear()
        layers = self.canvas.layers
        self.layers_menu.setEnabled(bool(layers))
        self.travel_action.setEnabled(self.canvas.source is not None)
        for layer in layers:
            action = QAction(layer.label, self.layers_menu, checkable=True)
            action.setChecked(self.canvas.is_layer_visible(layer.id))
            action.toggled.connect(
                lambda on, layer_id=layer.id: self.canvas.set_layer_visible(layer_id, on)
            )
            self.layers_menu.addAction(action)

    # -- dialogs -------------------------------------------------------------------

    def _ask_photo(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open photo", "", PHOTO_FILTER)
        if path:
            self._try(self.open_photo, path)

    def _ask_session(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Open session folder (NAME.penpath)")
        if folder:
            problems = self._try(self.open_session, folder)
            if problems:
                QMessageBox.warning(self, "Some steps no longer load", "\n".join(problems))

    def _ask_drawing(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open drawing", "", DRAWING_FILTER)
        if path:
            self._try(self.open_drawing, path)

    def _ask_save_as(self) -> None:
        if self.session is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save session as", f"{self.session.root.label}{SESSION_SUFFIX}"
        )
        if path:
            self._try(self.save_session_as, path)

    def _save_clicked(self) -> None:
        if self.session is None:
            return
        if self.session_folder is None:
            self._ask_save_as()
        else:
            self._try(self.save)

    def _try(self, action: Callable[..., T], *args: object) -> T | None:
        """Run an action; show its error in a message box instead of raising."""
        try:
            return action(*args)
        except (ImageLoadError, PreviewError, SessionError, OSError) as error:
            QMessageBox.warning(self, "penpath", str(error))
            return None

    # -- updates -------------------------------------------------------------------

    def _after_load(self) -> None:
        """Refresh the history tree and title after the session changed."""
        self.history.blockSignals(True)
        try:
            self._fill_history()
        finally:
            self.history.blockSignals(False)
        self._fill_layers()
        self._update_title()

    def _fill_history(self) -> None:
        """One tree item per node, the active one selected."""
        self.history.clear()
        if self.session is None:
            return
        items: dict[str, QTreeWidgetItem] = {}
        for node in self.session:
            parent = items.get(node.parent) if node.parent else None
            item = QTreeWidgetItem([node.label or node.id, node.status])
            item.setData(0, _NODE_ROLE, node.id)
            if parent is None:
                self.history.addTopLevelItem(item)
            else:
                parent.addChild(item)
            items[node.id] = item
        self.history.expandAll()
        self.history.setCurrentItem(items[self.session.active_id])

    def _history_selected(self) -> None:
        item = self.history.currentItem()
        if item is not None and self.session is not None:
            node_id = item.data(0, _NODE_ROLE)
            if node_id != self.session.active_id:
                self.session.checkout(node_id)
            self.show_node(node_id)

    def _show_zoom(self, zoom: float) -> None:
        self.statusBar().showMessage(f"{zoom * 100:.0f} %", 2000)

    def _update_title(self, shown: str | None = None) -> None:
        """Window title: what is open and whether the session is saved."""
        if shown is not None:
            self.setWindowTitle(f"{shown} - penpath")
        elif self.session is None:
            self.setWindowTitle("penpath")
        elif self.session_folder is None:
            self.setWindowTitle(f"{self.session.root.label} (not saved) - penpath")
        else:
            self.setWindowTitle(f"{self.session_folder.name} - penpath")

    def closeEvent(self, event: QCloseEvent) -> None:  # ruff: ignore[invalid-function-name] (Qt override)
        """Save a session that has a folder before closing."""
        self.save()
        event.accept()


__all__ = ["MainWindow"]
