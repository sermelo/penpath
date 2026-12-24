"""The Inspector dock: forms for the active step's settings, edited as a draft.

Edits never change the session directly. They collect in a draft (dotted keys
of the project dump, as :func:`penpath.core.session.with_values` takes them);
after a short pause the window computes a low-resolution preview of the draft,
and **Apply** records it as one child step of the active node. Tabs: Image
(filter chain, image steps, image options), Style (PFM, preset, settings),
Pens, Page and Text. A search box filters the fields of every tab.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import replace
from functools import cache, partial
from itertools import starmap
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError
from PySide6.QtCore import QPointF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from shapely import LineString

from penpath.core.drawing.registry import get_pfm, list_pfms
from penpath.core.frame import frame_styles, place_frame
from penpath.core.image.pipeline import list_filters
from penpath.core.models import Frame, ImageRef, Paper, Pen, Project, TextItem
from penpath.core.session import FRAME_KEY, PFM_KEY, Node, VariantError, with_values
from penpath.core.text import text_strokes
from penpath.gui.fields import (
    FieldSpec,
    frame_spec,
    get_key,
    model_specs,
    same_value,
    step_kind,
    style_spec,
)
from penpath.gui.form import ChoiceEditor, ColourEditor, FieldEditor, Form, set_error
from penpath.gui.help_panel import HelpButton, HelpPanel
from penpath.gui.help_text import filter_help, term
from penpath.gui.history import kind_word
from penpath.gui.language import mark, say, tr, trn
from penpath.gui.theme import LIGHT, SPACING_MD, SPACING_SM, SPACING_XS, Palette, icon
from penpath.presets.palettes import get_palette, list_palettes
from penpath.presets.papers import get_paper, list_papers
from penpath.presets.pfms import list_pfm_preset_ids_for_pfm

DRAFT_DELAY_MS = 400
"""Pause after the last edit before the draft preview is asked for."""

IMAGE_BASIC = (
    "remove_background",
    "upscale",
    "auto_equalize",
    "saturation",
    "max_coverage",
    "background",
)
"""Image options shown unfolded; the rest are under Advanced."""
STYLE_BASIC = 6
"""A style's first settings shown unfolded."""
TEXT_BASIC = ("text", "font", "size_mm", "at")

ANCHORS = tuple(
    f"{h},{v}" for v in ("top", "middle", "bottom") for h in ("left", "center", "right")
)
FRAME_BASIC = ("lines", "gap_mm", "size_mm", "pen")
FRAME_SAMPLE_PX = (30, 38)
"""Size of a frame style's sample in the drop-down."""
FONT_SAMPLE_PX = (52, 22)
"""Size of a font's sample in the drop-down."""
FONTS_DIR = Path(__file__).resolve().parent.parent / "presets" / "fonts"
SINGLE_PEN = mark("single pen")
PALETTE_KEY = "palette"
"""Not a project key: choosing a palette sets ``pens`` and remembers the palette's name."""
BACKGROUND_KEY = "image.background"
"""Paper masking: choosing a palette turns it on (one pen: off), as ``penpath convert`` does."""


def hershey_fonts() -> tuple[str, ...]:
    """Names of the bundled text fonts."""
    return tuple(sorted(p.name.removesuffix(".json.gz") for p in FONTS_DIR.glob("*.json.gz")))


@cache
def frame_sample(style: str, colour: str) -> QIcon:
    """Return a picture of a frame style on a small page."""
    width, height = FRAME_SAMPLE_PX
    page = Paper(name="sample", width_mm=width, height_mm=height, margin_mm=1.5)
    size = {"band": 4.0, "corners": 5.0, "sketch": 2.5}.get(style, 6.0)
    frame = Frame.model_validate(
        {"style": style, "size_mm": size, "gap_mm": 2.0, "padding_mm": 0.0, "around": "page"}
    )
    return _line_icon(FRAME_SAMPLE_PX, colour, place_frame(frame, page).strokes_mm)


def _line_icon(size: tuple[int, int], colour: str, strokes: Sequence[LineString]) -> QIcon:
    """Return a small line drawing as an icon."""
    pixmap = QPixmap(size[0] * 2, size[1] * 2)  # twice the size, for HiDPI screens
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(colour), 1))
    for line in strokes:
        painter.drawPolyline(list(starmap(QPointF, line.coords)))
    painter.end()
    return QIcon(pixmap)


@cache
def font_sample(font: str, colour: str) -> QIcon:
    """Return a picture of ``Abc`` in a text font."""
    width, height = FONT_SAMPLE_PX
    strokes = text_strokes("Abc", font=font, size_mm=height * 0.95)
    reach = max((abs(x) for line in strokes for x, _ in line.coords), default=1.0)
    scale = min(1.0, (width / 2 - 1) / reach)
    placed = [
        LineString([(width / 2 + x * scale, height / 2 + y * scale) for x, y in line.coords])
        for line in strokes
    ]
    return _line_icon(FONT_SAMPLE_PX, colour, placed)


