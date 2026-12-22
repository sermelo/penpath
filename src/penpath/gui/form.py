"""Form widgets built from :class:`~penpath.gui.fields.FieldSpec`: one editor per value.

Every editor has the same small interface (``value()``, ``set_value()`` and a
``valueChanged`` signal carrying the new dump value), so the Inspector treats
a slider, a drop-down and a colour picker alike.
"""

from __future__ import annotations

import random
from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from penpath.gui.fields import FieldSpec, format_floats, parse_floats
from penpath.gui.help_panel import HelpButton, HelpPanel
from penpath.gui.language import say, tr
from penpath.gui.theme import CONTROL_HEIGHT, LIGHT, SPACING_SM, SPACING_XS, Palette, icon

SLIDER_STEPS = 1000
"""Positions of a number's slider."""
MAX_SLIDER_SPAN = 10_000.0
"""Wider ranges get a number field only (a slider would be too coarse)."""
SEED_MAX = 2**31 - 1


def pick_colour(colour: QColor, parent: QWidget) -> QColor:
    """Ask for a colour (the system colour dialog; replaced in tests)."""
    return QColorDialog.getColor(colour, parent)


def roll_seed() -> int:
    """Draw a new random seed for the dice button."""
    return random.randint(0, 99_999)


def _repolish(widget: QWidget) -> None:
    """Re-apply the stylesheet after a dynamic property changed."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def set_error(widget: QWidget, error: bool) -> None:
    """Mark an input as invalid (red border from the theme)."""
    widget.setProperty("hasError", error)
    _repolish(widget)


class FieldEditor(QWidget):
    """Base of the editors: a value in the project dump's JSON form.

    Signals
    -------
    valueChanged(object)
        The user changed the value (not emitted by :meth:`set_value`).
    """

    valueChanged = Signal(object)  # ruff: ignore[mixed-case-variable-in-class-scope] (Qt signal)

    def __init__(self, spec: FieldSpec, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.spec = spec
        self._quiet = False
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(SPACING_SM)

    def value(self) -> object:
        """Return the current value."""
        raise NotImplementedError

    def set_value(self, value: object) -> None:
        """Show a value without emitting ``valueChanged``."""
        self._quiet = True
        try:
            self._show(value)
        finally:
            self._quiet = False

    def _show(self, value: object) -> None:
        raise NotImplementedError

    def _changed(self, *_args: object) -> None:
        if not self._quiet:
            self.valueChanged.emit(self.value())


def _decimals(spec: FieldSpec) -> int:
    span = (spec.maximum or 0.0) - (spec.minimum or 0.0)
    if spec.maximum is not None and spec.minimum is not None and span <= 2:
        return 3
    return 2


class NumberEditor(FieldEditor):
    """A number field, with a slider when the range is closed and not too wide."""

    def __init__(self, spec: FieldSpec, parent: QWidget | None = None) -> None:
        super().__init__(spec, parent)
        is_float = spec.kind == "float"
        low = spec.minimum if spec.minimum is not None else -1e6
        high = spec.maximum if spec.maximum is not None else 1e6
        self.box: QDoubleSpinBox | QSpinBox
        if is_float:
            self.box = QDoubleSpinBox()
            self.box.setDecimals(_decimals(spec))
            self.box.setSingleStep(10 ** -(_decimals(spec) - 1))
            self.box.setRange(low, high)
        else:
            self.box = QSpinBox()
            self.box.setRange(int(max(low, -(2**31))), int(min(high, 2**31 - 1)))
        self.box.setKeyboardTracking(False)
        self.box.setMinimumWidth(88)
        self.slider: QSlider | None = None
        bounded = spec.minimum is not None and spec.maximum is not None
        if bounded and high - low <= MAX_SLIDER_SPAN:
            self.slider = QSlider(Qt.Orientation.Horizontal)
            self.slider.setRange(0, SLIDER_STEPS if is_float else int(high - low))
            self.slider.valueChanged.connect(self._slid)
            self._layout.addWidget(self.slider, 1)
        self._layout.addWidget(self.box, 0 if self.slider else 1)
        self.box.valueChanged.connect(self._typed)
        self.auto: QCheckBox | None = None
        if spec.nullable:
            self.auto = QCheckBox(say(spec.none_label))
            self.auto.toggled.connect(self._auto_toggled)
            self._layout.addWidget(self.auto)

    def _to_slider(self, number: float) -> int:
        low, high = self.spec.minimum or 0.0, self.spec.maximum or 0.0
        if self.spec.kind != "float":
            return round(number - low)
        return round((number - low) / (high - low) * SLIDER_STEPS) if high > low else 0

    def _from_slider(self, position: int) -> float:
        low, high = self.spec.minimum or 0.0, self.spec.maximum or 0.0
        if self.spec.kind != "float":
            return low + position
        return low + (high - low) * position / SLIDER_STEPS

    def _slid(self, position: int) -> None:
        if self._quiet:
            return
        self.box.blockSignals(True)
        self.box.setValue(self._from_slider(position))  # type: ignore[arg-type]
        self.box.blockSignals(False)
        self._changed()

    def _typed(self, number: float) -> None:
        if self.slider is not None:
            self.slider.blockSignals(True)
            self.slider.setValue(self._to_slider(number))
            self.slider.blockSignals(False)
        self._changed()

    def _auto_toggled(self, on: bool) -> None:
        self.box.setEnabled(not on)
        if self.slider is not None:
            self.slider.setEnabled(not on)
        self._changed()

    def value(self) -> object:
        """Return the current value."""
        if self.auto is not None and self.auto.isChecked():
            return None
        number = self.box.value()
        return float(number) if self.spec.kind == "float" else int(number)

    def _show(self, value: object) -> None:
        if self.auto is not None:
            self.auto.setChecked(value is None)
        if value is None:
            return
        number = float(value)  # type: ignore[arg-type]
        self.box.blockSignals(True)
        self.box.setValue(number if self.spec.kind == "float" else int(number))  # type: ignore[arg-type]
        self.box.blockSignals(False)
        if self.slider is not None:
            self.slider.blockSignals(True)
            self.slider.setValue(self._to_slider(number))
            self.slider.blockSignals(False)


class SwitchEditor(FieldEditor):
    """On/off."""

    def __init__(self, spec: FieldSpec, parent: QWidget | None = None) -> None:
        super().__init__(spec, parent)
        self.check = QCheckBox()
        self.check.toggled.connect(self._changed)
        self._layout.addWidget(self.check)
        self._layout.addStretch()

    def value(self) -> object:
        """Return the current value."""
        return self.check.isChecked()

    def _show(self, value: object) -> None:
        self.check.setChecked(bool(value))


class ChoiceEditor(FieldEditor):
    """A drop-down of fixed values (``None`` shown as ``off`` or ``auto``)."""

    def __init__(self, spec: FieldSpec, parent: QWidget | None = None) -> None:
        super().__init__(spec, parent)
        self.combo = QComboBox()
        for choice in spec.choices:
            self.combo.addItem(spec.choice_text(choice), choice)
        self.combo.currentIndexChanged.connect(self._changed)
        self._layout.addWidget(self.combo, 1)

    def value(self) -> object:
        """Return the current value."""
        return self.combo.currentData()

    def _show(self, value: object) -> None:
        for index in range(self.combo.count()):
            if self.combo.itemData(index) == value and type(self.combo.itemData(index)) is type(
                value
            ):
                self.combo.setCurrentIndex(index)
                return


class ColourEditor(FieldEditor):
    """A swatch button opening the colour picker; values are ``#RRGGBB`` or colour names."""

    def __init__(self, spec: FieldSpec, parent: QWidget | None = None) -> None:
        super().__init__(spec, parent)
        self.button = QPushButton()
        self.button.setFixedSize(CONTROL_HEIGHT * 2, CONTROL_HEIGHT - SPACING_XS)
        self.button.clicked.connect(self._choose)
        self.text = QLineEdit()
        self.text.editingFinished.connect(self._typed)
        self._layout.addWidget(self.button)
        self._layout.addWidget(self.text, 1)
        self._value = "#000000"

    def _paint(self) -> None:
        # The swatch shows the user's colour, so it is set here and not from the theme.
        colour = QColor(self._value)
        self.button.setStyleSheet(
            f"background-color: {colour.name() if colour.isValid() else 'transparent'};"
        )
        self.button.setToolTip(self._value)

    def _choose(self) -> None:
        chosen = pick_colour(QColor(self._value), self)
        if chosen.isValid():
            self._value = chosen.name().upper()
            self.text.setText(self._value)
            self._paint()
            self._changed()

    def _typed(self) -> None:
        text = self.text.text().strip()
        valid = QColor(text).isValid()
        set_error(self.text, not valid)
        if valid and text != self._value:
            self._value = text
            self._paint()
            self._changed()

    def value(self) -> object:
        """Return the current value."""
        return self._value

    def _show(self, value: object) -> None:
        self._value = str(value)
        self.text.setText(self._value)
        set_error(self.text, False)
        self._paint()


