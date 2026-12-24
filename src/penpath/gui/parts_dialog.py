"""Draw parts of the photo their own way (#469): suggest, group, choose.

The photo is split into parts, by what MobileSAM sees as one thing or by
colour. A click on the photo selects a part; *Merge* joins the selected parts
into a group, which can be named and drawn in a style of its own, with fewer
lines, or left as paper. Apply makes one drawing step
(:mod:`penpath.core.session.parts`); on a step made here the window opens with
its groups. Changes have their own undo (Ctrl+Z, Ctrl+Shift+Z).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from colorsys import hsv_to_rgb
from dataclasses import replace
from importlib.util import find_spec
from typing import cast

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from PySide6.QtCore import QItemSelectionModel, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from penpath.core.convert import takes_density
from penpath.core.drawing.registry import list_pfms
from penpath.core.image.depth_model import ModelFile
from penpath.core.image.parts import Method, suggest_parts
from penpath.core.models import PFMSettingsUnion
from penpath.core.session.image_steps import download_models, missing_models
from penpath.core.session.parts import (
    PartGroup,
    groups_of_parts,
    merge_groups,
    split_groups,
)
from penpath.gui.canvas import pil_to_qimage
from penpath.gui.language import mark, say, tr
from penpath.gui.mask_editor import MarkView
from penpath.gui.tasks import BackgroundTask, TaskControl
from penpath.presets.pfms import list_pfm_preset_ids_for_pfm

PREVIEW_LONG_SIDE = 1200
METHOD_TEXT: dict[Method, tuple[str, str]] = {
    "objects": (
        mark("Objects"),
        mark("What belongs together: sky, a tree, a person (MobileSAM model, 10 to 30 seconds)"),
    ),
    "colour": (
        mark("Areas of one colour"),
        mark("Quick, without a model; good for buildings and flat colours, poor on faces and fur"),
    ),
}
_MAIN, _BLANK, _OWN = "main", "blank", "own"
_MODELS = {"step": "cutout", "points": [[0, 0]]}
"""Suggesting objects needs the models of a cut-out by points."""

State = tuple[NDArray[np.int32] | None, tuple[PartGroup, ...]]


def style_names() -> list[str]:
    """Every style, each followed by its presets (``hatch``, ``hatch:fine``...)."""
    return [name for style in list_pfms() for name in (style, *list_pfm_preset_ids_for_pfm(style))]


def _style_text(name: str) -> str:
    return name.replace("_", " ").replace(":", " · ")


def _tint(group: PartGroup) -> tuple[int, int, int]:
    """Colour of a group: neighbouring numbers get colours far apart (golden ratio)."""
    red, green, blue = hsv_to_rgb(min(group.numbers) * 0.618 % 1, 0.75, 0.95)
    return round(255 * red), round(255 * green), round(255 * blue)


class PartsDialog(QDialog):
    """Suggest the photo's parts, group them and choose how each group is drawn.

    Parameters
    ----------
    image : PIL.Image.Image
        The active step's full-size picture.
    main_style : str
        The step's own style, which parts follow unless told otherwise.
    saved : tuple | None, optional
        Part numbers and groups to start with (:func:`~penpath.core.session.parts.load_groups`).
    ask_download : Callable[[list[ModelFile]], bool] | None, optional
        Asks before missing models are downloaded; ``None`` never downloads.
    """

    def __init__(
        self,
        image: Image.Image,
        main_style: str,
        *,
        saved: tuple[NDArray[np.int32], Sequence[PartGroup]] | None = None,
        ask_download: Callable[[list[ModelFile]], bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Parts of the photo"))
        self.image = image
        self.main_style = main_style
        self.ask_download = ask_download
        self.parts: NDArray[np.int32] | None = saved[0] if saved else None
        self.groups: tuple[PartGroup, ...] = tuple(saved[1]) if saved else ()
        self._start: State = (self.parts, self.groups)
        self._undo: list[State] = []
        self._redo: list[State] = []
        self.task: BackgroundTask | None = None
        self._filling = False

        shrink = min(1.0, PREVIEW_LONG_SIDE / max(image.size))
        self._small_size = (
            max(1, round(image.width * shrink)),
            max(1, round(image.height * shrink)),
        )
        self._small_parts: NDArray[np.int32] | None = None
        self.scene = QGraphicsScene(self)
        picture = QGraphicsPixmapItem(
            QPixmap.fromImage(pil_to_qimage(image.convert("RGB").resize(self._small_size)))
        )
        self.overlay = QGraphicsPixmapItem()
        for item in (picture, self.overlay):
            item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
            item.setScale(image.width / self._small_size[0])
            self.scene.addItem(item)
        self.scene.setSceneRect(QRectF(0, 0, image.width, image.height))
        self.view = MarkView(self.scene)
        self.view.pressed.connect(self.click)

        panel = QWidget()
        panel.setMinimumWidth(340)
        side = QVBoxLayout(panel)
        side.setContentsMargins(0, 0, 0, 0)
        side.addLayout(self._suggest_row())
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setProperty("class", "muted")
        side.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.hide()
        self.stop_button = QPushButton(tr("Stop"))
        self.stop_button.clicked.connect(self._stop)
        self.stop_button.hide()
        side.addWidget(self.progress)
        side.addWidget(self.stop_button)
        self.list = QTreeWidget()
        self.list.setHeaderLabels([tr("Part"), tr("Drawn as")])
        self.list.setRootIsDecorated(False)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.list.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.list.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.list.header().setStretchLastSection(False)
        self.list.itemSelectionChanged.connect(self._selected)
        self.list.itemDoubleClicked.connect(lambda item, _column: self.list.editItem(item, 0))
        self.list.itemChanged.connect(self._renamed)
        side.addWidget(self.list, 1)
        side.addLayout(self._group_buttons())
        side.addLayout(self._treatment())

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
        self.resize(1180, 780)
        self._refresh()

    # -- building ----------------------------------------------------------------------

    def _suggest_row(self) -> QHBoxLayout:
        self.method_box = QComboBox()
        for method, (text, tip) in METHOD_TEXT.items():
            self.method_box.addItem(say(text), method)
            self.method_box.setItemData(
                self.method_box.count() - 1, say(tip), Qt.ItemDataRole.ToolTipRole
            )
        if find_spec("onnxruntime") is None:  # no `ml` extra: the one that works
            self.method_box.setCurrentIndex(self.method_box.findData("colour"))
        self.suggest_button = QPushButton(tr("Suggest parts"))
        self.suggest_button.setToolTip(tr("Split the photo into parts again"))
        self.suggest_button.clicked.connect(self.suggest)
        row = QHBoxLayout()
        row.addWidget(self.method_box, 1)
        row.addWidget(self.suggest_button)
        return row

    def _group_buttons(self) -> QGridLayout:
        self.merge_button = QPushButton(tr("Merge"))
        self.merge_button.setToolTip(tr("Join the selected parts into one"))
        self.merge_button.clicked.connect(self.merge)
        self.split_button = QPushButton(tr("Split"))
        self.split_button.setToolTip(tr("Take the merged parts apart again"))
        self.split_button.clicked.connect(self.split)
        self.rename_button = QPushButton(tr("Rename"))
        self.rename_button.clicked.connect(self._rename_clicked)
        self.undo_button = QPushButton(tr("Undo"))
        self.undo_button.clicked.connect(self.undo)
        self.redo_button = QPushButton(tr("Redo"))
        self.redo_button.clicked.connect(self.redo)
        grid = QGridLayout()
        buttons = (self.merge_button, self.split_button, self.rename_button)
        for column, button in enumerate((*buttons, self.undo_button, self.redo_button)):
            grid.addWidget(button, column // 3, column % 3)
        return grid

    def _treatment(self) -> QFormLayout:
        self.style_box = QComboBox()
        self.style_box.addItem(tr("main style ({name})", name=_style_text(self.main_style)), _MAIN)
        self.style_box.addItem(tr("blank paper"), _BLANK)
        self.style_box.insertSeparator(2)
        for name in style_names():
            self.style_box.addItem(_style_text(name), name)
        self.style_box.activated.connect(lambda _index: self._style_chosen())
        self.density_box = QSpinBox()
        self.density_box.setRange(20, 100)
        self.density_box.setSingleStep(10)
        self.density_box.setSuffix(" %")
        self.density_box.setKeyboardTracking(False)
        self.density_box.setToolTip(
            tr("Fewer lines than usual; works with hatch, patch hatch and flow hatch")
        )
        self.density_box.valueChanged.connect(self._density_chosen)
        form = QFormLayout()
        form.addRow(tr("Draw as"), self.style_box)
        form.addRow(tr("Lines"), self.density_box)
        return form

    # -- groups ------------------------------------------------------------------------

    def ready(self) -> bool:
        """Whether Apply has something to record."""
        parts, groups = self._start
        changed = self.parts is not parts or self.groups != groups
        return changed and any(not group.plain for group in (*self.groups, *groups))

    def selected(self) -> list[int]:
        """Positions of the selected groups."""
        return sorted(self.list.indexOfTopLevelItem(i) for i in self.list.selectedItems())

    def _row(self, position: int) -> QTreeWidgetItem:
        return cast("QTreeWidgetItem", self.list.topLevelItem(position))

    def select(self, positions: Sequence[int]) -> None:
        """Select these groups, in the list and on the photo."""
        self.list.blockSignals(True)
        self.list.clearSelection()
        for position in positions:
            self._row(position).setSelected(True)
        if positions:
            self.list.selectionModel().setCurrentIndex(
                self.list.model().index(positions[-1], 0),
                QItemSelectionModel.SelectionFlag.NoUpdate,
            )
            self.list.scrollToItem(self._row(positions[-1]))
        self.list.blockSignals(False)
        self._selected()

    def click(self, point: QPointF) -> None:
        """Select the part at ``point`` (full-size pixels), or drop it from the selection."""
        x, y = int(point.x()), int(point.y())
        if self.parts is None or not (0 <= x < self.image.width and 0 <= y < self.image.height):
            return
        number = int(self.parts[y, x])
        found = next(i for i, group in enumerate(self.groups) if number in group.numbers)
        self.select(sorted({found} ^ set(self.selected())))

    def _change(self, groups: Sequence[PartGroup], select: Sequence[int]) -> None:
        """Take over new groups as one undoable change."""
        if tuple(groups) != self.groups:
            self._undo.append((self.parts, self.groups))
            self._redo.clear()
            self.groups = tuple(groups)
        self._refresh(select)

    def merge(self) -> None:
        """Join the selected groups."""
        chosen = self.selected()
        if len(chosen) > 1:
            self._change(merge_groups(self.groups, chosen), chosen[:1])

    def split(self) -> None:
        """Take the selected groups apart into the parts they were made from."""
        chosen = self.selected()
        kept = {number for index in chosen for number in self.groups[index].numbers}
        groups = split_groups(self.groups, chosen, self._part_name())
        self._change(groups, [i for i, group in enumerate(groups) if group.numbers <= kept])

    def rename(self, position: int, name: str) -> None:
        """Name a group (an empty name keeps the old one)."""
        groups = list(self.groups)
        groups[position] = replace(groups[position], name=name.strip() or groups[position].name)
        self._change(groups, self.selected())

    def set_style(self, style: str | None) -> None:
        """Draw the selected groups in a style or preset; ``None`` is the main style."""
        self._treat(blank=False, style=style)

    def set_blank(self) -> None:
        """Leave the selected groups as paper."""
        self._treat(blank=True, style=None)

    def set_density(self, density: float) -> None:
        """Draw the selected groups with this share of the usual lines, where their style can."""
        chosen = self.selected()
        self._change(
            [
                replace(group, density=density)
                if index in chosen and self._takes_density(group)
                else group
                for index, group in enumerate(self.groups)
            ],
            chosen,
        )

    def _treat(self, *, blank: bool, style: str | None) -> None:
        chosen = self.selected()
        groups = list(self.groups)
        for index in chosen:
            group = replace(groups[index], blank=blank, style=style)
            groups[index] = group if self._takes_density(group) else replace(group, density=1.0)
        self._change(groups, chosen)

    def _style_name(self, style: str | PFMSettingsUnion | None) -> str:
        if style is None:
            return self.main_style
        return style if isinstance(style, str) else style.pfm_type

    def _takes_density(self, group: PartGroup) -> bool:
        return not group.blank and takes_density(self._style_name(group.style))

    def undo(self) -> None:
        """Take back the last change."""
        self._step(self._undo, self._redo)

    def redo(self) -> None:
        """Make the last change taken back again."""
        self._step(self._redo, self._undo)

    def _step(self, source: list[State], target: list[State]) -> None:
        if source and not self._busy():
            target.append((self.parts, self.groups))
            self._take(source.pop())

    def _take(self, state: State) -> None:
        self.parts, self.groups = state
        self._small_parts = None
        self._refresh()

    # -- widgets -----------------------------------------------------------------------

    def _selected(self) -> None:
        self._show_choice()
        self._draw_overlay()

    def _renamed(self, item: QTreeWidgetItem, column: int) -> None:
        if not self._filling and column == 0:
            self.rename(self.list.indexOfTopLevelItem(item), item.text(0))

    def _rename_clicked(self) -> None:
        chosen = self.selected()
        if chosen:
            self.list.editItem(self._row(chosen[0]), 0)

    def _style_chosen(self) -> None:
        choice = self.style_box.currentData()
        if choice == _BLANK:
            self.set_blank()
        elif choice != _OWN:
            self.set_style(None if choice == _MAIN else choice)

    def _density_chosen(self, percent: int) -> None:
        if not self._filling:
            self.set_density(percent / 100)

    def _how(self, group: PartGroup) -> str:
        """Say how a group is drawn, for the list."""
        if group.blank:
            return tr("blank paper")
        if group.style is None:
            text = tr("main style")
        elif isinstance(group.style, str):
            text = _style_text(group.style)
        else:
            text = _style_text(group.style.pfm_type)
        return text if group.density >= 1 else f"{text}, {group.density:.0%}"

    def _refresh(self, select: Sequence[int] = ()) -> None:
        """Show the groups again, with these selected."""
        self._filling = True
        while self.list.topLevelItemCount() > len(self.groups):
            self.list.takeTopLevelItem(self.list.topLevelItemCount() - 1)
        for index, group in enumerate(self.groups):
            item = self.list.topLevelItem(index)
            if item is None:
                item = QTreeWidgetItem(self.list)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
            swatch = QPixmap(14, 14)
            swatch.fill(QColor("gray"))  # a border, so that blank paper shows as a square
            painter = QPainter(swatch)
            inside = QColor("white") if group.blank else QColor(*_tint(group))
            painter.fillRect(1, 1, 12, 12, inside)
            painter.end()
            item.setIcon(0, swatch)
            item.setText(0, group.name)
            item.setText(1, self._how(group))
        self._filling = False
        self.select(select)

    def _show_choice(self) -> None:
        """Show the selected groups' treatment and update the buttons."""
        chosen = [self.groups[index] for index in self.selected()]
        busy = self._busy()
        self._filling = True
        own = self.style_box.findData(_OWN)
        if own >= 0:
            self.style_box.removeItem(own)
        looks = {
            _BLANK if group.blank
            else _MAIN if group.style is None
            else group.style if isinstance(group.style, str)
            else _OWN
            for group in chosen
        }  # fmt: skip
        if looks == {_OWN}:
            styles = {self._style_name(group.style) for group in chosen}
            text = _style_text(styles.pop()) if len(styles) == 1 else tr("several styles")
            self.style_box.addItem(tr("{name} (own settings)", name=text), _OWN)
        self.style_box.setCurrentIndex(
            self.style_box.findData(looks.pop()) if len(looks) == 1 else -1
        )
        self.density_box.setValue(round(100 * min((g.density for g in chosen), default=1.0)))
        self._filling = False
        self.style_box.setEnabled(bool(chosen) and not busy)
        self.density_box.setEnabled(any(map(self._takes_density, chosen)) and not busy)
        self.merge_button.setEnabled(len(chosen) > 1 and not busy)
        self.split_button.setEnabled(any(len(g.numbers) > 1 for g in chosen) and not busy)
        self.rename_button.setEnabled(len(chosen) == 1 and not busy)
        self.undo_button.setEnabled(bool(self._undo) and not busy)
        self.redo_button.setEnabled(bool(self._redo) and not busy)
        self.list.setEnabled(not busy)
        self.method_box.setEnabled(not busy)
        self.suggest_button.setEnabled(not busy)
        self.apply_button.setEnabled(self.ready() and not busy)
        if not busy:
            self.status.setText(self._hint(len(chosen)))

    def _hint(self, chosen: int) -> str:
        """Say what to do next."""
        if not self.groups:
            return tr("Press Suggest parts to split the photo.")
        if not chosen:
            return tr("Click the parts that belong together, on the photo or in the list.")
        if chosen > 1:
            return tr("Merge them, or choose how to draw them.")
        return tr("Choose how to draw it, or click more parts to merge.")

    def _draw_overlay(self) -> None:
        """Tint the groups; the selected ones stand out, blank ones look like paper."""
        if self.parts is None:
            self.overlay.setPixmap(QPixmap())
            return
        if self._small_parts is None:
            small = Image.fromarray(self.parts).resize(self._small_size, Image.Resampling.NEAREST)
            self._small_parts = np.asarray(small, dtype=np.int32)
        chosen = set(self.selected())
        size = int(self.parts.max()) + 1
        colours = np.zeros((size, 4), dtype=np.uint8)
        owner = np.zeros(size, dtype=np.int32)
        for index, group in enumerate(self.groups):
            tint = (255, 255, 255) if group.blank else _tint(group)
            strength = 170 if index in chosen else 215 if group.blank else 70
            for number in group.numbers:
                colours[number] = (*tint, strength)
                owner[number] = index
        picture = colours[self._small_parts]
        shown = owner[self._small_parts]
        edge = np.zeros(shown.shape, dtype=bool)
        edge[:, 1:] |= shown[:, 1:] != shown[:, :-1]
        edge[1:, :] |= shown[1:, :] != shown[:-1, :]
        edge[:-1, :] |= edge[1:, :]
        edge[:, :-1] |= edge[:, 1:]
        picture[edge] = (20, 20, 20, 255)
        self.overlay.setPixmap(QPixmap.fromImage(pil_to_qimage(Image.fromarray(picture))))

    # -- suggesting --------------------------------------------------------------------

    def _part_name(self) -> str:
        return tr("part {number}")

    def _busy(self) -> bool:
        return self.task is not None and self.task.running

    def start(self) -> None:
        """Suggest parts at once if there are none and nothing has to be downloaded."""
        if self.groups or (self.method_box.currentData() == "objects" and missing_models(_MODELS)):
            return
        self.suggest()

    def suggest(self) -> BackgroundTask | None:
        """Find the parts in the background; they replace the groups (undoable)."""
        if self._busy():
            return None
        method = cast("Method", self.method_box.currentData())
        needs = method == "objects" and find_spec("onnxruntime") is not None
        missing = missing_models(_MODELS) if needs else []
        if missing and (self.ask_download is None or not self.ask_download(missing)):
            self.status.setText(
                tr("Finding objects needs a model that is not downloaded; try areas of one colour.")
            )
            return None
        image = self.image

        def work(control: TaskControl) -> NDArray[np.int32]:
            if missing:
                download_models(missing, control.download_progress)
            text = tr("Looking for parts...")
            control.progress(text)
            return suggest_parts(
                image,
                method=method,
                download=False,
                on_point=lambda done, total: control.progress(text, done, total),
            )

        task = BackgroundTask(work, "parts", self)
        self.task = task
        task.progressed.connect(self._progress)
        task.finished.connect(self._suggested)
        task.failed.connect(lambda error: self._ended(tr("No parts found: {error}", error=error)))
        task.cancelled.connect(lambda: self._ended(tr("Stopped.")))
        self.progress.setRange(0, 0)
        self.progress.show()
        self.stop_button.show()
        task.start()
        self._show_choice()
        return task

    def _progress(self, text: str, done: int, total: int) -> None:
        self.status.setText(text)
        self.progress.setRange(0, total)
        self.progress.setValue(done)

    def _suggested(self, parts: NDArray[np.int32]) -> None:
        self._undo.append((self.parts, self.groups))
        self._redo.clear()
        self._take((parts, tuple(groups_of_parts(parts, self._part_name()))))
        self._ended("")

    def _ended(self, message: str) -> None:
        self.progress.hide()
        self.stop_button.hide()
        self._show_choice()
        if message:
            self.status.setText(message)

    def _stop(self) -> None:
        if self.task is not None:
            self.task.cancel()

    def done(self, result: int) -> None:
        """Close; a running search is stopped."""
        self._stop()
        super().done(result)


__all__ = ["PartsDialog", "style_names"]
