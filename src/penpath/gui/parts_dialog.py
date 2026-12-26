"""Draw parts of the photo their own way (#469): suggest, group, choose.

The photo is split into parts, by what MobileSAM sees as one thing or by
colour. A click on the photo selects a part; *Merge* joins the selected parts
into a group, which can be named and drawn in a style of its own, with fewer
lines, or left as paper. A brush, a rectangle, or an object found by a click or
a box makes a part by hand, adds to one or erases from it, so suggestions can be
put right; a new suggestion keeps the parts made by hand. Apply makes one drawing step
(:mod:`penpath.core.session.parts`); on a step made here the window opens with
its groups. Changes have their own undo (Ctrl+Z, Ctrl+Shift+Z).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from colorsys import hsv_to_rgb
from dataclasses import replace
from importlib.util import find_spec
from typing import Any, Literal, cast

import numpy as np
from numpy.typing import NDArray
from PIL import Image
from PySide6.QtCore import QItemSelectionModel, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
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
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from penpath.core.convert import takes_density
from penpath.core.drawing.registry import list_pfms
from penpath.core.image.depth_model import ModelFile
from penpath.core.image.parts import Method, suggest_parts
from penpath.core.models import Pen, PFMSettingsUnion
from penpath.core.resolve import resolve_pen
from penpath.core.session.image_steps import (
    cutout_mask,
    cutout_params,
    download_models,
    missing_models,
)
from penpath.core.session.part_advice import suggest_groups, suggest_styles
from penpath.core.session.parts import (
    PartGroup,
    add_region,
    erase_region,
    keep_own,
    merge_groups,
    split_groups,
)
from penpath.gui.canvas import pil_to_qimage
from penpath.gui.inspector import PenList
from penpath.gui.language import mark, say, tr
from penpath.gui.mask_editor import MarkView, paint_marks
from penpath.gui.tasks import BackgroundTask, TaskControl
from penpath.presets.pens import list_pens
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

Tool = Literal["select", "brush", "rect", "object", "box"]
TOOLS: tuple[tuple[Tool, str, str], ...] = (
    ("select", mark("Select"), mark("Click parts to select them")),
    ("brush", mark("Brush"), mark("Paint over the photo")),
    ("rect", mark("Rectangle"), mark("Drag a rectangle")),
    ("object", mark("Object"), mark("Click an object; a model finds its outline")),
    ("box", mark("Box"), mark("Drag a box round an object; a model finds its outline")),
)
Target = Literal["new", "add", "erase"]
TARGETS: tuple[tuple[Target, str, str], ...] = (
    ("new", mark("New part"), mark("What you mark becomes a part of its own")),
    ("add", mark("Add"), mark("What you mark joins the selected part")),
    (
        "erase",
        mark("Take away"),
        mark("What you mark leaves the selected part and joins the one next to it"),
    ),
)
_MARKING = QColor(255, 40, 40, 140)
_UNDO_BYTES = 500_000_000
"""Undo keeps at most this much of part numbers (a 12-megapixel photo: 10 corrections)."""

State = tuple[NDArray[np.int32] | None, tuple[PartGroup, ...]]


def style_names() -> list[str]:
    """Every style, each followed by its presets (``hatch``, ``hatch:fine``...)."""
    return [name for style in list_pfms() for name in (style, *list_pfm_preset_ids_for_pfm(style))]


def _style_text(name: str) -> str:
    return name.replace("_", " ").replace(":", " · ")


def _pen_text(pen: Pen) -> str:
    return f"{pen.name.replace('_', ' ')}, {pen.width_mm:g} mm"


def _pen_icon(pen: Pen) -> QIcon:
    swatch = QPixmap(14, 14)
    swatch.fill(QColor(pen.color))
    return QIcon(swatch)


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
    main_pen : Pen | None, optional
        The step's own pen, to name it.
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
        main_pen: Pen | None = None,
        saved: tuple[NDArray[np.int32], Sequence[PartGroup]] | None = None,
        ask_download: Callable[[list[ModelFile]], bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Parts of the photo"))
        self.image = image
        self.main_style = main_style
        self.main_pen = main_pen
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
        self.view.pressed.connect(self._pressed)
        self.view.moved.connect(self._moved)
        self.view.released.connect(self._released)
        self._drag: list[tuple[int, int]] = []
        """The brush stroke, or the corner a rectangle or box started at, while dragging."""
        self._marking = self.scene.addPath(QPainterPath())
        self._marking.setZValue(1)

        panel = QWidget()
        panel.setMinimumWidth(340)
        side = QVBoxLayout(panel)
        side.setContentsMargins(0, 0, 0, 0)
        side.addLayout(self._suggest_row())
        side.addLayout(self._advice_row())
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
        side.addLayout(self._tool_rows())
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

    def _advice_row(self) -> QHBoxLayout:
        self.group_button = QPushButton(tr("Group alike"))
        self.group_button.setToolTip(
            tr("Join parts of like colour and texture; not those you made or gave a style")
        )
        self.group_button.clicked.connect(self.group_alike)
        self.styles_button = QPushButton(tr("Suggest styles"))
        self.styles_button.setToolTip(
            tr("Leave calm backgrounds as paper and choose a style for each texture")
        )
        self.styles_button.clicked.connect(self.suggest_styles)
        row = QHBoxLayout()
        row.addWidget(self.group_button)
        row.addWidget(self.styles_button)
        return row

    def _tool_rows(self) -> QGridLayout:
        grid = QGridLayout()
        self.tool_buttons = self._choices(TOOLS)
        self.tool_buttons.buttonClicked.connect(lambda _button: self._tool_chosen())
        self.target_buttons = self._choices(TARGETS)
        self.target_buttons.buttonClicked.connect(lambda _button: self._show_choice())
        self.brush_box = QSpinBox()
        self.brush_box.setRange(2, 1000)
        self.brush_box.setValue(max(8, round(max(self.image.size) * 0.03)))
        self.brush_box.setSuffix(" px")
        self.brush_box.setToolTip(tr("Width of the brush"))
        tools, targets = QHBoxLayout(), QHBoxLayout()
        for row, group in ((tools, self.tool_buttons), (targets, self.target_buttons)):
            for button in group.buttons():
                row.addWidget(button)
        targets.addWidget(self.brush_box)
        tools.addStretch(1)
        targets.addStretch(1)
        grid.addLayout(tools, 0, 0)
        grid.addLayout(targets, 1, 0)
        return grid

    def _choices(self, choices: Sequence[tuple[str, str, str]]) -> QButtonGroup:
        """Buttons of which one is pressed; each has its ``name`` as a property."""
        group = QButtonGroup(self)
        for name, text, tip in choices:
            button = QToolButton()
            button.setText(say(text))
            button.setToolTip(say(tip))
            button.setCheckable(True)
            button.setProperty("name", name)
            button.setChecked(not group.buttons())
            group.addButton(button)
        return group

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
        self.pen_box = QComboBox()
        self.pen_box.setToolTip(tr("Parts with the same pen are drawn together, in one pen change"))
        self.pen_box.activated.connect(lambda index: self.set_pen(self._pens[index]))
        self._pens: list[Pen | None] = []
        """The pens in ``pen_box``; ``None`` is the main pen."""
        self.pen_list = PenList()
        self.pen_list.changed.connect(lambda pens: self.set_pen(Pen.model_validate(pens[0])))
        form = QFormLayout()
        form.addRow(tr("Draw as"), self.style_box)
        form.addRow(tr("Lines"), self.density_box)
        form.addRow(tr("Pen"), self.pen_box)
        form.addRow("", self.pen_list)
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

    # -- marking by hand ---------------------------------------------------------------

    @property
    def tool(self) -> Tool:
        """What a click or drag on the photo does."""
        return cast("Tool", self._checked(self.tool_buttons))

    def set_tool(self, tool: Tool) -> None:
        """Choose what a click or drag on the photo does."""
        self._check(self.tool_buttons, tool)
        self._tool_chosen()

    @property
    def target(self) -> Target:
        """What becomes of the area marked."""
        return cast("Target", self._checked(self.target_buttons))

    def set_target(self, target: Target) -> None:
        """Choose what becomes of the area marked."""
        self._check(self.target_buttons, target)
        self._show_choice()

    @staticmethod
    def _checked(group: QButtonGroup) -> str:
        return next(str(b.property("name")) for b in group.buttons() if b.isChecked())

    @staticmethod
    def _check(group: QButtonGroup, name: str) -> None:
        next(b for b in group.buttons() if b.property("name") == name).setChecked(True)

    def _tool_chosen(self) -> None:
        selecting = self.tool == "select"
        self.view.setCursor(Qt.CursorShape.ArrowCursor if selecting else Qt.CursorShape.CrossCursor)
        self._show_choice()

    def _can_mark(self) -> bool:
        """Whether there is one part to add to or erase from, when that is asked."""
        return self.target == "new" or len(self.selected()) == 1

    def _pressed(self, point: QPointF) -> None:
        if self.tool == "select":
            self.click(point)
        elif not self._busy() and self._can_mark():
            spot = self._inside(point)
            if self.tool == "object":
                self.find_object(points=[spot])
            else:
                self._drag = [spot]
                self._draw_marking(spot)

    def _moved(self, point: QPointF) -> None:
        if self._drag:
            spot = self._inside(point)
            if self.tool == "brush":
                self._drag.append(spot)
            self._draw_marking(spot)

    def _released(self, point: QPointF) -> None:
        if not self._drag:
            return
        drag, self._drag = self._drag, []
        self._marking.setPath(QPainterPath())
        if self.tool == "brush":
            self.mark_region({"kind": "brush", "size": self.brush_box.value(), "points": drag})
            return
        (x0, y0), (x1, y1) = drag[0], self._inside(point)
        box = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        if box[2] - box[0] < 2 or box[3] - box[1] < 2:
            return
        if self.tool == "rect":
            self.mark_region({"kind": "rect", "box": box})
        elif self.tool == "box":
            self.find_object(box=box)

    def _inside(self, point: QPointF) -> tuple[int, int]:
        return (
            min(max(round(point.x()), 0), self.image.width - 1),
            min(max(round(point.y()), 0), self.image.height - 1),
        )

    def _draw_marking(self, spot: tuple[int, int]) -> None:
        """Show the stroke or frame being dragged."""
        path = QPainterPath(QPointF(*self._drag[0]))
        if self.tool == "brush":
            path.lineTo(self._drag[0][0] + 0.1, self._drag[0][1])  # a dot for a click
            for x, y in self._drag[1:]:
                path.lineTo(x, y)
            width, cap = self.brush_box.value(), Qt.PenCapStyle.RoundCap
        else:
            path.addRect(QRectF(QPointF(*self._drag[0]), QPointF(*spot)).normalized())
            width, cap = max(1, max(self.image.size) // 300), Qt.PenCapStyle.SquareCap
        pen = QPen(_MARKING, width, Qt.PenStyle.SolidLine, cap, Qt.PenJoinStyle.RoundJoin)
        self._marking.setPen(pen)
        self._marking.setPath(path)

    def mark_region(self, drawn: dict[str, Any]) -> None:
        """Use a brush stroke or rectangle (:func:`~penpath.gui.mask_editor.paint_marks`)."""
        self.use_region(np.asarray(paint_marks([drawn], self.image.size)) >= 128)

    def use_region(self, region: NDArray[np.bool_]) -> None:
        """Make an area a new part, add it to the selected part, or take it away from it."""
        if not region.any() or not self._can_mark():
            return
        parts, groups = self.parts, list(self.groups)
        if parts is None:
            parts = np.ones((self.image.height, self.image.width), dtype=np.int32)
            groups = [PartGroup(tr("the rest"), frozenset({1}))]
        chosen = self.selected()
        if self.target == "erase":
            numbers = groups[chosen[0]].numbers
            parts, groups = erase_region(parts, groups, region, chosen[0], tr("the rest"))
            select = [i for i, group in enumerate(groups) if group.numbers <= numbers]
        else:
            into = chosen[0] if self.target == "add" else None
            parts, groups, place = add_region(parts, groups, region, into, tr("region {number}"))
            select = [place]
        self._remember()
        self._take((parts, tuple(groups)), select)
        if self.target == "new":
            self.set_target("add")  # the next stroke goes on with the same part

    def find_object(
        self,
        points: Sequence[tuple[int, int]] = (),
        box: tuple[int, int, int, int] | None = None,
    ) -> BackgroundTask | None:
        """Find the object at a point or in a box in the background, and use its area."""
        missing = missing_models(_MODELS) if find_spec("onnxruntime") is not None else []
        if self._refused(missing):
            return None
        params = cutout_params(points=points, box=box)
        image = self.image

        def work(control: TaskControl) -> NDArray[np.bool_]:
            if missing:
                download_models(missing, control.download_progress)
            control.progress(tr("Looking for the object..."))
            return np.asarray(cutout_mask(image, params, download=False) >= 0.5)

        def use(region: NDArray[np.bool_]) -> None:
            self.use_region(region)
            self._ended("" if region.any() else tr("No object found there."))

        return self._run(work, use)

    def _change(self, groups: Sequence[PartGroup], select: Sequence[int]) -> None:
        """Take over new groups as one undoable change."""
        if tuple(groups) != self.groups:
            self._remember()
            self.groups = tuple(groups)
        self._refresh(select)

    def _remember(self) -> None:
        """Keep the state for undo, and forget the oldest ones that take too much memory."""
        self._undo.append((self.parts, self.groups))
        self._redo.clear()
        while len(self._undo) > 1:
            kept = {id(parts): parts.nbytes for parts, _groups in self._undo if parts is not None}
            if sum(kept.values()) <= _UNDO_BYTES:
                break
            del self._undo[0]

    def group_alike(self) -> None:
        """Join the parts that look alike."""
        if self.parts is not None:
            before = len(self.groups)
            self._advised(suggest_groups(self.image, self.parts, self.groups))
            if len(self.groups) < before:
                self.status.setText(
                    tr("{before} parts are now {after}.", before=before, after=len(self.groups))
                )

    def suggest_styles(self) -> None:
        """Choose how to draw the parts that have no style yet."""
        if self.parts is not None:
            self._advised(suggest_styles(self.image, self.parts, self.groups, self.main_style))

    def _advised(self, groups: list[PartGroup]) -> None:
        """Take over a suggestion, or say that there is none."""
        same = tuple(groups) == self.groups
        self._change(groups, self.selected() if same else [])
        if same:
            self.status.setText(tr("Nothing more to suggest."))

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

    def set_pen(self, pen: Pen | None) -> None:
        """Draw the selected groups with this pen; ``None`` is the main one."""
        chosen = self.selected()
        self._change(
            [
                replace(group, pen=pen) if index in chosen and not group.blank else group
                for index, group in enumerate(self.groups)
            ],
            chosen,
        )

    def _treat(self, *, blank: bool, style: str | None) -> None:
        chosen = self.selected()
        groups = list(self.groups)
        for index in chosen:
            pen = None if blank else groups[index].pen
            group = replace(groups[index], blank=blank, style=style, pen=pen)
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

    def _take(self, state: State, select: Sequence[int] = ()) -> None:
        self.parts, self.groups = state
        self._small_parts = None
        self._refresh(select)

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
        if group.density < 1:
            text = f"{text}, {group.density:.0%}"
        return text if group.pen is None else f"{text}, {group.pen.name}"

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
            item.setIcon(1, QIcon() if group.pen is None else _pen_icon(group.pen))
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
        self._show_pens([group for group in chosen if not group.blank], busy)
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
        for advice in (self.group_button, self.styles_button):
            advice.setEnabled(self.parts is not None and not busy)
        for button in (*self.tool_buttons.buttons(), *self.target_buttons.buttons()):
            button.setEnabled(not busy)
        for button in self.target_buttons.buttons():
            button.setVisible(self.tool != "select")
        self.brush_box.setVisible(self.tool == "brush")
        self.apply_button.setEnabled(self.ready() and not busy)
        if not busy:
            self.status.setText(self._hint(len(chosen)))

    def _show_pens(self, chosen: Sequence[PartGroup], busy: bool) -> None:
        """Offer the main pen, the pens other parts have and the presets; show the one chosen."""
        self._pens = [None]
        for pen in (*(group.pen for group in self.groups), *map(resolve_pen, list_pens())):
            if pen not in self._pens:
                self._pens.append(pen)
        self.pen_box.clear()
        for pen in self._pens:
            if pen is None:
                main = self.main_pen
                self.pen_box.addItem(
                    tr("main pen")
                    if main is None
                    else tr("main pen ({name})", name=_pen_text(main))
                )
            else:
                self.pen_box.addItem(_pen_icon(pen), _pen_text(pen))
        same = bool(chosen) and all(group.pen == chosen[0].pen for group in chosen)
        self.pen_box.setCurrentIndex(self._pens.index(chosen[0].pen) if same else -1)
        self.pen_box.setEnabled(bool(chosen) and not busy)
        own = chosen[0].pen if same else None
        shown = [] if own is None else [own.model_dump(mode="json")]
        if self.pen_list.pens != shown:  # not while typing in it
            self.pen_list.set_pens(shown)
        self.pen_list.setVisible(own is not None)
        self.pen_list.setEnabled(not busy)

    def _hint(self, chosen: int) -> str:
        """Say what to do next."""
        if self.tool != "select":
            if not self._can_mark():
                return tr("Select one part in the list first, to change it.")
            return {
                "brush": tr("Paint over the photo."),
                "rect": tr("Drag a rectangle over the photo."),
                "object": tr("Click an object on the photo."),
                "box": tr("Drag a box round an object."),
            }[self.tool]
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
        """Find the parts in the background; they replace the suggested ones (undoable)."""
        if self._busy():
            return None
        method = cast("Method", self.method_box.currentData())
        needs = method == "objects" and find_spec("onnxruntime") is not None
        missing = missing_models(_MODELS) if needs else []
        if self._refused(missing):
            return None
        image, parts, groups = self.image, self.parts, self.groups
        own = [
            np.isin(parts, list(group.numbers))
            for group in groups
            if group.own and parts is not None
        ]

        def work(control: TaskControl) -> NDArray[np.int32]:
            if missing:
                download_models(missing, control.download_progress)
            text = tr("Looking for parts...")
            control.progress(text)
            return suggest_parts(
                image,
                method=method,
                own=own,
                download=False,
                on_point=lambda done, total: control.progress(text, done, total),
            )

        return self._run(work, self._suggested)

    def _refused(self, missing: list[ModelFile]) -> bool:
        """Ask to download missing models; say so when the answer is no."""
        if not missing or (self.ask_download is not None and self.ask_download(missing)):
            return False
        self.status.setText(
            tr("Finding objects needs a model that is not downloaded; try areas of one colour.")
        )
        return True

    def _run(
        self, work: Callable[[TaskControl], object], done: Callable[[Any], None]
    ) -> BackgroundTask:
        """Run the model in the background; ``done`` gets what it found."""
        task = BackgroundTask(work, "parts", self)
        self.task = task
        task.progressed.connect(self._progress)
        task.finished.connect(done)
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
        self._remember()
        groups = keep_own(self.groups, parts, self._part_name())
        self._take((parts, tuple(groups)))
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
