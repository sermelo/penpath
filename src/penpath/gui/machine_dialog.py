"""Set up a machine by answering questions, with a picture that follows them (#451).

The questions, the checks and the profile come from :mod:`penpath.core.machine`,
as for ``penpath machine new``; this only asks. An empty field means "not
answered": penpath's default, shown in grey, is used and the last page says so.
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from penpath.core.machine import (
    Answer,
    MachineAnswerError,
    MachineSetup,
    Note,
    Question,
    answer_text,
    build_machine,
    change_answers,
    parse_answer,
    questions,
)
from penpath.core.machine_files import (
    SavedMachine,
    check_new_name,
    create_machine,
    open_machine,
    replace_machine,
)
from penpath.core.machine_report import read_report
from penpath.core.profiles import InvalidProfileError, MachineProfile, ProfileError
from penpath.gui.language import mark, say, tr
from penpath.gui.theme import SPACING_LG, SPACING_MD, SPACING_SM

PAGES: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    (mark("Your machine"), ("type", "name", "firmware")),
    (
        mark("Size and start"),
        (
            *("bed", "motor_distance", "motor_height", "area"),
            *("origin", "y_away", "homes", "home_code"),
        ),
    ),
    (
        mark("The pen"),
        (
            *("lift", "servo", "servo_up", "servo_down", "up_code", "down_code", "pen_wait"),
            *("z_up", "z_down", "z_speed", "pen_offset", "pen_press", "pause_code"),
        ),
    ),
    (mark("Speed and margin"), ("travel_speed", "draw_speed", "margin")),
)
"""The pages and the questions on each; one without questions for a machine is skipped."""

_EXAMPLES: Final = {"size": "220x220", "point": "-20,-30"}
_EXPECTED: Final = {
    "text": mark("Write a short text here."),
    "choice": mark("Choose one."),
    "yes_no": mark("Choose one."),
    "number": mark("This must be a number."),
    "size": mark("Write two numbers with an x between them, for example 220x220."),
    "point": mark("Write two numbers with a comma between them, for example -20,-30."),
    "code": mark("Write the G-code command here."),
}
# Only to draw the picture before everything is answered; never saved.
_PICTURE_ANSWERS: Final[dict[str, object]] = {
    "name": "picture",
    "firmware": "marlin",
    "homes": False,
    "lift": "servo",
    "servo_up": 30,
    "servo_down": 90,
    "up_code": "M5",
    "down_code": "M3",
    "home_code": "G28",
    "pause_code": "M0",
    "z_up": 5,
    "z_down": 0,
}


def value_text(question: Question, value: Answer) -> str:
    """Return an answer as the window shows it."""
    if isinstance(value, bool):
        return tr("Yes") if value else tr("No")
    if question.kind == "choice":
        return say(dict(question.choices)[str(value)])
    text = answer_text(question, value).replace("\n", "\\n")
    return f"{text} {question.unit}" if question.unit else text


def note_text(note: Note) -> str:
    """Return one of the core's notes in the app's language."""
    return say(note.template).format(**note.values)


def picture_profile(answers: dict[str, object]) -> MachineProfile | None:
    """Return the machine the answers describe so far (``None``: not enough to draw it)."""
    filled = dict(answers)
    while True:
        missing = [q.key for q in questions(filled) if q.required and q.key not in filled]
        if not missing:
            break
        if missing[0] not in _PICTURE_ANSWERS:
            return None
        filled[missing[0]] = _PICTURE_ANSWERS[missing[0]]
    try:
        return build_machine(filled).profile
    except MachineAnswerError:
        return None


class MachinePicture(QWidget):
    """The machine seen from above (a V-plotter: from the front), to scale."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.profile: MachineProfile | None = None
        self.printer = False
        self.setMinimumSize(260, 280)

    def show_machine(self, profile: MachineProfile | None, *, printer: bool) -> None:
        """Draw this machine."""
        self.profile, self.printer = profile, printer
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Draw the bed, the area the pen can use, and the pen, X0 Y0 or motors."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colours = self.palette()
        line, faint = colours.text().color(), colours.mid().color()
        area, strong = QColor(colours.highlight().color()), colours.highlight().color()
        area.setAlpha(60)
        profile = self.profile
        if profile is None:
            painter.setPen(faint)
            painter.drawText(
                self.rect().adjusted(16, 16, -16, -16),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                tr("The machine shows here once its size is known."),
            )
            return
        bed = profile.bed
        width, height = bed.size_mm
        motors = profile.vplotter
        spots = [(0.0, 0.0), (width, height)]
        if motors is not None:
            spots += [motors.left_motor_mm, motors.right_motor_mm]
        x_lo, x_hi = min(x for x, _ in spots), max(x for x, _ in spots)
        y_lo, y_hi = min(y for _, y in spots), max(y for _, y in spots)
        edge = 26.0
        scale = min(
            (self.width() - 2 * edge) / (x_hi - x_lo), (self.height() - 2 * edge) / (y_hi - y_lo)
        )
        left = (self.width() - (x_hi - x_lo) * scale) / 2
        top = (self.height() - (y_hi - y_lo) * scale) / 2

        def at(point: tuple[float, float]) -> QPointF:
            up = y_hi - point[1] if bed.invert_y else point[1] - y_lo
            return QPointF(left + (point[0] - x_lo) * scale, top + up * scale)

        def box(a: tuple[float, float], b: tuple[float, float]) -> QRectF:
            return QRectF(at(a), at(b)).normalized()

        painter.setPen(QPen(line, 1.5))
        painter.drawRect(box((0.0, 0.0), (width, height)))
        painter.setPen(QPen(strong, 1.0, Qt.PenStyle.DashLine))
        painter.setBrush(area)
        painter.drawRect(box(*bed.usable_mm))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if motors is not None:
            start = at(bed.pen_offset_mm)
            painter.setPen(QPen(line, 1.0))
            for motor in (motors.left_motor_mm, motors.right_motor_mm):
                painter.drawLine(at(motor), start)
                painter.drawEllipse(at(motor), 7, 7)
        if self.printer:
            nozzle = (width / 2, height / 2)
            pen = (nozzle[0] + bed.pen_offset_mm[0], nozzle[1] + bed.pen_offset_mm[1])
            painter.setPen(QPen(line, 1.5))
            painter.drawEllipse(at(nozzle), 7, 7)
            painter.drawLine(at(nozzle), at(pen))
            painter.setBrush(strong)
            painter.drawEllipse(at(pen), 4, 4)
        else:
            painter.setPen(QPen(strong, 1.5))
            painter.setBrush(strong)
            painter.drawEllipse(at(bed.pen_offset_mm), 5, 5)


