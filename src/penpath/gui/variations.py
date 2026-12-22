"""Variations dialog: try several values of some settings at once (#348).

Each row is one setting (an *axis*) with its values given as a list, a
range (start, stop, count) or ticked choices; several rows give their cross
product. The dialog shows how many variants that makes, how many are drawn
already (same stage keys in the session's cache) and roughly how long the
others take, then the window makes them as one group under the base step
(:func:`penpath.core.session.make_variations`) and queues them; the active
step does not move.

The default values of a row come from the setting's :class:`FieldSpec`
(limits, choices, kind) and its value in the base step.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Literal

import yaml
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from penpath.core.models import Project
from penpath.core.session import (
    DEFAULT_CAP,
    PFM_KEY,
    Node,
    PlanCost,
    VariantError,
    Vary,
    plan_variants,
    step_kind,
    variant_count,
    vary_range,
)
from penpath.core.session.export import format_duration
from penpath.gui.fields import FieldSpec, current_value
from penpath.gui.history import kind_word
from penpath.gui.language import mark, say, tr, trn
from penpath.gui.theme import LIGHT, SPACING_SM, Palette, icon

Mode = Literal["values", "range", "choices"]
MODE_TEXT: dict[Mode, str] = {
    "values": mark("Values"),
    "range": mark("Range"),
    "choices": mark("Choices"),
}
PLAN_LIMIT = 400
"""Combinations above this are not planned (validated) while typing, only counted."""
RANGE_COUNT = 3
"""Values in a default range."""
CHOICES_TICKED = 3
"""Choices ticked by default (the current one first)."""

CostFunction = Callable[[Sequence[Project]], PlanCost]


def modes_for(spec: FieldSpec) -> tuple[Mode, ...]:
    """Return the ways a setting's values can be given, the default first."""
    if spec.kind in ("float", "int"):
        return ("range", "values")
    if spec.kind in ("bool", "choice"):
        return ("choices", "values")
    return ("values",)


def choices_of(spec: FieldSpec) -> tuple[object, ...]:
    """Return the values a ``choices`` row offers."""
    if spec.kind == "bool":
        return (True, False)
    return spec.choices


def default_range(spec: FieldSpec, current: object) -> tuple[float, float, int]:
    """Return a range round the current value, inside the setting's limits.

    Half to one and a half times the value (0 to 1 for zero), clamped.
    """
    value = float(current) if isinstance(current, int | float) else 0.0
    if value:
        start, stop = sorted((value * 0.5, value * 1.5))
    else:
        start, stop = 0.0, 1.0
    if spec.minimum is not None:
        start = max(start, spec.minimum)
    if spec.maximum is not None:
        stop = min(stop, spec.maximum)
    if spec.kind == "int":
        start, stop = math.floor(start), math.ceil(stop)
    return start, max(start, stop), RANGE_COUNT


def default_values(spec: FieldSpec, current: object) -> list[object]:
    """Return the default list of a ``values`` row: seeds count up, others keep the current one."""
    if spec.kind == "seed":
        first = current if isinstance(current, int) else 1
        return [first, first + 1, first + 2]
    return [current]


def default_choices(spec: FieldSpec, current: object) -> list[object]:
    """Return the choices ticked by default: the current one and the next ones, up to three."""
    choices = list(choices_of(spec))
    if len(choices) <= CHOICES_TICKED + 1:
        return choices
    start = choices.index(current) if current in choices else 0
    return [choices[(start + i) % len(choices)] for i in range(CHOICES_TICKED)]


def format_values(values: Sequence[object]) -> str:
    """Return values as the comma-separated text of a ``values`` row (YAML flow items)."""
    return ", ".join(
        yaml.safe_dump(v, default_flow_style=True, width=1_000).strip().removesuffix("...").strip()
        for v in values
    )


def parse_values(key: str, text: str) -> list[object]:
    """Parse a ``values`` row: comma-separated YAML items (``[1, 2]`` for a list value).

    Raises
    ------
    VariantError
        For text that is not a YAML list or gives no value.
    """
    try:
        values = yaml.safe_load(f"[{text}]")
    except yaml.YAMLError as error:
        reason = str(error).splitlines()[0] if str(error) else tr("not YAML")
        raise VariantError(
            tr("{key}: cannot read the values ({reason})", key=key, reason=reason)
        ) from error
    if not isinstance(values, list) or not values:
        raise VariantError(tr("{key}: give at least one value", key=key))
    return values