def _section(title: str) -> tuple[QFrame, QVBoxLayout]:
    """Return a card with a heading (the design system's settings section)."""
    card = QFrame()
    card.setProperty("class", "card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(SPACING_MD, SPACING_MD, SPACING_MD, SPACING_MD)
    layout.setSpacing(SPACING_SM)
    heading = QLabel(title)
    heading.setProperty("class", "headline-sm")
    layout.addWidget(heading)
    return card, layout


def _page(*cards: QWidget) -> QScrollArea:
    """Return a scrolling tab page of cards."""
    page = QWidget()
    page.setObjectName("scrollPage")
    layout = QVBoxLayout(page)
    layout.setContentsMargins(SPACING_SM, SPACING_SM, SPACING_SM, SPACING_SM)
    layout.setSpacing(SPACING_MD)
    for card in cards:
        layout.addWidget(card)
    layout.addStretch()
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(page)
    area.viewport().setAutoFillBackground(False)
    return area


def _icon_button(name: str, tip: str, palette: Palette) -> QToolButton:
    button = QToolButton()
    button.setIcon(icon(name, palette))
    button.setToolTip(tip)
    return button


# -- filter chain -----------------------------------------------------------------------


def format_kwargs(kwargs: Mapping[str, object]) -> str:
    """Show a filter's arguments as ``key=value, key=value``."""
    return ", ".join(
        f"{k}={yaml.safe_dump(v, default_flow_style=True).strip()}" for k, v in kwargs.items()
    ).replace("\n...", "")


def _top_level_parts(text: str) -> list[str]:
    """Split on commas outside brackets and quotes (``b=[1, 2]`` stays whole)."""
    parts: list[str] = []
    depth = 0
    quote = ""
    current: list[str] = []
    for char in text:
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char in "[{(":
            depth += 1
        elif char in "]})":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(char)
    parts.append("".join(current))
    return parts


def parse_kwargs(text: str) -> dict[str, object]:
    """Parse ``key=value, key=value`` (values in YAML).

    Raises
    ------
    ValueError
        For a part without ``=`` or a value that is not valid YAML.
    """
    result: dict[str, object] = {}
    for part in (p.strip() for p in _top_level_parts(text)):
        if not part:
            continue
        key, separator, value = part.partition("=")
        if not separator or not key.strip():
            raise ValueError(tr("{part!r}: write key=value", part=part))
        try:
            result[key.strip()] = yaml.safe_load(value) if value.strip() else ""
        except yaml.YAMLError as error:
            raise ValueError(f"{part!r}: {error}") from None
    return result


class FilterChain(QWidget):
    """The image's filter steps as an ordered list: add, reorder, on/off, arguments, delete.

    Signals
    -------
    changed(object)
        The new ``image.filters`` value (``{"steps": [...]}``).
    """

    changed = Signal(object)

    def __init__(self, parent: QWidget | None = None, palette: Palette = LIGHT) -> None:
        super().__init__(parent)
        self.list = QListWidget()
        self.list.setMinimumHeight(120)
        self.list.itemChanged.connect(self._toggled)
        self.list.currentRowChanged.connect(self._selected)
        self.args = QLineEdit()
        self.args.setPlaceholderText(tr("values, for example strength=0.5 (see ?)"))
        self.args.editingFinished.connect(self._args_edited)
        self.panel = HelpPanel("")
        self.help = HelpButton("filter", self.panel, self, palette)
        self.add_menu = QMenu(self)
        self.add_menu.setToolTipsVisible(True)
        for name in list_filters():
            action = self.add_menu.addAction(name, partial(self.add, name))
            action.setToolTip(filter_help(name).short)
        self.add_button = _icon_button("add", tr("Add a filter at the end"), palette)
        self.add_button.setText(tr("Add"))
        self.add_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.add_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.add_button.setMenu(self.add_menu)
        self.up = _icon_button("chevron-up", tr("Move up (runs earlier)"), palette)
        self.down = _icon_button("chevron-down", tr("Move down (runs later)"), palette)
        self.remove = _icon_button("delete", tr("Remove the filter"), palette)
        self.up.clicked.connect(lambda: self.move_step(-1))
        self.down.clicked.connect(lambda: self.move_step(1))
        self.remove.clicked.connect(self.delete)
        buttons = QHBoxLayout()
        buttons.setSpacing(SPACING_XS)
        buttons.addWidget(self.add_button)
        buttons.addStretch()
        for button in (self.up, self.down, self.remove):
            buttons.addWidget(button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING_SM)
        layout.addWidget(self.list)
        values = QHBoxLayout()
        values.addWidget(self.args, 1)
        values.addWidget(self.help)
        layout.addLayout(values)
        layout.addWidget(self.panel)
        layout.addLayout(buttons)
        self.steps: list[dict[str, Any]] = []
        self._explain("")
        self._update_buttons()

    def set_steps(self, steps: Sequence[Mapping[str, Any]]) -> None:
        """Show steps (``name``, ``kwargs``, ``enabled``) without emitting ``changed``."""
        self.steps = [copy.deepcopy(dict(s)) for s in steps]
        row = self.list.currentRow()
        self._fill(row)

    def _fill(self, row: int) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for step in self.steps:
            text = step["name"]
            if step.get("kwargs"):
                text += f"  ({format_kwargs(step['kwargs'])})"
            item = QListWidgetItem(text)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if step.get("enabled", True) else Qt.CheckState.Unchecked
            )
            self.list.addItem(item)
        self.list.blockSignals(False)
        self.list.setCurrentRow(min(row, len(self.steps) - 1))
        self._selected(self.list.currentRow())

    def _emit(self, row: int | None = None) -> None:
        self._fill(self.list.currentRow() if row is None else row)
        self.changed.emit({"steps": copy.deepcopy(self.steps)})

    def add(self, name: str) -> None:
        """Add a filter at the end with its default arguments."""
        self.steps.append({"name": name, "kwargs": {}, "enabled": True})
        self._emit(len(self.steps) - 1)

    def move_step(self, offset: int) -> None:
        """Move the selected filter up (-1) or down (+1)."""
        row = self.list.currentRow()
        target = row + offset
        if 0 <= row < len(self.steps) and 0 <= target < len(self.steps):
            self.steps[row], self.steps[target] = self.steps[target], self.steps[row]
            self._emit(target)

    def delete(self) -> None:
        """Remove the selected filter."""
        row = self.list.currentRow()
        if 0 <= row < len(self.steps):
            del self.steps[row]
            self._emit(max(0, row - 1))

    def set_enabled(self, row: int, enabled: bool) -> None:
        """Turn a filter on or off."""
        self.steps[row]["enabled"] = enabled
        self._emit(row)

    def set_arguments(self, row: int, text: str) -> None:
        """Set a filter's arguments from ``key=value, ...`` text.

        Raises
        ------
        ValueError
            If the text does not parse.
        """
        self.steps[row]["kwargs"] = parse_kwargs(text)
        self._emit(row)

    def _toggled(self, item: QListWidgetItem) -> None:
        row = self.list.row(item)
        self.set_enabled(row, item.checkState() == Qt.CheckState.Checked)

    def _selected(self, row: int) -> None:
        valid = 0 <= row < len(self.steps)
        self.args.setEnabled(valid)
        self.args.setText(format_kwargs(self.steps[row].get("kwargs", {})) if valid else "")
        set_error(self.args, False)
        self._explain(self.steps[row]["name"] if valid else "")
        self._update_buttons()

    def _explain(self, name: str) -> None:
        """Show what the selected filter does and the values it takes."""
        if not name:
            self.panel.say(
                tr("Filters change the photo before it is drawn, in the order of the list."),
                tr("Add one, then select it to read what it does."),
            )
            return
        text = filter_help(name)
        values = [f"{key} = {what}" for key, what in text.args.items()]
        note = (
            "\n".join([tr("Values you can type, separated by commas:"), *values]) if values else ""
        )
        self.panel.say(text.short, text.more, note=note)

    def _args_edited(self) -> None:
        row = self.list.currentRow()
        if not 0 <= row < len(self.steps):
            return
        if self.args.text() == format_kwargs(self.steps[row].get("kwargs", {})):
            return
        try:
            self.set_arguments(row, self.args.text())
        except ValueError as error:
            set_error(self.args, True)
            self.args.setToolTip(str(error))

    def _update_buttons(self) -> None:
        row = self.list.currentRow()
        self.up.setEnabled(row > 0)
        self.down.setEnabled(0 <= row < len(self.steps) - 1)
        self.remove.setEnabled(0 <= row < len(self.steps))