class _Row(QWidget):
    """One question with its field, help and a line for what is wrong."""

    def __init__(self, question: Question, answer: object, *, start: bool) -> None:
        super().__init__()
        self.question = question
        title = QLabel(say(question.text))
        title.setWordWrap(True)
        self.field: QComboBox | QLineEdit
        value = None if answer is None else parse_answer(question, answer)
        if question.kind in ("choice", "yes_no"):
            self.field = self._combo(value)
        else:
            self.field = self._line(value)
        title.setBuddy(self.field)
        self.field.setAccessibleName(title.text())
        self.error = QLabel()
        self.error.setProperty("class", "error")
        self.error.setWordWrap(True)
        self.error.hide()
        line = QHBoxLayout()
        line.addWidget(self.field, 1)
        if question.unit:
            line.addWidget(QLabel(question.unit))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0 if start else SPACING_MD, 0, 0)
        layout.setSpacing(SPACING_SM)
        layout.addWidget(title)
        if question.help:
            hint = QLabel(say(question.help))
            hint.setWordWrap(True)
            hint.setProperty("class", "muted")
            layout.addWidget(hint)
        layout.addLayout(line)
        layout.addWidget(self.error)

    def _combo(self, value: Answer | None) -> QComboBox:
        box = QComboBox()
        question = self.question
        options: list[tuple[str, Answer]] = (
            [(tr("Yes"), True), (tr("No"), False)]
            if question.kind == "yes_no"
            else [(say(label), key) for key, label in question.choices]
        )
        shown = question.default if value is None else value
        if shown is None:
            box.addItem(tr("Choose..."), None)
        for label, data in options:
            box.addItem(label, data)
            if data == shown:
                box.setCurrentIndex(box.count() - 1)
        return box

    def _line(self, value: Answer | None) -> QLineEdit:
        question = self.question
        edit = QLineEdit()
        if value is not None:
            edit.setText(answer_text(question, value).replace("\n", "\\n"))
        if question.default is not None:
            edit.setPlaceholderText(answer_text(question, question.default).replace("\n", "\\n"))
        elif question.kind in _EXAMPLES:
            edit.setPlaceholderText(tr("for example {value}", value=_EXAMPLES[question.kind]))
        return edit

    def raw(self) -> object | None:
        """Return what is in the field; ``None`` when it is empty."""
        if isinstance(self.field, QComboBox):
            data: object = self.field.currentData()
            return data
        text = self.field.text().strip()
        if self.question.kind == "code":
            text = text.replace("\\n", "\n")
        return text or None

    def say_wrong(self, text: str) -> None:
        """Show what is wrong, or nothing."""
        self.error.setText(text)
        self.error.setVisible(bool(text))