class SeedEditor(FieldEditor):
    """A seed: number, "auto" (``None``) and a dice for a new one.

    The session turns "auto" into a fixed seed when the step is applied (#408),
    so a step always draws the same; the dice picks a new one.
    """

    def __init__(
        self, spec: FieldSpec, parent: QWidget | None = None, palette: Palette = LIGHT
    ) -> None:
        super().__init__(spec, parent)
        self.box = QSpinBox()
        self.box.setRange(0, SEED_MAX)
        self.box.setKeyboardTracking(False)
        self.box.valueChanged.connect(self._changed)
        self.auto = QCheckBox("auto")
        self.auto.setToolTip(
            tr("Pick a seed when the step is applied (kept, so the step always draws the same)")
        )
        self.auto.toggled.connect(self._auto_toggled)
        self.dice = QToolButton()
        self.dice.setIcon(icon("dice", palette))
        self.dice.setToolTip(tr("Roll a new seed"))
        self.dice.clicked.connect(self._roll)
        self._layout.addWidget(self.box, 1)
        self._layout.addWidget(self.dice)
        self._layout.addWidget(self.auto)

    def _auto_toggled(self, on: bool) -> None:
        self.box.setEnabled(not on)
        self._changed()

    def _roll(self) -> None:
        self.auto.blockSignals(True)
        self.auto.setChecked(False)
        self.auto.blockSignals(False)
        self.box.setEnabled(True)
        self.box.setValue(roll_seed())

    def value(self) -> object:
        """Return the current value."""
        return None if self.auto.isChecked() else self.box.value()

    def _show(self, value: object) -> None:
        self.box.blockSignals(True)
        self.auto.blockSignals(True)
        self.auto.setChecked(value is None)
        self.box.setEnabled(value is not None)
        if value is not None:
            self.box.setValue(int(value))  # type: ignore[call-overload]
        self.box.blockSignals(False)
        self.auto.blockSignals(False)