# -- pens -----------------------------------------------------------------------------------


class PenList(QWidget):
    """A palette's pens, one row each: colour, name and width.

    Signals
    -------
    changed(object)
        The new ``pens`` list (pen dumps).
    """

    changed = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(SPACING_SM)
        self.grid.setColumnStretch(1, 1)
        self.pens: list[dict[str, Any]] = []
        self._widgets: list[QWidget] = []

    def set_pens(self, pens: Sequence[Mapping[str, Any]]) -> None:
        """Show pens without emitting ``changed``."""
        self.pens = [dict(p) for p in pens]
        for widget in self._widgets:
            widget.deleteLater()
        self._widgets = []
        colour_spec = FieldSpec("color", tr("Colour"), "colour")
        for row, pen in enumerate(self.pens):
            colour = ColourEditor(colour_spec)
            colour.text.setVisible(False)
            colour.set_value(pen["color"])
            colour.valueChanged.connect(lambda v, i=row: self._set(i, "color", v))
            name = QLineEdit(pen["name"])
            name.editingFinished.connect(lambda i=row, w=name: self._set(i, "name", w.text()))
            width = QDoubleSpinBox()
            width.setRange(0.01, 10.0)
            width.setDecimals(2)
            width.setSingleStep(0.05)
            width.setSuffix(" mm")
            width.setKeyboardTracking(False)
            width.setValue(float(pen["width_mm"]))
            width.valueChanged.connect(lambda v, i=row: self._set(i, "width_mm", float(v)))
            for column, widget in enumerate((colour, name, width)):
                self.grid.addWidget(widget, row, column)
                self._widgets.append(widget)

    def _set(self, row: int, key: str, value: object) -> None:
        if self.pens[row].get(key) == value or (key == "name" and not value):
            return
        self.pens[row][key] = value
        self.changed.emit(copy.deepcopy(self.pens))


# -- text -----------------------------------------------------------------------------------


def text_specs(index: int) -> list[FieldSpec]:
    """Fields of one text item, with drop-downs for the font and the anchor."""
    specs = []
    for spec in model_specs(TextItem, f"text.{index}", basic=TEXT_BASIC):
        if spec.name == "font":
            specs.append(replace(spec, kind="choice", choices=hershey_fonts()))
        elif spec.name == "at":
            specs.append(replace(spec, kind="choice", choices=ANCHORS))
        else:
            specs.append(spec)
    return specs