def cost_text(cost: PlanCost) -> str:
    """Return the cost in one line, as its ``text()``, in the app's language."""
    details = []
    if cost.reused:
        details.append(tr("{count} already drawn", count=cost.reused))
    details.append(tr("{count} to draw", count=cost.to_draw))
    if cost.to_draw and cost.seconds is not None:
        details.append(tr("about {time}", time=format_duration(cost.seconds)))
    elif cost.to_draw:
        details.append(tr("time unknown until a step is drawn"))
    return f"{trn(cost.count, '{count} variant', '{count} variants')}: {', '.join(details)}"


class AxisRow(QWidget):
    """One setting to vary: label, mode, the values editor and a remove button.

    Signals
    -------
    changed()
        Any value or the mode changed.
    removeRequested()
        The remove button was clicked.
    """

    changed = Signal()
    removeRequested = Signal()  # ruff: ignore[mixed-case-variable-in-class-scope] (Qt signal)

    def __init__(self, spec: FieldSpec, current: object, palette: Palette = LIGHT) -> None:
        super().__init__()
        self.spec = spec
        self.current = current
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING_SM)
        self.label = QLabel(spec.label)
        self.label.setToolTip(
            f"{spec.help}\n{spec.details}\n\n{tr('In project files: {key}', key=spec.key)}".strip()
        )
        self.label.setMinimumWidth(120)
        self.mode_box = QComboBox()
        for mode in modes_for(spec):
            self.mode_box.addItem(say(MODE_TEXT[mode]), mode)
        self.mode_box.setVisible(self.mode_box.count() > 1)
        self.values_edit = QLineEdit(format_values(default_values(spec, current)))
        self.values_edit.setPlaceholderText(tr("comma-separated, e.g. 0.5, 1, 2"))
        self.values_edit.textChanged.connect(self.changed)
        self.range_box = QWidget()
        range_layout = QHBoxLayout(self.range_box)
        range_layout.setContentsMargins(0, 0, 0, 0)
        self.start_box, self.stop_box = self._number_box(), self._number_box()
        self.count_box = QSpinBox()
        self.count_box.setRange(1, 99)
        self.count_box.setSuffix(tr(" values"))
        start, stop, count = default_range(spec, current)
        self.set_range(start, stop, count)
        self.count_box.valueChanged.connect(self.changed)
        for text, widget in (
            (tr("from"), self.start_box),
            (tr("to"), self.stop_box),
            ("", self.count_box),
        ):
            if text:
                range_layout.addWidget(QLabel(text))
            range_layout.addWidget(widget, 1)
        self.choices_list = QListWidget()
        self.choices_list.setMaximumHeight(110)
        self.choices_list.setMinimumWidth(120)
        ticked = default_choices(spec, current)
        for choice in choices_of(spec):
            item = QListWidgetItem(spec.choice_text(choice))
            item.setData(Qt.ItemDataRole.UserRole, choice)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if choice in ticked else Qt.CheckState.Unchecked
            )
            self.choices_list.addItem(item)
        self.choices_list.itemChanged.connect(lambda _item: self.changed.emit())
        self.remove_button = QToolButton()
        self.remove_button.setIcon(icon("delete", palette))
        self.remove_button.setToolTip(tr("Stop varying this setting"))
        self.remove_button.clicked.connect(self.removeRequested)
        layout.addWidget(self.label)
        layout.addWidget(self.mode_box)
        for page in (self.values_edit, self.range_box, self.choices_list):
            layout.addWidget(page, 1)
        layout.addWidget(self.remove_button, 0, Qt.AlignmentFlag.AlignTop)
        self.mode_box.currentIndexChanged.connect(self._mode_changed)
        self._mode_changed()

    def _number_box(self) -> QDoubleSpinBox:
        box = QDoubleSpinBox()
        box.setDecimals(0 if self.spec.kind == "int" else 3)
        box.setRange(
            self.spec.minimum if self.spec.minimum is not None else -1e9,
            self.spec.maximum if self.spec.maximum is not None else 1e9,
        )
        box.setSingleStep(1 if self.spec.kind == "int" else 0.1)
        box.setMinimumWidth(70)
        box.valueChanged.connect(self.changed)
        return box

    @property
    def mode(self) -> Mode:
        """How the values are given."""
        mode: Mode = self.mode_box.currentData()
        return mode

    def set_mode(self, mode: Mode) -> None:
        """Switch to ``values``, ``range`` or ``choices`` (if the setting offers it)."""
        index = self.mode_box.findData(mode)
        if index < 0:
            raise ValueError(tr("{key} cannot be varied as {mode}", key=self.spec.key, mode=mode))
        self.mode_box.setCurrentIndex(index)

    def _mode_changed(self) -> None:
        shown = {"values": self.values_edit, "range": self.range_box}.get(
            self.mode, self.choices_list
        )
        for widget in (self.values_edit, self.range_box, self.choices_list):
            widget.setVisible(widget is shown)
        if shown is self.choices_list:
            ticked = [
                self.choices_list.item(i)
                for i in range(self.choices_list.count())
                if self.choices_list.item(i).checkState() == Qt.CheckState.Checked
            ]
            if ticked:
                self.choices_list.scrollToItem(ticked[0])
        self.changed.emit()

    def set_values(self, values: Sequence[object]) -> None:
        """Show a list of values (``values`` mode)."""
        self.set_mode("values")
        self.values_edit.setText(format_values(values))

    def set_range(self, start: float, stop: float, count: int) -> None:
        """Set the range fields (the mode is not changed)."""
        self.start_box.setValue(start)
        self.stop_box.setValue(stop)
        self.count_box.setValue(count)

    def axis(self) -> Vary:
        """Return the axis as given.

        Raises
        ------
        VariantError
            For values that cannot be read or no value at all.
        """
        key = self.spec.key
        if self.mode == "range":
            start, stop = self.start_box.value(), self.stop_box.value()
            if self.spec.kind == "int":
                return vary_range(key, round(start), round(stop), self.count_box.value())
            return vary_range(key, start, stop, self.count_box.value())
        if self.mode == "choices":
            values = [
                self.choices_list.item(i).data(Qt.ItemDataRole.UserRole)
                for i in range(self.choices_list.count())
                if self.choices_list.item(i).checkState() == Qt.CheckState.Checked
            ]
            if not values:
                raise VariantError(tr("{label}: tick at least one choice", label=self.spec.label))
            return Vary(key, values)
        return Vary(key, parse_values(self.spec.label, self.values_edit.text()))