class TextEditor(FieldEditor):
    """Free text; empty means ``None`` for a field that allows it."""

    def __init__(self, spec: FieldSpec, parent: QWidget | None = None) -> None:
        super().__init__(spec, parent)
        self.line = QLineEdit()
        if spec.nullable:
            self.line.setPlaceholderText(say(spec.none_label))
        self.line.editingFinished.connect(self._finished)
        self._layout.addWidget(self.line, 1)
        self._last: object = ""

    def _finished(self) -> None:
        if self.value() != self._last:
            self._last = self.value()
            self._changed()

    def value(self) -> object:
        """Return the current value."""
        text = self.line.text()
        return None if self.spec.nullable and not text else text

    def _show(self, value: object) -> None:
        self.line.setText("" if value is None else str(value))
        self._last = value


class FloatsEditor(FieldEditor):
    """Numbers separated by commas (``0.55, 0.3``); one number stays a number for a margin."""

    def __init__(self, spec: FieldSpec, parent: QWidget | None = None) -> None:
        super().__init__(spec, parent)
        self.line = QLineEdit()
        self.line.setPlaceholderText(
            tr("two numbers: a, b")
            if spec.pair
            else (say(spec.none_label) if spec.nullable else "0.5, 0.3")
        )
        self.line.editingFinished.connect(self._finished)
        self._layout.addWidget(self.line, 1)
        self._last: object = None

    def _finished(self) -> None:
        try:
            value = self.value()
        except ValueError:
            set_error(self.line, True)
            return
        set_error(self.line, False)
        if value != self._last:
            self._last = value
            self._changed()

    def value(self) -> object:
        """Return the current value."""
        text = self.line.text().strip()
        if not text and self.spec.nullable:
            return None
        values = list(parse_floats(text, pair=self.spec.pair))
        if self.spec.minimum is not None and len(values) == 1:
            return values[0]  # a single margin for every side
        return values

    def _show(self, value: object) -> None:
        self.line.setText(format_floats(value))
        set_error(self.line, False)
        self._last = list(value) if isinstance(value, (list, tuple)) else value