class TextList(QWidget):
    """The texts written on the page, each a small form; add and remove.

    Signals
    -------
    changed(object)
        The new ``text`` list (text item dumps).
    """

    changed = Signal(object)

    def __init__(self, parent: QWidget | None = None, palette: Palette = LIGHT) -> None:
        super().__init__(parent)
        self._palette = palette
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.layout_.setSpacing(SPACING_MD)
        self.items: list[dict[str, Any]] = []
        self.forms: list[Form] = []
        self._holder = QWidget()
        self._holder_layout = QVBoxLayout(self._holder)
        self._holder_layout.setContentsMargins(0, 0, 0, 0)
        self._holder_layout.setSpacing(SPACING_MD)
        self.add_button = QPushButton(tr("Add text"))
        self.add_button.setIcon(icon("add", palette))
        self.add_button.clicked.connect(self.add)
        self.layout_.addWidget(self._holder)
        self.layout_.addWidget(self.add_button, 0, Qt.AlignmentFlag.AlignLeft)

    def set_items(self, items: Sequence[Mapping[str, Any]]) -> None:
        """Show text items without emitting ``changed``."""
        self.items = [dict(i) for i in items]
        for form in self.forms:
            card = form.parentWidget()
            if card is not None:
                card.deleteLater()
        self.forms = []
        for index, item in enumerate(self.items):
            card, layout = _section(tr("Text {index}", index=index + 1))
            form = Form(text_specs(index), palette=self._palette)
            form.set_values({f"text.{index}.{k}": v for k, v in item.items()})
            form.edited.connect(self._edited)
            self._show_fonts(form.rows[f"text.{index}.font"].editor)
            remove = QPushButton(tr("Remove"))
            remove.setProperty("class", "ghost")
            remove.setIcon(icon("delete", self._palette))
            remove.clicked.connect(lambda _=False, i=index: self.remove(i))
            layout.addWidget(form)
            layout.addWidget(remove, 0, Qt.AlignmentFlag.AlignRight)
            self._holder_layout.addWidget(card)
            self.forms.append(form)

    def _show_fonts(self, editor: FieldEditor) -> None:
        """Put a sample of each font beside its name in the drop-down."""
        if isinstance(editor, ChoiceEditor):
            editor.combo.setIconSize(QSize(*FONT_SAMPLE_PX))
            for row in range(editor.combo.count()):
                name = str(editor.combo.itemData(row))
                editor.combo.setItemIcon(row, font_sample(name, self._palette.on_surface))

    def add(self) -> None:
        """Add a text (bottom right, the default anchor)."""
        self.items.append(TextItem(text=tr("Text")).model_dump(mode="json"))
        self.set_items(self.items)
        self.changed.emit(copy.deepcopy(self.items))

    def remove(self, index: int) -> None:
        """Remove a text."""
        del self.items[index]
        self.set_items(self.items)
        self.changed.emit(copy.deepcopy(self.items))

    def update_item(self, index: int, values: Mapping[str, object]) -> None:
        """Change some settings of one text and show them in its form."""
        self.items[index].update(values)
        self.forms[index].set_values({f"text.{index}.{k}": v for k, v in values.items()})
        self.changed.emit(copy.deepcopy(self.items))

    def _edited(self, key: str, value: object) -> None:
        _, index, name = key.split(".", 2)
        self.items[int(index)][name] = value
        self.changed.emit(copy.deepcopy(self.items))

    def search(self, text: str) -> int:
        """Filter the rows of every text form."""
        return sum(form.search(text) for form in self.forms)


# -- the inspector ---------------------------------------------------------------------------