class MachineDialog(QDialog):
    """Ask the questions page by page and save the machine.

    Parameters
    ----------
    parent : QWidget | None
        The window it belongs to.
    name : str | None
        A machine made from answers, to change them; ``None`` makes a new one.

    Raises
    ------
    ProfileError
        The machine to change can't be read.
    """

    def __init__(self, parent: QWidget | None = None, name: str | None = None) -> None:
        super().__init__(parent)
        self.saved: SavedMachine | None = None if name is None else open_machine(name)
        self.answers: dict[str, object] = {} if self.saved is None else dict(self.saved.answers)
        self.setup_: MachineSetup | None = None
        self.machine_name: str | None = None
        """The machine saved, once it is."""
        self.confirm_hand_edits = self._confirm_hand_edits
        self.ask_report = self._ask_report
        self.page = 0
        self.rows: dict[str, _Row] = {}
        self._asked: list[Question] = []
        self._building = False

        self.setWindowTitle(
            tr("Set up a machine") if name is None else tr("Change {name}", name=name)
        )
        self.resize(820, 620)
        self.title = QLabel()
        self.title.setProperty("class", "headline-sm")
        self.banner = QLabel()
        self.banner.setProperty("class", "error")
        self.banner.setWordWrap(True)
        self.banner.hide()
        self.fields = QScrollArea()
        self.fields.setWidgetResizable(True)
        self.fields.setFrameShape(QFrame.Shape.NoFrame)
        self.fields.viewport().setAutoFillBackground(False)
        self.fields.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.picture = MachinePicture()
        self.caption = QLabel()
        self.caption.setProperty("class", "muted")
        self.caption.setWordWrap(True)
        side = QVBoxLayout()
        side.addWidget(self.picture, 1)
        side.addWidget(self.caption)
        self.report_button = QPushButton(tr("Paste a report..."))
        self.report_button.setProperty("class", "ghost")
        self.report_button.setAutoDefault(False)
        self.report_button.setToolTip(
            tr("Fill in answers from what the machine says about itself (M115 or $$)")
        )
        self.report_button.clicked.connect(self.paste_report)
        self.found = QLabel()
        self.found.setProperty("class", "muted")
        self.found.setTextFormat(Qt.TextFormat.PlainText)
        self.found.setWordWrap(True)
        self.found.hide()
        head = QHBoxLayout()
        head.addWidget(self.title, 1)
        head.addWidget(self.report_button)
        middle = QHBoxLayout()
        middle.setSpacing(SPACING_LG)
        middle.addWidget(self.fields, 3)
        middle.addLayout(side, 2)

        cancel = QPushButton(tr("Cancel"))
        cancel.setProperty("class", "ghost")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        self.back_button = QPushButton(tr("Back"))
        self.back_button.setAutoDefault(False)
        self.back_button.clicked.connect(self.back)
        self.next_button = QPushButton()
        self.next_button.setProperty("class", "primary")
        self.next_button.setDefault(True)
        self.next_button.clicked.connect(self.next)
        buttons = QHBoxLayout()
        buttons.addWidget(cancel)
        buttons.addStretch(1)
        buttons.addWidget(self.back_button)
        buttons.addWidget(self.next_button)

        layout = QVBoxLayout(self)
        layout.addLayout(head)
        layout.addWidget(self.banner)
        layout.addWidget(self.found)
        layout.addLayout(middle, 1)
        layout.addLayout(buttons)
        self._show_page()

    # -- pages ---------------------------------------------------------------------

    def _questions(self, page: int) -> list[Question]:
        """Return a page's questions for the answers so far (type and name stay as they are)."""
        fixed = () if self.saved is None else ("type", "name")
        asked = {q.key: q for q in questions(self.answers) if q.key not in fixed}
        return [asked[key] for key in PAGES[page][1] if key in asked]

    @property
    def at_end(self) -> bool:
        """Whether the last page, the summary, is shown."""
        return self.page == len(PAGES)

    def _show_page(self) -> None:
        """Make the page's fields again; the answers are kept in ``answers``."""
        self._building = True  # a field that loses the focus while it goes is no answer
        focus = next((key for key, row in self.rows.items() if row.field.hasFocus()), None)
        self.rows = {}
        content = QWidget()
        column = QVBoxLayout(content)
        column.setSpacing(0)
        if self.at_end:
            self._asked = []
            self._fill_summary(column)
        else:
            self._asked = self._questions(self.page)
            for number, question in enumerate(self._asked):
                row = _Row(question, self.answers.get(question.key), start=number == 0)
                self._connect(row)
                self.rows[question.key] = row
                column.addWidget(row)
        column.addStretch(1)
        old = self.fields.takeWidget()
        if old is not None:
            old.hide()
            old.deleteLater()  # it may be the one whose signal brought us here
        self.fields.setWidget(content)
        content.setAutoFillBackground(False)  # setWidget turns it on: grey in both themes
        title = tr("Check and save") if self.at_end else say(PAGES[self.page][0])
        self.title.setText(title)
        self.back_button.setEnabled(self._step(-1) is not None)
        self._show_report_button()
        if self.page:
            self.found.hide()
        self.next_button.setText(tr("Save") if self.at_end else tr("Next"))
        self._building = False
        self._show_picture()
        if self.rows:
            self.rows.get(focus or "", next(iter(self.rows.values()))).field.setFocus()

    def _connect(self, row: _Row) -> None:
        if isinstance(row.field, QComboBox):
            row.field.activated.connect(lambda _index: self._answered(row))
        else:
            row.field.editingFinished.connect(lambda: self._answered(row))

    def _fill_summary(self, column: QVBoxLayout) -> None:
        setup = self.setup_
        assert setup is not None
        parts = [tr("{name} is ready to save.", name=setup.profile.name)]
        if setup.assumed:
            by_key = {q.key: q for q in questions(self.answers)}
            parts.append(tr("Not answered, so penpath's own values are used:"))
            parts += [
                f"  •  {say(by_key[key].text)} {value_text(by_key[key], setup.answers[key])}"
                for key in setup.assumed
            ]
        if setup.notes:
            parts.append(tr("Before the first plot:"))
            parts += [f"  •  {note_text(note)}" for note in setup.notes]
        for number, part in enumerate(parts):
            label = QLabel(part)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            heading = not part.startswith("  •")
            if not heading:
                label.setProperty("class", "muted")
            label.setContentsMargins(0, SPACING_MD if heading and number else 0, 0, SPACING_SM)
            column.addWidget(label)

    def _show_picture(self) -> None:
        profile = picture_profile(self.answers)
        printer = self.answers.get("type") == "printer"
        self.picture.show_machine(profile, printer=printer)
        if profile is None:
            self.caption.setText("")
            return
        (x_lo, y_lo), (x_hi, y_hi) = profile.bed.usable_mm
        size = f"{x_hi - x_lo:.0f} x {y_hi - y_lo:.0f} mm"
        if printer:
            text = tr(
                "Coloured: where the pen can draw, {size}. The ring is the nozzle and the dot is "
                "the pen.",
                size=size,
            )
        elif profile.vplotter is not None:
            text = tr(
                "Coloured: where the pen can draw, {size}. The rings are the motors and the dot is "
                "where the pen starts.",
                size=size,
            )
        else:
            text = tr("Coloured: where the pen can draw, {size}. The dot is X0 Y0.", size=size)
        self.caption.setText(text)

    def _say(self, text: str) -> None:
        """Show a message about the whole page, or none."""
        self.banner.setText(text)
        self.banner.setVisible(bool(text))

    # -- answers -------------------------------------------------------------------

    def _wrong(self, question: Question, raw: object) -> str:
        """Return what is wrong with an answer, or nothing."""
        try:
            value = parse_answer(question, raw)
        except MachineAnswerError:
            text = say(_EXPECTED[question.kind])
            if question.least is not None and question.most is not None:
                limits = tr(
                    "From {least} to {most}.",
                    least=f"{question.least:g}",
                    most=f"{question.most:g}",
                )
                return f"{text} {limits}"
            if question.least is not None:
                return f"{text} {tr('At least {least}.', least=f'{question.least:g}')}"
            return text
        if question.key == "name":
            try:
                check_new_name(str(value))
            except InvalidProfileError:
                return tr("This name is already used, or a file can't be called that.")
            except ProfileError as error:
                return str(error)
        return ""

    def _take(self, row: _Row) -> bool:
        """Read one field into ``answers``; return whether it is right (or empty)."""
        question, raw = row.question, row.raw()
        key = question.key
        if raw is None:
            self.answers.pop(key, None)
            row.say_wrong("")
            return True
        wrong = self._wrong(question, raw)
        row.say_wrong(wrong)
        if wrong:
            self.answers.pop(key, None)
            return False
        value = parse_answer(question, raw)
        before = self.answers.get(key)
        if before is None and value == question.default:
            return True  # a list left on the default is no answer
        if key == "type" and before not in (None, value):  # another kind of machine: start again
            self.answers = {k: v for k, v in self.answers.items() if k == "name"}
            self.found.hide()
        self.answers, _ = change_answers(self.answers, {key: value})
        return True

    def _answered(self, row: _Row) -> None:
        """Follow an answer: other questions may apply now."""
        if self._building or self.rows.get(row.question.key) is not row:
            return
        if self._take(row) and self._questions(self.page) != self._asked:
            self._show_page()
        else:
            self._show_picture()
        self._show_report_button()

    def _step(self, way: int) -> int | None:
        """Return the next page with something on it, or ``None``."""
        page = self.page + way
        while 0 <= page < len(PAGES):
            if self._questions(page):
                return page
            page += way
        return page if page == len(PAGES) else None

    def _read_page(self) -> bool:
        """Read every field; return whether the page is complete."""
        good = True
        for row in list(self.rows.values()):
            good = self._take(row) and good
        if self._questions(self.page) != self._asked:
            self._show_page()
        for key, row in self.rows.items():
            if row.question.required and key not in self.answers and row.error.isHidden():
                row.say_wrong(tr("This one needs an answer."))
                good = False
        return good

    def back(self) -> None:
        """Go one page back; what is typed and right is kept."""
        for row in self.rows.values():
            self._take(row)
        page = self._step(-1)
        if page is not None:
            self._say("")
            self.page = page
            self._show_page()

    def next(self) -> None:
        """Go to the next page when this one is complete; on the last one, save."""
        if self.at_end:
            self.save()
            return
        if not self._read_page():
            return
        self._say("")
        page = self._step(1)
        assert page is not None  # the summary is always there
        if page == len(PAGES):
            try:
                self.setup_ = build_machine(self.answers)
            except MachineAnswerError as error:
                self._show_misfit(error)
                return
        self.page = page
        self._show_page()

    def _show_misfit(self, error: MachineAnswerError) -> None:
        """Go to the answers that don't fit together."""
        for number, (_, keys) in enumerate(PAGES):
            if any(q.key in error.keys for q in self._questions(number) if q.key in keys):
                self.page = number
                self._show_page()
                break
        for key, row in self.rows.items():
            if key in error.keys:
                row.say_wrong(tr("Check this one."))
        self._say(f"{tr('These answers do not fit together.')} {error}")

    # -- the machine's own report ----------------------------------------------------

    def _show_report_button(self) -> None:
        """Offer it on the first page, once the kind says what a report can answer."""
        self.report_button.setVisible(self.page == 0 and "type" in self.answers)

    def paste_report(self) -> None:
        """Fill in what the machine says about itself, and say what that was."""
        for row in self.rows.values():
            self._take(row)
        text = self.ask_report()
        if text is None:
            return
        try:
            report = read_report(text)
        except MachineAnswerError:
            self.found.hide()
            self._say(
                tr(
                    "There is no machine report in this text. Paste everything the machine "
                    "answers to M115 or $$."
                )
            )
            return
        self._say("")
        found = report.answers(str(self.answers["type"]))
        self.answers, _ = change_answers(self.answers, found)
        asked = {question.key: question for question in questions(self.answers)}
        lines = [tr("From the report:") if found else tr("The report answers no question here.")]
        lines += [
            f"  •  {say(asked[key].text)} {value_text(asked[key], value)}"
            for key, value in found.items()
        ]
        lines += [f"  •  {note_text(note)}" for note in report.notes]
        self.found.setText("\n".join(lines))
        self.found.show()
        self._show_page()

    def _ask_report(self) -> str | None:
        """Ask for the text; ``None`` when cancelled."""
        box = QDialog(self)
        box.setWindowTitle(tr("Paste a report"))
        box.resize(520, 380)
        hint = QLabel(
            tr(
                "With the program you use to talk to the machine, send M115 (Marlin, Klipper) or "
                "$$ (GRBL, FluidNC). Paste everything it answers here."
            )
        )
        hint.setWordWrap(True)
        field = QPlainTextEdit()
        field.setAccessibleName(tr("Paste a report"))
        field.setTabChangesFocus(True)
        cancel = QPushButton(tr("Cancel"))
        cancel.setProperty("class", "ghost")
        cancel.clicked.connect(box.reject)
        use = QPushButton(tr("Fill in"))
        use.setProperty("class", "primary")
        use.setDefault(True)
        use.clicked.connect(box.accept)
        buttons = QHBoxLayout()
        buttons.addWidget(cancel)
        buttons.addStretch(1)
        buttons.addWidget(use)
        layout = QVBoxLayout(box)
        layout.addWidget(hint)
        layout.addWidget(field, 1)
        layout.addLayout(buttons)
        answer = box.exec()
        text = field.toPlainText()
        box.deleteLater()
        return text if answer == QDialog.DialogCode.Accepted else None

    # -- saving --------------------------------------------------------------------

    def save(self) -> str | None:
        """Save the machine, close and return its name (``None``: not saved)."""
        setup = self.setup_
        assert setup is not None
        if self.saved is not None and self.saved.by_hand and not self.confirm_hand_edits():
            return None
        try:
            if self.saved is None:
                create_machine(setup)
            else:
                replace_machine(self.saved, setup)
        except ProfileError as error:
            self._say(str(error))
            return None
        self.machine_name = setup.profile.name
        self.accept()
        return self.machine_name

    def _confirm_hand_edits(self) -> bool:
        assert self.saved is not None
        answer = QMessageBox.question(
            self,
            tr("Undo changes made by hand?"),
            tr(
                "{file} was changed by hand, and saving undoes those changes. Save anyway?",
                file=self.saved.path.name,
            ),
        )
        return answer == QMessageBox.StandardButton.Yes


__all__ = ["PAGES", "MachineDialog", "MachinePicture", "note_text", "picture_profile", "value_text"]