def make_editor(spec: FieldSpec, palette: Palette = LIGHT) -> FieldEditor:
    """Return the editor for a spec's kind."""
    if spec.kind in ("float", "int"):
        return NumberEditor(spec)
    if spec.kind == "bool":
        return SwitchEditor(spec)
    if spec.kind == "choice":
        return ChoiceEditor(spec)
    if spec.kind == "colour":
        return ColourEditor(spec)
    if spec.kind == "seed":
        return SeedEditor(spec, palette=palette)
    if spec.kind == "floats":
        return FloatsEditor(spec)
    return TextEditor(spec)


class FieldRow:
    """A label, an editor, reset, vary and "?" buttons on a grid; the "?" panel below them.

    The label turns the primary colour and the reset button appears when the
    value differs from the step being edited.
    """

    def __init__(
        self, spec: FieldSpec, grid: QGridLayout, row: int, palette: Palette = LIGHT
    ) -> None:
        self.spec = spec
        self.label = QLabel(spec.label)
        self.label.setToolTip(spec.help)
        self.label.setWordWrap(True)
        self.editor = make_editor(spec, palette)
        self.editor.setToolTip(spec.help)
        self.reset = QToolButton()
        self.reset.setIcon(icon("reset", palette))
        self.reset.setToolTip(tr("Back to the value of the current step"))
        self.reset.setVisible(False)
        self.vary = QToolButton()
        self.vary.setProperty("class", "compact")
        self.vary.setIcon(icon("vary", palette))
        self.vary.setToolTip(tr("Vary...: try several values of this setting at once"))
        grid.addWidget(self.label, 2 * row, 0)
        grid.addWidget(self.editor, 2 * row, 1)
        grid.addWidget(self.reset, 2 * row, 2)
        grid.addWidget(self.vary, 2 * row, 3)
        self.panel = HelpPanel(spec.help, spec.details, spec.key, spec.picture)
        self.help = HelpButton(spec.label, self.panel, self.editor, palette)
        grid.addWidget(self.help, 2 * row, 4)
        grid.addWidget(self.panel, 2 * row + 1, 0, 1, 5)
        self.widgets: tuple[QWidget, ...] = (
            self.label,
            self.editor,
            self.reset,
            self.vary,
            self.help,
        )
        self._changed = False

    def set_changed(self, changed: bool) -> None:
        """Show or hide the changed marker and the reset button."""
        self._changed = changed
        self.label.setProperty("changed", changed)
        _repolish(self.label)
        self.reset.setVisible(changed)

    @property
    def changed(self) -> bool:
        """Whether the value differs from the step being edited."""
        return self._changed

    def set_visible(self, visible: bool) -> None:
        """Show or hide the whole row (search)."""
        for widget in self.widgets:
            widget.setVisible(visible and (widget is not self.reset or self._changed))
        self.panel.setVisible(visible and self.help.isChecked())