class Inspector(QWidget):
    """Tabs of forms for the active step, edited as a draft.

    Signals
    -------
    draftChanged(object)
        The draft project after the edits settled, or ``None`` when the draft
        was discarded, applied or became invalid.
    applyRequested()
        Apply was clicked: record :meth:`draft_project` as a child step.
    imageStepRequested(str, object)
        An image step button: its name (``upscale``, ``denoise``) and keyword
        arguments.
    textsShown()
        The texts to show on the drawing may have changed (:meth:`shown_texts`).
    editorRequested(str)
        An editor button: ``crop``, ``cutout``, ``erase`` or ``parts`` (the window opens it).
    """

    draftChanged = Signal(object)  # ruff: ignore[mixed-case-variable-in-class-scope] (Qt signal)
    applyRequested = Signal()  # ruff: ignore[mixed-case-variable-in-class-scope]
    imageStepRequested = Signal(str, object)  # ruff: ignore[mixed-case-variable-in-class-scope]
    editorRequested = Signal(str)  # ruff: ignore[mixed-case-variable-in-class-scope]
    varyRequested = Signal(str)  # ruff: ignore[mixed-case-variable-in-class-scope] (Qt signal)
    textsShown = Signal()  # ruff: ignore[mixed-case-variable-in-class-scope] (Qt signal)

    TABS = (mark("Image"), mark("Style"), mark("Pens"), mark("Page"), mark("Text"))

    def __init__(self, parent: QWidget | None = None, palette: Palette = LIGHT) -> None:
        super().__init__(parent)
        self._palette = palette
        self.base: Node | None = None
        self.values: dict[str, object] = {}
        """The draft: dotted keys set on the base step's project."""
        self.palette_name: str | None = None
        self._auto_background = False
        self._dump: dict[str, Any] = {}
        self._base_dump: dict[str, Any] = {}
        self.forms: dict[str, Form] = {}
        self.term_help: dict[str, HelpButton] = {}
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(DRAFT_DELAY_MS)
        self.timer.timeout.connect(self.emit_draft)

        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Search settings"))
        self.search.addAction(icon("search", palette), QLineEdit.ActionPosition.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.apply_search)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.currentChanged.connect(lambda _index: self.textsShown.emit())
        self.empty = QLabel(tr("Open a photo or a session to edit its steps."))
        self.empty.setProperty("class", "placeholder")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.summary = QLabel()
        self.summary.setProperty("class", "muted")
        self.error = QLabel()
        self.error.setProperty("class", "error")
        self.error.setWordWrap(True)
        self.error.setVisible(False)
        self.discard_button = QPushButton(tr("Discard"))
        self.discard_button.clicked.connect(self.discard)
        self.apply_button = QPushButton(tr("Apply"))
        self.apply_button.setProperty("class", "primary")
        self.apply_button.setToolTip(tr("Record the changes as a new step (Ctrl+Return)"))
        self.apply_button.setShortcut("Ctrl+Return")
        self.apply_button.clicked.connect(self._apply_clicked)
        footer = QHBoxLayout()
        footer.setSpacing(SPACING_SM)
        footer.addWidget(self.summary, 1)
        footer.addWidget(self.discard_button)
        footer.addWidget(self.apply_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING_SM, 0, SPACING_SM, SPACING_SM)
        layout.setSpacing(SPACING_SM)
        layout.addWidget(self.search)
        layout.addWidget(self.tabs, 1)
        layout.addWidget(self.empty, 1)
        layout.addWidget(self.error)
        layout.addLayout(footer)
        self.set_base(None)

    # -- state ---------------------------------------------------------------------------

    @property
    def has_draft(self) -> bool:
        """Whether there are edits not applied yet."""
        return bool(self.values)

    def set_base(self, node: Node | None) -> None:
        """Edit a node's settings (drops any draft)."""
        self.timer.stop()
        self.base = node if node is not None and node.project is not None else None
        self.values = {}
        self.palette_name = None
        self._auto_background = False
        """Whether ``image.background`` in the draft came from a palette choice, not by hand."""
        self.invalid = False
        """Whether the draft's values do not validate (the error label says why)."""
        self.error.setVisible(False)
        self._base_dump = (
            self.base.project.model_dump(mode="json") if self.base and self.base.project else {}
        )
        self._dump = copy.deepcopy(self._base_dump)
        self.tabs.setVisible(self.base is not None)
        self.empty.setVisible(self.base is None)
        self.search.setEnabled(self.base is not None)
        self._build()
        self._update_footer()
        self.textsShown.emit()

    def set_palette(self, palette: Palette) -> None:
        """Rebuild with a theme's icons (keeps the draft)."""
        self._palette = palette
        self.search.actions()[0].setIcon(icon("search", palette)) if self.search.actions() else None
        self._build()

    def draft_project(self) -> Project:
        """Return the base project with the draft's values.

        Raises
        ------
        VariantError
            If a value does not validate (the message says which).
        """
        if self.base is None or self.base.project is None:
            raise VariantError(tr("no step to edit"))
        values = {k: v for k, v in self.values.items() if k != PALETTE_KEY}
        project = with_values(self.base.project, values)
        if PALETTE_KEY in self.values:
            project.palette_name = self.palette_name
        return project

    def step_kind(self) -> str:
        """Return the kind of step Apply records (``image``, ``draw`` or ``finish``)."""
        return step_kind(k for k in self.values if k != PALETTE_KEY)

    def discard(self) -> None:
        """Drop the draft and show the base step's values again."""
        had = self.has_draft
        self.set_base(self.base)
        if had:
            self.draftChanged.emit(None)

    def edit(self, key: str, value: object) -> None:
        """Set one value in the draft (as if typed in its field)."""
        self.edit_many({key: value})

    def edit_many(self, values: Mapping[str, object]) -> None:
        """Set several values at once (one refresh; e.g. a palette sets ``pen`` and ``pens``)."""
        for key, value in values.items():
            self._store(key, value)
        self._refresh(rebuild_style=PFM_KEY in values or FRAME_KEY in values)

    def _store(self, key: str, value: object) -> None:
        """Keep a value in the draft, or drop it when it equals the base step's."""
        if key == BACKGROUND_KEY:
            self._auto_background = False  # a palette choice sets it back right after
        if key == PALETTE_KEY:
            base_name = self.base.project.palette_name if self.base and self.base.project else None
            self.palette_name = value if isinstance(value, str) else None
            if value == base_name:
                self.values.pop(key, None)
            else:
                self.values[key] = value
            return
        if key == "pfm":
            self.values = {
                k: v for k, v in self.values.items() if not k.startswith("pfm.") and k != "style"
            }
        if key == FRAME_KEY:
            keep = value is not None
            self.values = {
                k: v
                for k, v in self.values.items()
                if not k.startswith("frame.") or (keep and k != "frame.size_mm")
            }
            if value == get_key(self._base_dump, "frame.style"):
                self.values.pop(key, None)
            else:
                self.values[key] = value
            return
        base = get_key(self._base_dump, key, _MISSING)
        if key == "pfm" and value == get_key(self._base_dump, "pfm.pfm_type"):
            self.values.pop("pfm", None)
        elif base is not _MISSING and same_value(base, value):
            self.values.pop(key, None)
        else:
            self.values[key] = value

    def reset(self, key: str) -> None:
        """Drop one key from the draft (its field shows the base value again)."""
        self.values.pop(key, None)
        self._refresh(rebuild_style=False)

    def emit_draft(self) -> None:
        """Ask for the draft preview now (normally after :data:`DRAFT_DELAY_MS`)."""
        self.timer.stop()
        if not self.has_draft:
            self.draftChanged.emit(None)
            return
        try:
            project = self.draft_project()
        except VariantError:
            self.draftChanged.emit(None)
            return
        self.draftChanged.emit(project)

    def _refresh(self, *, rebuild_style: bool) -> None:
        """After an edit: recompute the draft dump, markers, errors; restart the timer."""
        try:
            project = self.draft_project() if self.base else None
            self.invalid = False
            self.error.setVisible(False)
            if project is not None:
                self._dump = project.model_dump(mode="json")
        except VariantError as error:
            self.invalid = True
            self.error.setText(self._explain(error))
            self.error.setVisible(True)
        if rebuild_style:
            self._build()
        else:
            self._show_values()
        self._update_footer()
        self.textsShown.emit()
        self.timer.start()

    def _explain(self, error: VariantError) -> str:
        """Say what is wrong in the style's own words.

        A bad style setting fails the whole PFM union, whose first message is
        about another style ("Input should be 'sketch_lines'"); validating the
        settings model alone gives the real reason (``max_spacing must be at
        least spacing``).
        """
        settings = {k: v for k, v in self.values.items() if k.startswith("pfm.settings.")}
        if not settings or self.base is None or self.base.project is None:
            return str(error)
        try:
            start = self.base.project
            if "pfm" in self.values:
                start = with_values(start, {"pfm": self.values["pfm"]})
            model = type(start.pfm.settings)
            data = start.pfm.settings.model_dump(mode="json")
            data.update({k.removeprefix("pfm.settings."): v for k, v in settings.items()})
            model.model_validate(data)
        except ValidationError as detail:
            first = detail.errors()[0]
            where = ".".join(str(part) for part in first["loc"])
            message = str(first["msg"]).removeprefix("Value error, ")
            return f"{where}: {message}" if where else message
        except (VariantError, AttributeError):
            pass
        return str(error)

    def _update_footer(self) -> None:
        count = len(self.values)
        self.apply_button.setEnabled(count > 0 and not self.invalid)
        self.discard_button.setEnabled(count > 0)
        self.summary.setText(
            trn(
                count,
                "{count} change ({kind} step)",
                "{count} changes ({kind} step)",
                kind=kind_word(self.step_kind()),
            )
            if count
            else ""
        )
        for button in getattr(self, "step_buttons", ()):
            button.setEnabled(not count)
            button.setToolTip(
                tr("Apply or discard the changes first") if count else button.whatsThis()
            )

    def _apply_clicked(self) -> None:
        if self.has_draft and not self.invalid:
            self.timer.stop()
            self.applyRequested.emit()

    # -- building the tabs ----------------------------------------------------------------

    def _build(self) -> None:
        """Rebuild every tab from the current draft dump."""
        current = self.tabs.currentIndex()
        self.tabs.clear()
        self.forms = {}
        self.term_help = {}
        self.step_buttons: list[QPushButton] = []
        if self.base is not None:
            self.tabs.addTab(self._image_tab(), tr("Image"))
            self.tabs.addTab(self._style_tab(), tr("Style"))
            self.tabs.addTab(self._pens_tab(), tr("Pens"))
            self.tabs.addTab(self._page_tab(), tr("Page"))
            self.tabs.addTab(self._text_tab(), tr("Text"))
            self.tabs.setCurrentIndex(max(current, 0))
            self._show_values()
        self.apply_search(self.search.text())

    def _form(self, name: str, specs: list[FieldSpec]) -> Form:
        form = Form(specs, palette=self._palette)
        form.edited.connect(self.edit)
        form.resetRequested.connect(self.reset)
        form.varyRequested.connect(self.varyRequested)
        self.forms[name] = form
        return form

    def _term_help(self, word: str, editor: QWidget) -> tuple[HelpButton, HelpPanel]:
        """Return the "?" and the panel that explain one of the app's words."""
        text = term(word)
        panel = HelpPanel(text.short, text.more)
        button = HelpButton(word, panel, editor, self._palette)
        self.term_help[word] = button
        return button, panel

    def _image_tab(self) -> QWidget:
        filters_card, filters_layout = _section(tr("Filters"))
        self.filters = FilterChain(palette=self._palette)
        self.filters.changed.connect(lambda value: self.edit("image.filters", value))
        filters_layout.addWidget(self.filters)
        steps_card, steps_layout = _section(tr("Image steps"))
        note = QLabel(
            tr("Make a new picture from the current one (a new step, saved in the session).")
        )
        note.setProperty("class", "muted")
        note.setWordWrap(True)
        steps_layout.addWidget(note)
        grid = QGridLayout()
        grid.setSpacing(SPACING_SM)
        editors = (
            (tr("Crop / rotate..."), "crop", tr("Rotate and crop by dragging a frame")),
            (
                tr("Cut out..."),
                "cutout",
                tr("Remove the background: whole subject, or marked points/box"),
            ),
            (tr("Erase..."), "erase", tr("Paint over objects to remove; the gap is filled")),
        )
        for index, (text, name, tip) in enumerate(editors):
            button = QPushButton(text)
            button.setWhatsThis(tip)
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, n=name: self.editorRequested.emit(n))
            grid.addWidget(button, index // 2, index % 2)
            self.step_buttons.append(button)
        upscale = QPushButton(tr("Upscale 4x"))
        upscale.setWhatsThis(tr("Enlarge a small photo with a model"))
        upscale.setToolTip(upscale.whatsThis())
        upscale.clicked.connect(lambda: self.imageStepRequested.emit("upscale", {}))
        grid.addWidget(upscale, 1, 1)
        self.step_buttons.append(upscale)
        self.denoise_strength = QDoubleSpinBox()
        self.denoise_strength.setRange(0.1, 3.0)
        self.denoise_strength.setSingleStep(0.1)
        self.denoise_strength.setValue(1.0)
        self.denoise_strength.setPrefix(tr("strength "))
        denoise = QPushButton(tr("Denoise"))
        denoise.setWhatsThis(tr("Remove grain (NL-means; strength from the measured noise x this)"))
        denoise.setToolTip(denoise.whatsThis())
        denoise.clicked.connect(
            lambda: self.imageStepRequested.emit(
                "denoise", {"strength": self.denoise_strength.value()}
            )
        )
        self.step_buttons.append(denoise)
        row = QHBoxLayout()
        row.addWidget(denoise)
        row.addWidget(self.denoise_strength, 1)
        steps_layout.addLayout(grid)
        steps_layout.addLayout(row)
        options_card, options_layout = _section(tr("Options"))
        specs = model_specs(
            ImageRef, "image", skip=("path", "filters", "points", "dpi"), basic=IMAGE_BASIC
        )
        options_layout.addWidget(self._form("image", specs))
        return _page(filters_card, steps_card, options_card)

    def _style_tab(self) -> QWidget:
        card, layout = _section(tr("Style"))
        pfm_type = str(get_key(self._dump, "pfm.pfm_type", ""))
        self.pfm_combo = QComboBox()
        for name in list_pfms():
            self.pfm_combo.addItem(name.replace("_", " "), name)
        self.pfm_combo.setCurrentIndex(max(0, self.pfm_combo.findData(pfm_type)))
        self.pfm_combo.currentIndexChanged.connect(
            lambda _i: self.edit("pfm", self.pfm_combo.currentData())
        )
        self.preset_combo = QComboBox()
        self.preset_combo.addItem(tr("choose a preset..."), None)
        for preset in list_pfm_preset_ids_for_pfm(pfm_type) if pfm_type else ():
            self.preset_combo.addItem(preset.split(":", 1)[-1], preset)
        self.preset_combo.currentIndexChanged.connect(self._preset_chosen)
        grid = QGridLayout()
        grid.setSpacing(SPACING_SM)
        grid.setColumnStretch(1, 1)
        grid.addWidget(QLabel(tr("Type")), 0, 0)
        grid.addWidget(self.pfm_combo, 0, 1)
        self.vary_style = QToolButton()
        self.vary_style.setIcon(icon("vary", self._palette))
        self.vary_style.setToolTip(tr("Vary...: try several styles at once"))
        self.vary_style.clicked.connect(lambda: self.varyRequested.emit(PFM_KEY))
        grid.addWidget(self.vary_style, 0, 2)
        grid.addWidget(QLabel(tr("Preset")), 2, 0)
        grid.addWidget(self.preset_combo, 2, 1)
        for row, word, combo in ((0, "Style", self.pfm_combo), (2, "Preset", self.preset_combo)):
            button, panel = self._term_help(word, combo)
            grid.addWidget(button, row, 3)
            grid.addWidget(panel, row + 1, 0, 1, 4)
        layout.addLayout(grid)
        settings_card, settings_layout = _section(tr("Settings"))
        try:
            _fn, model = get_pfm(pfm_type)
        except (KeyError, ValueError):
            model = None
        if model is not None:
            settings_layout.addWidget(
                self._form(
                    "style", model_specs(model, "pfm.settings", basic=STYLE_BASIC, group=pfm_type)
                )
            )
        return _page(card, self._parts_card(), settings_card)

    def _parts_card(self) -> QFrame:
        """Return the card that opens the parts window and says what it did."""
        card, layout = _section(tr("Parts of the photo"))
        layers: Any = get_key(self._dump, "layers", []) or []
        note = QLabel(
            tr("Drawn their own way: {names}", names=", ".join(layer["name"] for layer in layers))
            if layers
            else tr(
                "Draw the sky, a person or a building each in its own style, or leave it blank."
            )
        )
        note.setProperty("class", "muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.parts_button = QPushButton(tr("Choose parts..."))
        self.parts_button.setWhatsThis(tr("Split the photo into parts and choose a style for each"))
        self.parts_button.setToolTip(self.parts_button.whatsThis())
        self.parts_button.clicked.connect(lambda: self.editorRequested.emit("parts"))
        layout.addWidget(self.parts_button)
        self.step_buttons.append(self.parts_button)
        return card

    def field_specs(self) -> dict[str, FieldSpec]:
        """Return the specs of every setting shown, by key.

        The style type is ``pfm`` and the frame style ``frame``.

        The variations dialog builds its axes from these: limits, choices and
        kinds come from the project's models.
        """
        specs = {PFM_KEY: style_spec(), FRAME_KEY: frame_spec()}
        for form in self.forms.values():
            specs.update({key: row.spec for key, row in form.rows.items()})
        return specs

    def _preset_chosen(self, _index: int) -> None:
        preset = self.preset_combo.currentData()
        if preset is not None:
            self.edit("pfm", preset)

    def _pens_tab(self) -> QWidget:
        card, layout = _section(tr("Pens"))
        self.palette_combo = QComboBox()
        self.palette_combo.addItem(say(SINGLE_PEN), None)
        for name in list_palettes():
            self.palette_combo.addItem(tr("palette: {name}", name=name), name)
        pens = get_key(self._dump, "pens", []) or []
        chosen = (
            self.palette_name
            if PALETTE_KEY in self.values
            else (self.base.project.palette_name if self.base and self.base.project else None)
        )
        if pens and self.palette_combo.findData(chosen) < 0:
            self.palette_combo.addItem(tr("custom pens"), "")
            chosen = ""
        self.palette_combo.setCurrentIndex(
            max(0, self.palette_combo.findData(chosen if pens else None))
        )
        self.palette_combo.currentIndexChanged.connect(self._palette_chosen)
        layout.addWidget(self.palette_combo)
        if pens:
            self.pen_list = PenList()
            self.pen_list.set_pens(pens)  # type: ignore[arg-type]
            self.pen_list.changed.connect(lambda value: self.edit("pens", value))
            layout.addWidget(self.pen_list)
        else:
            layout.addWidget(self._form("pen", model_specs(Pen, "pen")))
        return _page(card)

    def _palette_chosen(self, _index: int) -> None:
        name = self.palette_combo.currentData()
        if name == "":
            return
        # Paper masking defaults like ``penpath convert``: on with a palette, off
        # for one pen (unless the draft already sets it by hand).
        by_hand = BACKGROUND_KEY in self.values and not self._auto_background
        background = {} if by_hand else {BACKGROUND_KEY: name is not None}
        if name is None:
            pens: list[dict[str, Any]] = get_key(self._dump, "pens", []) or []  # type: ignore[assignment]
            pen = get_key(self._dump, "pen") or (dict(pens[-1]) if pens else None)
            self.edit_many({PALETTE_KEY: None, "pens": [], "pen": pen, **background})
        else:
            palette = get_palette(name)
            pens = [p.model_dump(mode="json") for p in palette.pens]
            self.edit_many({PALETTE_KEY: name, "pen": None, "pens": pens, **background})
        self._auto_background = not by_hand
        self._build()

    def _page_tab(self) -> QWidget:
        card, layout = _section(tr("Paper"))
        self.paper_combo = QComboBox()
        self.paper_combo.addItem(tr("choose a size..."), None)
        for name in list_papers():
            self.paper_combo.addItem(name, name)
        self.paper_combo.currentIndexChanged.connect(self._paper_chosen)
        layout.addWidget(self.paper_combo)
        layout.addWidget(
            self._form(
                "page",
                model_specs(
                    Paper, "paper", basic=("name", "width_mm", "height_mm", "margin_mm", "fit")
                ),
            )
        )
        return _page(card, self._frame_card())

    def _frame_card(self) -> QFrame:
        """Return the frame's settings: its style, and the rest while there is one."""
        card, layout = _section(tr("Frame"))
        self.frame_combo = QComboBox()
        self.frame_combo.setIconSize(QSize(*FRAME_SAMPLE_PX))
        # Room for the sample; the theme's style sheet overrides setMinimumHeight.
        self.frame_combo.setStyleSheet(f"QComboBox {{ min-height: {FRAME_SAMPLE_PX[1]}px; }}")
        self.frame_combo.addItem(tr("no frame"), None)
        for name in frame_styles():
            self.frame_combo.addItem(frame_sample(name, self._palette.on_surface), name, name)
        style = get_key(self._dump, "frame.style")
        self.frame_combo.setCurrentIndex(max(0, self.frame_combo.findData(style)))
        self.frame_combo.currentIndexChanged.connect(
            lambda _index: self.edit(FRAME_KEY, self.frame_combo.currentData())
        )
        self.vary_frame = QToolButton()
        self.vary_frame.setIcon(icon("vary", self._palette))
        self.vary_frame.setToolTip(tr("Vary...: try several frames at once"))
        self.vary_frame.clicked.connect(lambda: self.varyRequested.emit(FRAME_KEY))
        row = QHBoxLayout()
        row.setSpacing(SPACING_SM)
        row.addWidget(self.frame_combo, 1)
        row.addWidget(self.vary_frame)
        button, panel = self._term_help("Frame", self.frame_combo)
        row.addWidget(button)
        layout.addLayout(row)
        layout.addWidget(panel)
        if style is not None:
            specs = model_specs(Frame, "frame", skip=("style",), basic=FRAME_BASIC)
            if style != "sketch":
                specs = [spec for spec in specs if spec.name != "seed"]
            layout.addWidget(self._form("frame", specs))
        return card

    def _paper_chosen(self, _index: int) -> None:
        name = self.paper_combo.currentData()
        if name is None:
            return
        paper = get_paper(name)
        for key, value in (
            ("paper.name", paper.name),
            ("paper.width_mm", paper.width),
            ("paper.height_mm", paper.height),
            ("paper.margin_mm", paper.margin),
        ):
            self.edit(key, value)

    def _text_tab(self) -> QWidget:
        card, layout = _section(tr("Text"))
        self.text_list = TextList(palette=self._palette)
        self.text_list.set_items(get_key(self._dump, "text", []) or [])  # type: ignore[arg-type]
        self.text_list.changed.connect(lambda value: self.edit("text", value))
        layout.addWidget(self.text_list)
        return _page(card)

    def _show_values(self) -> None:
        """Put the draft's values in every field and mark the changed ones."""
        for form in self.forms.values():
            for key, row in form.rows.items():
                row.editor.set_value(get_key(self._dump, key))
                row.set_changed(key in self.values)
        if hasattr(self, "filters"):
            self.filters.set_steps(get_key(self._dump, "image.filters.steps", []) or [])  # type: ignore[arg-type]
        for index, name in enumerate(self.TABS):
            changed = any(_tab_of(k) == name for k in self.values)
            self.tabs.setTabText(
                index, f"{say(name)} \u2022" if changed else say(name)
            ) if index < self.tabs.count() else None

    def shown_texts(self) -> list[dict[str, Any]]:
        """Return the draft's texts while the Text tab is open (else none)."""
        if self.base is None or self.tabs.currentIndex() != self.TABS.index("Text"):
            return []
        return copy.deepcopy(get_key(self._dump, "text", []) or [])  # type: ignore[arg-type]

    def edit_text(self, index: int, values: Mapping[str, object]) -> None:
        """Change one text's settings, as a drag on the drawing does."""
        self.text_list.update_item(index, values)

    def apply_search(self, text: str) -> None:
        """Show only the fields matching the search, in every tab."""
        for name, form in self.forms.items():
            found = form.search(text)
            index = self.TABS.index(_FORM_TAB[name])
            if index < self.tabs.count() and text.strip():
                self.tabs.setTabText(index, f"{say(_FORM_TAB[name])} ({found})")
        if hasattr(self, "text_list"):
            self.text_list.search(text)
        if not text.strip() and self.base is not None:
            self._show_values()


_MISSING = object()

_FORM_TAB = {
    "image": "Image",
    "style": "Style",
    "pen": "Pens",
    "page": "Page",
    "frame": "Page",
}


def _tab_of(key: str) -> str:
    """Return the tab a draft key is edited on."""
    top = key.split(".", 1)[0]
    return {
        "image": "Image",
        "pfm": "Style",
        "style": "Style",
        "pen": "Pens",
        "pens": "Pens",
        PALETTE_KEY: "Pens",
        "paper": "Page",
        "frame": "Page",
        "text": "Text",
    }.get(top, "Style")


__all__ = [
    "DRAFT_DELAY_MS",
    "FilterChain",
    "Inspector",
    "PenList",
    "TextList",
    "format_kwargs",
    "hershey_fonts",
    "parse_kwargs",
    "text_specs",
]
