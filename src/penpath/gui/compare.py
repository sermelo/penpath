"""Compare view: choose between results side by side (#349).

A grid of tiles, one per step: a variant group, the pinned steps, or every
drawing in the session. Each tile shows the drawing (zoom and scroll shared
by all tiles), its plot numbers (ink, time with the last export profile,
lifts, strokes) once its full drawing is made, and its likeness to the photo
when asked (*Score likeness*: slow, run in the background and cached with the
drawing). Tiles sort by any of those. Per tile: Focus, Pin, Export, Vary,
Delete, and Cancel or Retry while its job is queued or failed.

Tick tiles to *Compare two* (a split view with a draggable divider, or
flicker between them), *Export selected* with a name pattern, or save a
*Contact sheet* PNG. *Resolve group* keeps the group's pinned steps and
deletes the others, after asking.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from PIL import Image
from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPainter, QPaintEvent, QWheelEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGraphicsScene,
    QGraphicsView,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from penpath.core.contact_sheet import render_picture_sheet
from penpath.core.session import JobEvent, Node, PlotNumbers, Session
from penpath.core.session.compare import (
    NAME_PATTERN,
    Selected,
    cached_likeness,
    cached_numbers,
    export_names,
    export_selected,
    likeness_of,
    numbers_of,
)
from penpath.core.session.export import (
    EXPORT_FORMATS,
    ExportError,
    ExportFormat,
    ExportResult,
    format_duration,
    format_length,
)
from penpath.core.session.jobs import queue_keys
from penpath.gui.export import profiles, saved_profile
from penpath.gui.history import PIN_MARK, status_text
from penpath.gui.language import mark, say, tr
from penpath.gui.mipmap import Mipmap, MipmapItem
from penpath.gui.theme import SPACING_MD, SPACING_SM

if TYPE_CHECKING:
    from penpath.gui.main_window import MainWindow

SortKey = Literal["order", "label", "ink", "time", "lifts", "strokes", "likeness"]
SORT_KEYS: tuple[SortKey, ...] = ("order", "label", "ink", "time", "lifts", "strokes", "likeness")
SORT_TEXT: dict[SortKey, str] = {
    "order": mark("Tree order"),
    "label": mark("Label"),
    "ink": mark("Ink"),
    "time": mark("Time"),
    "lifts": mark("Lifts"),
    "strokes": mark("Strokes"),
    "likeness": mark("Likeness"),
}
DRAWN = ("draw", "finish")
TILE_PX = 260
"""Side of a tile's picture."""
COLUMNS = 3
FLICKER_MS = 600
WORKERS = 2
"""Threads working out plot numbers and likeness."""


@dataclass
class TileStats:
    """What is known about a tile's drawing."""

    numbers: PlotNumbers | None = None
    likeness: float | None = None
    scoring: bool = False
    problems: list[str] = field(default_factory=list)

    def text(self) -> str:
        """Lines under the picture: ink and time, lifts and strokes, likeness."""
        lines: list[str] = []
        if self.numbers is not None:
            first = tr("ink {length}", length=format_length(self.numbers.ink_mm))
            if self.numbers.seconds is not None:
                first += f" · {format_duration(self.numbers.seconds)}"
            lines.extend(
                (
                    first,
                    tr(
                        "{lifts} lifts · {strokes} strokes",
                        lifts=self.numbers.lifts,
                        strokes=self.numbers.strokes,
                    ),
                )
            )
        if self.likeness is not None:
            lines.append(tr("likeness {likeness:.3f}", likeness=self.likeness))
        elif self.scoring:
            lines.append(tr("likeness: scoring..."))
        lines.extend(self.problems)
        return "\n".join(lines)

    def value(self, key: SortKey) -> float | None:
        """Return the number a sort key compares (``None`` = not known yet)."""
        if key == "likeness":
            return self.likeness
        if self.numbers is None:
            return None
        values: dict[str, float | None] = {
            "ink": self.numbers.ink_mm,
            "time": self.numbers.seconds,
            "lifts": self.numbers.lifts,
            "strokes": self.numbers.strokes,
        }
        return values.get(key)