class Form(QWidget):
    """A list of field rows with the advanced ones folded.

    Signals
    -------
    edited(str, object)
        A field's key and its new value.
    resetRequested(str)
        A field's reset button was clicked.
    varyRequested(str)
        A field's Vary button was clicked.
    """

    edited = Signal(str, object)
    resetRequested = Signal(str)  # ruff: ignore[mixed-case-variable-in-class-scope] (Qt signal)
    varyRequested = Signal(str)  # ruff: ignore[mixed-case-variable-in-class-scope] (Qt signal)

    def __init__(
        self, specs: Sequence[FieldSpec], parent: QWidget | None = None, palette: Palette = LIGHT
    ) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING_SM)
        self.rows: dict[str, FieldRow] = {}
        basic = QGridLayout()
        advanced_box = QWidget()
        advanced = QGridLayout(advanced_box)
        for grid in (basic, advanced):
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(SPACING_SM)
            grid.setVerticalSpacing(SPACING_SM)
            grid.setColumnStretch(1, 1)
            grid.setColumnMinimumWidth(0, 110)
        layout.addLayout(basic)
        count = {False: 0, True: 0}
        for spec in specs:
            grid = advanced if spec.advanced else basic
            row = FieldRow(spec, grid, count[spec.advanced], palette)
            count[spec.advanced] += 1
            row.editor.valueChanged.connect(
                lambda value, key=spec.key: self.edited.emit(key, value)
            )
            row.reset.clicked.connect(lambda _=False, key=spec.key: self.resetRequested.emit(key))
            row.vary.clicked.connect(lambda _=False, key=spec.key: self.varyRequested.emit(key))
            self.rows[spec.key] = row
        self.advanced_button = QToolButton()
        self.advanced_button.setCheckable(True)
        self.advanced_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.advanced_button.setIcon(icon("chevron-right", palette))
        self.advanced_button.setText(tr("Advanced ({count})", count=count[True]))
        self.advanced_button.toggled.connect(self._fold)
        self.advanced_box = advanced_box
        advanced_box.setVisible(False)
        if count[True]:
            divider = QFrame()
            divider.setProperty("class", "divider")
            divider.setFixedHeight(1)
            layout.addWidget(divider)
            layout.addWidget(self.advanced_button, 0, Qt.AlignmentFlag.AlignLeft)
            layout.addWidget(advanced_box)
        else:
            self.advanced_button.setVisible(False)
        self._palette = palette

    def _fold(self, open_: bool) -> None:
        self.advanced_box.setVisible(open_)
        self.advanced_button.setIcon(
            icon("chevron-down" if open_ else "chevron-right", self._palette)
        )

    def set_values(self, values: dict[str, object]) -> None:
        """Show values by key (missing keys keep their editor as is)."""
        for key, row in self.rows.items():
            if key in values:
                row.editor.set_value(values[key])

    def search(self, text: str) -> int:
        """Show only the rows matching a search text (advanced opened); return how many."""
        found = 0
        for row in self.rows.values():
            hit = row.spec.matches(text)
            row.set_visible(hit)
            found += hit
        if text.strip():
            self.advanced_button.setChecked(
                any(r.spec.matches(text) for r in self.rows.values() if r.spec.advanced)
            )
        return found


__all__ = [
    "ChoiceEditor",
    "ColourEditor",
    "FieldEditor",
    "FieldRow",
    "FloatsEditor",
    "Form",
    "NumberEditor",
    "SeedEditor",
    "SwitchEditor",
    "TextEditor",
    "make_editor",
    "set_error",
]