class VariationsDialog(QDialog):
    """Pick settings and their values; shows count, reuse and time before making the group.

    Parameters
    ----------
    specs : Mapping[str, FieldSpec]
        Settings that can be varied, by dotted key (the Inspector's).
    base : Node
        The step the variants start from.
    cost : CostFunction | None, optional
        Counts the variants already drawn and estimates the time of the
        others (the window's, from the job queue's cache); ``None`` = no estimate.
    keys : Sequence[str], optional
        Settings to start with (a "Vary..." button's key).
    """

    def __init__(
        self,
        specs: Mapping[str, FieldSpec],
        base: Node,
        *,
        cost: CostFunction | None = None,
        keys: Sequence[str] = (),
        palette: Palette = LIGHT,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Try variations"))
        self.specs = dict(specs)
        self.base = base
        self.cost_of = cost
        self._palette = palette
        self._dump = base.draft().model_dump(mode="json")
        self.rows: list[AxisRow] = []
        self.count = 0
        self.cost: PlanCost | None = None
        layout = QVBoxLayout(self)
        intro = QLabel(
            tr(
                "Variants of <b>{base}</b>, one per combination of the values below. They "
                "are drawn in the background as one group; the current step stays.",
                base=base.label or base.id,
            )
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(SPACING_SM)
        rows_widget = QWidget()
        rows_widget.setLayout(self.rows_box)
        self.rows_box.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(rows_widget)
        scroll.setMinimumHeight(220)
        layout.addWidget(scroll, 1)
        add_row = QHBoxLayout()
        self.add_box = QComboBox()
        self.add_box.setEditable(True)
        self.add_box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.add_box.setPlaceholderText(tr("Add a setting..."))
        for key, spec in sorted(self.specs.items(), key=lambda kv: (kv[0] != PFM_KEY, kv[0])):
            self.add_box.addItem(f"{spec.label} ({key})", key)
        self.add_box.setCurrentIndex(-1)
        self.add_button = QPushButton(tr("Add"))
        self.add_button.setIcon(icon("add", palette))
        self.add_button.clicked.connect(self._add_chosen)
        add_row.addWidget(self.add_box, 1)
        add_row.addWidget(self.add_button)
        layout.addLayout(add_row)
        name_row = QHBoxLayout()
        name_row.addWidget(QLabel(tr("Group name")))
        self.name_edit = QLineEdit()
        name_row.addWidget(self.name_edit, 1)
        layout.addLayout(name_row)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.error = QLabel()
        self.error.setProperty("class", "error")
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.make_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.make_button.setText(tr("Make variants"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for key in keys:
            self.add_axis(key)
        self.update_summary()
        self.resize(780, 500)

    # -- rows ----------------------------------------------------------------------

    def add_axis(self, key: str) -> AxisRow:
        """Add a row for a setting (or return its row if it is there already)."""
        for row in self.rows:
            if row.spec.key == key:
                return row
        spec = self.specs.get(key)
        if spec is None:
            raise KeyError(tr("{key} cannot be varied here", key=key))
        current = current_value(self._dump, key)
        row = AxisRow(spec, current, self._palette)
        row.changed.connect(self.update_summary)
        row.removeRequested.connect(lambda: self.remove_axis(row))
        self.rows_box.insertWidget(len(self.rows), row)
        self.rows.append(row)
        self.update_summary()
        return row

    def remove_axis(self, row: AxisRow) -> None:
        """Remove a setting's row."""
        self.rows.remove(row)
        row.setParent(None)
        row.deleteLater()
        self.update_summary()

    def _add_chosen(self) -> None:
        key = self.add_box.currentData()
        if key is None:  # typed text: take the first matching setting
            text = self.add_box.currentText().strip().lower()
            key = next((k for k, spec in self.specs.items() if text and spec.matches(text)), None)
        if key is not None:
            self.add_axis(str(key))
            self.add_box.setCurrentIndex(-1)
            self.add_box.clearEditText()

    # -- the plan ------------------------------------------------------------------

    def axes(self) -> list[Vary]:
        """Return the axes as given.

        Raises
        ------
        VariantError
            For a row whose values cannot be read.
        """
        return [row.axis() for row in self.rows]

    def name(self) -> str:
        """Return the group name: as typed, else the varied settings' labels."""
        typed = self.name_edit.text().strip()
        if typed:
            return typed
        names = ", ".join(row.spec.label.lower() for row in self.rows)
        return tr("vary {settings}", settings=names)

    def update_summary(self) -> None:
        """Count, check and estimate the variants as given; enable Make when valid."""
        self.count, self.cost = 0, None
        self.name_edit.setPlaceholderText(self.name())
        try:
            axes = self.axes()
            if not axes:
                raise VariantError(tr("Add a setting to vary."))
            combos = variant_count(axes)
            if combos > PLAN_LIMIT:
                raise VariantError(
                    tr(
                        "{combos} combinations: too many (at most {plan_limit}).",
                        combos=combos,
                        plan_limit=PLAN_LIMIT,
                    )
                )
            plan = plan_variants(self.base.draft(), axes)
        except VariantError as error:
            self.summary.setText("")
            self.error.setText(str(error))
            self.make_button.setEnabled(False)
            return
        self.count = plan.count
        lines = []
        if self.cost_of is not None:
            self.cost = self.cost_of([variant.project for variant in plan.variants])
            lines.append(cost_text(self.cost))
        else:
            lines.append(trn(plan.count, "{count} variant", "{count} variants"))
        if plan.duplicates:
            lines.append(
                tr("{duplicates} duplicate combination(s) left out", duplicates=plan.duplicates)
            )
        kinds = {step_kind([axis.key]) for axis in axes}
        if len(kinds) > 1:
            order = [k for k in ("image", "draw", "finish") if k in kinds]
            lines.append(
                tr(
                    "each variant is a chain of steps: {kinds}",
                    kinds=tr(", then ").join(map(kind_word, order)),
                )
            )
        if plan.count > DEFAULT_CAP:
            lines.append(
                tr("more than {default_cap}: you will be asked to confirm", default_cap=DEFAULT_CAP)
            )
        self.summary.setText("; ".join(lines) + ".")
        self.error.setText("")
        self.make_button.setEnabled(plan.count > 0)


__all__ = [
    "AxisRow",
    "VariationsDialog",
    "choices_of",
    "default_choices",
    "default_range",
    "default_values",
    "format_values",
    "modes_for",
    "parse_values",
]