def sort_ids(
    ids: list[str], labels: dict[str, str], stats: dict[str, TileStats], key: SortKey
) -> list[str]:
    """Order tiles: by label, by a number (unknown last; likeness best first), or as given."""
    if key == "order":
        return list(ids)
    if key == "label":
        return sorted(ids, key=lambda i: (labels.get(i) or i).lower())
    known = [i for i in ids if stats.get(i, TileStats()).value(key) is not None]
    unknown = [i for i in ids if i not in known]
    known.sort(key=lambda i: stats[i].value(key) or 0.0, reverse=key == "likeness")
    return known + unknown


class _Results(QObject):
    """Brings results from the worker threads to the GUI thread (queued signal)."""

    arrived = Signal(str, str, object)


class PictureView(QGraphicsView):
    """A picture fitted into the tile, zoomed by the compare view (all tiles alike).

    Signals
    -------
    wheelZoom(int)
        The wheel turned over it (+1 in, -1 out).
    """

    wheelZoom = Signal(int)  # ruff: ignore[mixed-case-variable-in-class-scope] (Qt signal)

    def __init__(self) -> None:
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.item = MipmapItem()
        self.scene().addItem(self.item)
        self.setFixedSize(TILE_PX, TILE_PX)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setBackgroundBrush(Qt.GlobalColor.white)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.zoom = 1.0

    def set_picture(self, picture: Path | None) -> None:
        """Show a picture file (``None`` = empty)."""
        image = QImage(str(picture)) if picture is not None else QImage()
        self.item.set_image(image)
        self.scene().setSceneRect(self.item.full_rect())
        self.set_zoom(self.zoom)

    def set_zoom(self, zoom: float) -> None:
        """Scale to ``zoom`` times "fit in the tile"."""
        self.zoom = zoom
        size = self.item.full_size()
        self.resetTransform()
        if size.width() and size.height():
            fit = min(TILE_PX / size.width(), TILE_PX / size.height())
            self.scale(fit * zoom, fit * zoom)
            self.item.set_zoom(fit * zoom * self.devicePixelRatioF())

    def wheelEvent(self, event: QWheelEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Zoom all tiles together."""
        self.wheelZoom.emit(1 if event.angleDelta().y() > 0 else -1)


class Tile(QFrame):
    """One step: tick to select, picture, numbers, actions.

    Signals
    -------
    requested(str, str)
        An action (``focus``, ``pin``, ``export``, ``vary``, ``delete``,
        ``cancel``, ``retry``) and the step's id.
    """

    requested = Signal(str, str)

    def __init__(self, node_id: str) -> None:
        super().__init__()
        self.node_id = node_id
        self.setProperty("class", "card")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Maximum)
        layout = QVBoxLayout(self)
        layout.setSpacing(SPACING_SM)
        self.check = QCheckBox()
        self.view = PictureView()
        self.older = QLabel()
        self.older.setProperty("class", "muted")
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setMinimumHeight(48)
        self.info.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        buttons = QHBoxLayout()
        buttons.setSpacing(2)
        self.buttons: dict[str, QToolButton] = {}
        for action, text, tip in (
            ("focus", tr("Focus"), tr("Show this step in the window")),
            ("pin", tr("Pin"), tr("Pin or unpin (Resolve group keeps pinned steps)")),
            ("export", tr("Export"), tr("Export this drawing...")),
            ("vary", tr("Vary"), tr("Try variations of this step...")),
            ("delete", tr("Delete"), tr("Delete this step and its branch...")),
            ("cancel", tr("Cancel"), tr("Stop drawing it")),
            ("retry", tr("Retry"), tr("Draw it again")),
        ):
            button = QToolButton()
            button.setText(text)
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, a=action: self.requested.emit(a, self.node_id))
            buttons.addWidget(button)
            self.buttons[action] = button
        buttons.addStretch(1)
        layout.addWidget(self.check)
        layout.addWidget(self.view)
        layout.addWidget(self.older)
        layout.addWidget(self.info)
        layout.addLayout(buttons)

    def show_node(
        self, node: Node, stats: TileStats, progress: str | None, older: str | None
    ) -> None:
        """Show the step's label, status, numbers and which actions apply."""
        self.check.setText((PIN_MARK if node.pinned else "") + (node.label or node.id))
        self.buttons["pin"].setText(tr("Unpin") if node.pinned else tr("Pin"))
        status = status_text(node, progress)
        busy = node.status in ("queued", "running")
        stopped = node.status in ("failed", "cancelled")
        lines = [] if node.status == "ready" else [status]
        if node.status == "failed" and node.reason:
            lines.append(node.reason)
        text = stats.text()
        self.info.setText("\n".join([*lines, text] if text else lines))
        self.older.setText(tr("made with penpath {older}", older=older) if older else "")
        self.older.setVisible(bool(older))
        self.buttons["cancel"].setVisible(busy)
        self.buttons["retry"].setVisible(stopped)
        self.buttons["export"].setEnabled(node.kind in DRAWN and node.project is not None)


class SplitPicture(QWidget):
    """Two pictures on top of each other: A left of the divider, B right of it."""

    def __init__(self) -> None:
        super().__init__()
        self.pictures = (Mipmap(), Mipmap())
        self.split = 0.5
        self.setMinimumSize(400, 300)

    def set_pictures(self, first: Path | None, second: Path | None) -> None:
        """Show two picture files (missing ones are blank)."""
        self.pictures = tuple(  # type: ignore[assignment]
            Mipmap(QImage(str(p)) if p is not None else None) for p in (first, second)
        )
        self.update()

    def set_split(self, split: float) -> None:
        """Move the divider (0 = all B, 1 = all A)."""
        self.split = min(1.0, max(0.0, split))
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Draw A, then B right of the divider, both fitted alike."""
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.rect(), Qt.GlobalColor.white)
        first, second = self.pictures
        reference = first if not first.isNull() else second
        if reference.isNull():
            return
        size = reference.size()
        scale = min(self.width() / size.width(), self.height() / size.height())
        target = QRectF(0, 0, size.width() * scale, size.height() * scale)
        target.moveCenter(QRectF(self.rect()).center())
        zoom = scale * self.devicePixelRatioF()
        shown = first.at(zoom)
        painter.drawImage(target, shown, QRectF(shown.rect()))
        divider = target.left() + target.width() * self.split
        painter.setClipRect(QRectF(divider, 0, self.width() - divider, self.height()))
        shown = second.at(zoom)
        painter.drawImage(target, shown, QRectF(shown.rect()))
        painter.setClipping(False)
        painter.setPen(Qt.GlobalColor.red)
        painter.drawLine(round(divider), 0, round(divider), self.height())


class CompareTwo(QDialog):
    """Two results: a split view with a divider, or flicker between them."""

    def __init__(
        self, labels: tuple[str, str], pictures: tuple[Path | None, Path | None], parent: QWidget
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{labels[0]}  |  {labels[1]}")
        self.picture = SplitPicture()
        self.picture.set_pictures(*pictures)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setValue(50)
        self.slider.valueChanged.connect(lambda v: self.picture.set_split(v / 100))
        self.flicker = QCheckBox(tr("Flicker"))
        self.flicker.toggled.connect(self._flicker)
        self.timer = QTimer(self)
        self.timer.setInterval(FLICKER_MS)
        self.timer.timeout.connect(self._swap)
        row = QHBoxLayout()
        row.addWidget(QLabel(labels[0]))
        row.addWidget(self.slider, 1)
        row.addWidget(QLabel(labels[1]))
        row.addWidget(self.flicker)
        layout = QVBoxLayout(self)
        layout.addWidget(self.picture, 1)
        layout.addLayout(row)
        self.resize(900, 700)

    def _flicker(self, on: bool) -> None:
        self.slider.setEnabled(not on)
        if on:
            self.picture.set_split(1.0)
            self.timer.start()
        else:
            self.timer.stop()
            self.picture.set_split(self.slider.value() / 100)

    def _swap(self) -> None:
        self.picture.set_split(0.0 if self.picture.split > 0.5 else 1.0)


class BatchExportDialog(QDialog):
    """Folder, name pattern, formats and profile for "Export selected"."""

    def __init__(self, session: Session, node_ids: list[str], parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Export {node_ids} drawings", node_ids=len(node_ids)))
        self.session = session
        self.node_ids = node_ids
        self.folder = QLineEdit(str(Path.home()))
        browse = QPushButton(tr("Browse..."))
        browse.clicked.connect(self._browse)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(browse)
        self.pattern = QLineEdit(NAME_PATTERN)
        self.pattern.setToolTip(tr("Fields: {n} (1, 2...), {label}, {id}, {group}, {pfm}"))
        self.names = QLabel()
        self.names.setWordWrap(True)
        self.names.setProperty("class", "muted")
        self.formats = {
            f: QCheckBox(f.upper() if f != "project" else tr("Project")) for f in EXPORT_FORMATS
        }
        self.formats["svg"].setChecked(True)
        format_row = QHBoxLayout()
        for box in self.formats.values():
            format_row.addWidget(box)
        self.profile = QComboBox()
        self.profile.addItems(profiles())
        if (last := saved_profile()) is not None:
            self.profile.setCurrentText(last)
        self.overwrite = QCheckBox(tr("Overwrite existing files"))
        form = QFormLayout()
        form.addRow(tr("Folder"), folder_row)
        form.addRow(tr("Names"), self.pattern)
        form.addRow("", self.names)
        form.addRow(tr("Formats"), format_row)
        form.addRow(tr("Machine"), self.profile)
        form.addRow("", self.overwrite)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok.setText(tr("Export"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.pattern.textChanged.connect(self._preview)
        for box in self.formats.values():
            box.toggled.connect(self._preview)
        self._preview()

    def chosen_formats(self) -> list[ExportFormat]:
        """Ticked formats."""
        return [f for f, box in self.formats.items() if box.isChecked()]

    def _preview(self) -> None:
        try:
            names = export_names(self.session, self.node_ids, self.pattern.text())
        except ExportError as error:
            self.names.setText(str(error))
            self.ok.setEnabled(False)
            return
        shown = ", ".join(names[:4]) + (", ..." if len(names) > 4 else "")
        self.names.setText(shown)
        self.ok.setEnabled(bool(self.chosen_formats()))
        self.profile.setEnabled(self.formats["gcode"].isChecked())

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("Export into"), self.folder.text())
        if folder:
            self.folder.setText(folder)


def _exec(dialog: QDialog) -> bool:
    return dialog.exec() == QDialog.DialogCode.Accepted


class CompareView(QDialog):
    """The compare grid (one at a time, opened by the window).

    Parameters
    ----------
    window : MainWindow
        The window whose session, job queue and actions are used.
    """

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.setWindowTitle(tr("Compare"))
        self.resize(1140, 780)
        self.window_ = window
        self.tiles: dict[str, Tile] = {}
        self.stats: dict[str, TileStats] = {}
        self._progress: dict[str, str] = {}
        self._pending: set[tuple[str, str]] = set()
        self._futures: list[Future[None]] = []
        self._executor = ThreadPoolExecutor(WORKERS, thread_name_prefix="penpath-compare")
        self._results = _Results()
        self._results.arrived.connect(self._arrived)
        self._syncing = False
        self.run_dialog: Callable[[QDialog], bool] = _exec
        """Runs a modal dialog; ``True`` when accepted (tests replace it)."""
        self.ask_resolve: Callable[[int, int], bool] = self._ask_resolve
        """Asks before resolving a group: (kept, deleted) -> go ahead."""
        self.ask_sheet_path: Callable[[], Path | None] = self._ask_sheet_path
        """Asks where to save the contact sheet (``None`` = cancelled)."""
        self.two: CompareTwo | None = None

        self.source = QComboBox()
        self.source.currentIndexChanged.connect(lambda _i: self.refresh())
        self.sort = QComboBox()
        for key in SORT_KEYS:
            self.sort.addItem(say(SORT_TEXT[key]), key)
        self.sort.currentIndexChanged.connect(lambda _i: self._place())
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(100, 800)
        self.zoom.setValue(100)
        self.zoom.setToolTip(tr("Zoom of every tile (the wheel over a tile too)"))
        self.zoom.valueChanged.connect(self._zoom_all)
        top = QHBoxLayout()
        top.addWidget(QLabel(tr("Show")))
        top.addWidget(self.source, 1)
        top.addWidget(QLabel(tr("Sort by")))
        top.addWidget(self.sort)
        top.addWidget(QLabel(tr("Zoom")))
        top.addWidget(self.zoom)

        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setSpacing(SPACING_MD)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.grid_host)
        self.empty = QLabel(tr("Nothing to compare here yet."))
        self.empty.setProperty("class", "placeholder")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.score_button = QPushButton(tr("Score likeness"))
        self.score_button.setToolTip(tr("How much each drawing looks like the photo (slow; kept)"))
        self.score_button.clicked.connect(self.score_likeness)
        self.two_button = QPushButton(tr("Compare two"))
        self.two_button.clicked.connect(self.compare_two)
        self.export_button = QPushButton(tr("Export selected..."))
        self.export_button.clicked.connect(self.ask_export_selected)
        self.sheet_button = QPushButton(tr("Contact sheet..."))
        self.sheet_button.clicked.connect(self.ask_contact_sheet)
        self.resolve_button = QPushButton(tr("Resolve group..."))
        self.resolve_button.setToolTip(tr("Keep the pinned steps of this group, delete the others"))
        self.resolve_button.clicked.connect(self.resolve)
        self.select_all = QCheckBox(tr("All"))
        self.select_all.toggled.connect(self._select_all)
        bottom = QHBoxLayout()
        bottom.addWidget(self.select_all)
        for button in (
            self.score_button,
            self.two_button,
            self.export_button,
            self.sheet_button,
        ):
            bottom.addWidget(button)
        bottom.addStretch(1)
        bottom.addWidget(self.resolve_button)
        self.status = QLabel()
        self.status.setProperty("class", "muted")

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.empty)
        layout.addWidget(scroll, 1)
        layout.addLayout(bottom)
        layout.addWidget(self.status)
        self.fill_sources()
        self.refresh()

    # -- what is shown -------------------------------------------------------------

    @property
    def session(self) -> Session | None:
        """The window's session."""
        return self.window_.session

    def fill_sources(self, keep: str | None = None) -> None:
        """List the open groups, the resolved ones, Pinned and Everything."""
        current = keep or self.source.currentData()
        self.source.blockSignals(True)
        self.source.clear()
        if self.session is not None:
            for group in reversed(self.session.groups):
                text = (
                    tr("Group: {name} (resolved)", name=group.name)
                    if group.resolved
                    else tr("Group: {name}", name=group.name)
                )
                self.source.addItem(text, f"group:{group.id}")
        self.source.addItem(tr("Pinned steps"), "pinned")
        self.source.addItem(tr("Every drawing"), "all")
        index = self.source.findData(current) if current else 0
        self.source.setCurrentIndex(max(0, index))
        self.source.blockSignals(False)

    def show_source(self, source: str) -> None:
        """Show ``group:ID``, ``pinned`` or ``all``."""
        self.fill_sources(keep=source)
        self.refresh()

    def group_id(self) -> str | None:
        """Return the group shown, if a group is shown."""
        data = str(self.source.currentData() or "")
        return data.removeprefix("group:") if data.startswith("group:") else None

    def nodes(self) -> list[Node]:
        """Return the steps of the chosen source, in tree order."""
        if self.session is None:
            return []
        data = str(self.source.currentData() or "all")
        group = self.group_id()
        if group is not None:
            return [n for n in self.session if n.group == group]
        if data == "pinned":
            return [n for n in self.session if n.pinned]
        return [n for n in self.session if n.kind in DRAWN and n.project is not None]

    def refresh(self) -> None:
        """Rebuild the tiles for the chosen source; start what their numbers need."""
        for tile in self.tiles.values():
            tile.setParent(None)
            tile.deleteLater()
        self.tiles.clear()
        for node in self.nodes():
            tile = Tile(node.id)
            tile.requested.connect(self._requested)
            tile.check.toggled.connect(lambda _on: self._update_buttons())
            tile.view.wheelZoom.connect(self._wheel)
            for bar in (tile.view.horizontalScrollBar(), tile.view.verticalScrollBar()):
                bar.valueChanged.connect(lambda _v, view=tile.view: self._sync_scroll(view))
            tile.view.set_zoom(self.zoom.value() / 100)
            self.tiles[node.id] = tile
            self.stats.setdefault(node.id, TileStats())
            self.window_.want_full_result(node.id)
            self.update_node(node.id)
        self.empty.setVisible(not self.tiles)
        group = self.group_id()
        open_group = (
            group is not None
            and self.session is not None
            and not next((g.resolved for g in self.session.groups if g.id == group), True)
        )
        self.resolve_button.setEnabled(open_group)
        self._place()
        self._update_buttons()

    def _place(self) -> None:
        """Put the tiles in the grid in the chosen order."""
        for tile in self.tiles.values():
            self.grid.removeWidget(tile)
        for index, node_id in enumerate(self.ordered_ids()):
            self.grid.addWidget(self.tiles[node_id], index // COLUMNS, index % COLUMNS)

    def ordered_ids(self) -> list[str]:
        """Tile ids in the chosen sort order."""
        ids = list(self.tiles)
        labels = {}
        if self.session is not None:
            labels = {i: self.session.node(i).label or i for i in ids}
        key: SortKey = self.sort.currentData() or "order"
        return sort_ids(ids, labels, self.stats, key)

    def update_node(self, node_id: str) -> None:
        """Redraw one tile and fetch its numbers once its full drawing exists."""
        tile = self.tiles.get(node_id)
        if tile is None or self.session is None:
            return
        try:
            node = self.session.node(node_id)
        except ValueError:
            return
        picture, older = self.window_.picture_of(node)
        tile.view.set_picture(picture)
        stats = self.stats.setdefault(node_id, TileStats())
        self._fetch_numbers(node, stats)
        tile.show_node(node, stats, self._progress.get(node_id), older)

    def job_event(self, event: JobEvent) -> None:
        """Update a tile when its job moves on (the window forwards its events)."""
        if event.node_id not in self.tiles:
            return
        if event.status == "progress":
            self._progress[event.node_id] = event.message
        else:
            self._progress.pop(event.node_id, None)
        self.update_node(event.node_id)
        if event.status == "ready":
            self._place()

    # -- numbers and likeness (off the GUI thread) ---------------------------------

    def _svg_key(self, node: Node) -> str | None:
        queue = self.window_.queue
        if queue is None or node.project is None:
            return None
        return queue_keys(node.project, draft=False, use_vpype=queue.use_vpype).svg

    def _fetch_numbers(self, node: Node, stats: TileStats) -> None:
        if stats.numbers is not None or (node.id, "numbers") in self._pending:
            return
        svg = self.window_.full_svg(node.id)
        key = self._svg_key(node)
        queue = self.window_.queue
        if svg is None or key is None or queue is None:
            return
        profile = saved_profile()
        stats.numbers = cached_numbers(queue.cache, key, profile)
        stats.likeness = stats.likeness or cached_likeness(queue.cache, key)
        if stats.numbers is not None:
            return
        self._pending.add((node.id, "numbers"))
        cache = queue.cache

        def work() -> None:
            try:
                value: object = numbers_of(cache, key, svg, profile=profile, node=node.id)
            except ExportError as error:
                self._results.arrived.emit(node.id, "problem", str(error))
                return
            self._results.arrived.emit(node.id, "numbers", value)

        self._futures.append(self._executor.submit(work))

    def score_likeness(self) -> int:
        """Score the shown drawings that have no likeness yet, in the background; how many."""
        queue = self.window_.queue
        if queue is None or self.session is None:
            return 0
        started = 0
        cache = queue.cache
        for node_id in self.tiles:
            node = self.session.node(node_id)
            stats = self.stats[node_id]
            svg, key = self.window_.full_svg(node_id), self._svg_key(node)
            if (
                stats.likeness is not None
                or stats.scoring
                or svg is None
                or key is None
                or node.project is None
            ):
                continue
            stats.scoring = True
            photo = node.project.image.path

            def work(
                node_id: str = node_id, svg: Path = svg, key: str = key, photo: Path = photo
            ) -> None:
                try:
                    value: object = likeness_of(cache, key, svg, photo, node=node_id)
                except ExportError as error:
                    self._results.arrived.emit(node_id, "problem", str(error))
                    return
                self._results.arrived.emit(node_id, "likeness", value)

            self._futures.append(self._executor.submit(work))
            self.update_node(node_id)
            started += 1
        self.status.setText(
            tr("scoring {started} drawing(s)...", started=started)
            if started
            else tr("nothing to score")
        )
        return started

    def _arrived(self, node_id: str, what: str, value: object) -> None:
        stats = self.stats.setdefault(node_id, TileStats())
        if what == "numbers" and isinstance(value, PlotNumbers):
            stats.numbers = value
            self._pending.discard((node_id, "numbers"))
        elif what == "likeness" and isinstance(value, float):
            stats.likeness, stats.scoring = value, False
        else:
            stats.scoring = False
            self._pending.discard((node_id, "numbers"))
            stats.problems.append(str(value))
        self.update_node(node_id)
        self._place()

    def busy(self) -> bool:
        """Whether numbers or likeness are still being worked out."""
        return any(not future.done() for future in self._futures)

    # -- zoom ------------------------------------------------------------------------

    def _zoom_all(self, value: int) -> None:
        for tile in self.tiles.values():
            tile.view.set_zoom(value / 100)

    def _wheel(self, step: int) -> None:
        self.zoom.setValue(round(self.zoom.value() * (1.25 if step > 0 else 0.8)))

    def _sync_scroll(self, source: PictureView) -> None:
        """Scroll every tile to the same place as the one moved (as a fraction)."""
        if self._syncing:
            return
        self._syncing = True
        try:
            fractions = []
            for bar in (source.horizontalScrollBar(), source.verticalScrollBar()):
                span = bar.maximum() - bar.minimum()
                fractions.append((bar.value() - bar.minimum()) / span if span else 0.0)
            for tile in self.tiles.values():
                if tile.view is source:
                    continue
                bars = (tile.view.horizontalScrollBar(), tile.view.verticalScrollBar())
                for bar, fraction in zip(bars, fractions, strict=True):
                    bar.setValue(round(bar.minimum() + fraction * (bar.maximum() - bar.minimum())))
        finally:
            self._syncing = False

    # -- selection and actions ------------------------------------------------------

    def selected(self) -> list[str]:
        """Ticked tiles, in the shown order."""
        return [i for i in self.ordered_ids() if self.tiles[i].check.isChecked()]

    def _select_all(self, on: bool) -> None:
        for tile in self.tiles.values():
            tile.check.setChecked(on)

    def _update_buttons(self) -> None:
        chosen = self.selected()
        self.two_button.setEnabled(len(chosen) == 2)
        self.export_button.setEnabled(bool(chosen))
        self.sheet_button.setEnabled(bool(self.tiles))

    def _requested(self, action: str, node_id: str) -> None:
        window = self.window_
        actions: dict[str, Callable[[], object]] = {
            "focus": lambda: window.checkout(node_id),
            "pin": lambda: window.toggle_pin(node_id),
            "export": lambda: window.ask_export(node_id),
            "vary": lambda: window.open_variations(node_id=node_id),
            "delete": lambda: window.ask_delete(node_id),
            "cancel": lambda: window.cancel_node(node_id),
            "retry": lambda: window.retry_node(node_id),
        }
        actions[action]()
        if action in ("vary", "delete"):
            self.fill_sources()
            self.refresh()
        else:
            self.update_node(node_id)

    def compare_two(self) -> CompareTwo | None:
        """Open the split/flicker view on the two ticked tiles."""
        chosen = self.selected()
        if len(chosen) != 2 or self.session is None:
            return None
        nodes = [self.session.node(i) for i in chosen]
        pictures = [self.window_.picture_of(n)[0] for n in nodes]
        labels = [n.label or n.id for n in nodes]
        if self.two is not None:
            self.two.close()
        self.two = CompareTwo((labels[0], labels[1]), (pictures[0], pictures[1]), self)
        self.two.show()
        return self.two

    def resolve(self) -> list[str]:
        """Resolve the shown group after asking: keep its pinned steps, delete the rest."""
        group = self.group_id()
        if group is None or self.session is None:
            return []
        members = [n for n in self.session if n.group == group]
        kept = sum(1 for n in members if n.pinned)
        if not self.ask_resolve(kept, len(members) - kept):
            return []
        deleted = self.window_.resolve_group(group)
        self.fill_sources()
        self.refresh()
        self.status.setText(
            tr(
                "group resolved: kept {kept}, deleted {deleted}",
                kept=kept,
                deleted=len(members) - kept,
            )
        )
        return deleted

    def _ask_resolve(self, kept: int, deleted: int) -> bool:
        answer = QMessageBox.question(
            self,
            tr("Resolve group"),
            tr(
                "Keep the {kept} pinned step(s) and delete the other {deleted}? This "
                "cannot be undone.",
                kept=kept,
                deleted=deleted,
            ),
        )
        return answer == QMessageBox.StandardButton.Yes

    def ask_export_selected(self) -> list[ExportResult]:
        """Export the ticked drawings with a name pattern (asks folder, pattern, formats)."""
        chosen = self.selected()
        if not chosen or self.session is None:
            return []
        dialog = BatchExportDialog(self.session, chosen, self)
        if not self.run_dialog(dialog):
            return []
        profile = dialog.profile.currentText() if dialog.formats["gcode"].isChecked() else None
        return self.export_selected(
            chosen,
            Path(dialog.folder.text()),
            pattern=dialog.pattern.text(),
            formats=dialog.chosen_formats(),
            profile=profile,
            overwrite=dialog.overwrite.isChecked(),
        )

    def export_selected(
        self,
        node_ids: list[str],
        folder: Path,
        *,
        pattern: str = NAME_PATTERN,
        formats: list[ExportFormat] | None = None,
        profile: str | None = None,
        overwrite: bool = False,
    ) -> list[ExportResult]:
        """Export drawings into ``folder``; ones not drawn yet are queued and reported."""
        if self.session is None:
            return []
        items, missing = [], []
        for node_id in node_ids:
            svg = self.window_.full_svg(node_id)
            if svg is None:
                missing.append(self.session.node(node_id).label or node_id)
                self.window_.want_full_result(node_id)
            else:
                items.append(Selected(node_id, svg))
        if missing:
            self.status.setText(tr("not drawn yet (queued): ") + ", ".join(missing))
            return []
        try:
            results = export_selected(
                self.session,
                items,
                folder,
                pattern=pattern,
                formats=formats or ["svg"],
                profile=profile,
                overwrite=overwrite,
            )
        except ExportError as error:
            self.status.setText(str(error))
            return []
        count = sum(len(r.files) for r in results)
        self.status.setText(tr("wrote {count} file(s) to {folder}", count=count, folder=folder))
        return results

    def _ask_sheet_path(self) -> Path | None:
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Save contact sheet"), "contact_sheet.png", tr("PNG (*.png)")
        )
        return Path(path) if path else None

    def ask_contact_sheet(self) -> Path | None:
        """Save the shown tiles (ticked ones, if any) as one PNG with captions."""
        path = self.ask_sheet_path()
        return self.contact_sheet(path) if path is not None else None

    def contact_sheet(self, path: Path) -> Path | None:
        """Write the contact sheet of the ticked tiles (else all shown) to ``path``."""
        if self.session is None:
            return None
        ids = self.selected() or self.ordered_ids()
        pictures = []
        for node_id in ids:
            node = self.session.node(node_id)
            picture, _older = self.window_.picture_of(node)
            if picture is None:
                continue
            caption = [
                node.label or node.id,
                *self.stats.get(node_id, TileStats()).text().split("\n"),
            ]
            with Image.open(picture) as image:
                pictures.append((image.convert("RGB"), [c for c in caption if c]))
        if not pictures:
            self.status.setText(tr("no drawings to put on a sheet yet"))
            return None
        render_picture_sheet(pictures, columns=COLUMNS).save(path)
        self.status.setText(tr("contact sheet saved: {path}", path=path))
        return path

    def wait_stopped(self) -> None:
        """Stop the background work and wait for what is running (it reads cached files)."""
        self._executor.shutdown(wait=True, cancel_futures=True)

    def done(self, result: int) -> None:
        """Stop the background work when closed."""
        self._executor.shutdown(wait=False, cancel_futures=True)
        super().done(result)


__all__ = [
    "SORT_KEYS",
    "BatchExportDialog",
    "CompareTwo",
    "CompareView",
    "SplitPicture",
    "Tile",
    "TileStats",
    "sort_ids",
]
