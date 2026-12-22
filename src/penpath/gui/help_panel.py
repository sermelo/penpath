"""The "?" beside a setting and the explanation it opens below it (#427)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from penpath.gui.help_text import TERMS, all_help, picture_file
from penpath.gui.language import tr
from penpath.gui.theme import LIGHT, SPACING_MD, SPACING_SM, SPACING_XS, Palette, icon


def _text(text: str, *, muted: bool = False) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if muted:
        label.setProperty("class", "muted")
    return label


def _value(value: float | bool) -> str:
    if isinstance(value, bool):
        return tr("On") if value else tr("Off")
    return f"{value:g}"


class HelpPanel(QFrame):
    """A setting's explanation; hidden until its "?" is clicked, then open until closed.

    Parameters
    ----------
    short, more : str
        What the setting does, and how to use it.
    key : str
        The setting's name in project files (empty: not shown).
    picture : str
        Name of a before/after picture to show below (empty: none).
    """

    def __init__(self, short: str, more: str = "", key: str = "", picture: str = "") -> None:
        super().__init__()
        self.setProperty("class", "help")
        self._rows = QVBoxLayout(self)
        self._rows.setContentsMargins(SPACING_SM, SPACING_SM, SPACING_SM, SPACING_SM)
        self._rows.setSpacing(SPACING_XS)
        self.texts: list[QLabel] = []
        self.say(short, more, note=tr("In project files: {key}", key=key) if key else "")
        if picture:
            self._add_picture(picture)
        self.setVisible(False)

    def _add_picture(self, name: str) -> None:
        """Show the same part of a photo drawn with a low and a high value."""
        group, setting = name.split(".")
        low, high = (_value(value) for value in all_help()[group][setting].compare)
        pixmap = QPixmap(str(picture_file(name)))
        pixmap.setDevicePixelRatio(2.0)  # sharp on high-resolution screens too
        self.picture = QLabel()
        self.picture.setPixmap(pixmap)
        self.picture.setAccessibleName(
            tr("The same drawing with {low} and with {high}", low=low, high=high)
        )
        captions = QHBoxLayout()
        captions.setSpacing(0)
        half = round(pixmap.deviceIndependentSize().width() / 2)
        for text in (low, high):
            label = _text(text, muted=True)
            label.setFixedWidth(half)  # each under its own drawing
            captions.addWidget(label)
        captions.addStretch(1)
        self._rows.addSpacing(SPACING_XS)
        self._rows.addWidget(self.picture)
        self._rows.addLayout(captions)

    def say(self, short: str, more: str = "", *, note: str = "") -> None:
        """Replace the explanation; ``note`` is small print that can be copied."""
        for label in self.texts:
            self._rows.removeWidget(label)
            label.hide()  # deleted later: until then it would show through
            label.deleteLater()
        self.texts = [_text(text) for text in (short, more) if text]
        if note:
            self.texts.append(_text(note, muted=True))
            self.texts[-1].setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for label in self.texts:
            self._rows.addWidget(label)

    def text(self) -> str:
        """Return everything the panel says."""
        return "\n".join(label.text() for label in self.texts)


class HelpButton(QToolButton):
    """The "?" that opens and closes a panel; F1 in the setting's editor does the same."""

    def __init__(
        self, name: str, panel: HelpPanel, editor: QWidget, palette: Palette = LIGHT
    ) -> None:
        super().__init__()
        self.panel = panel
        self.setProperty("class", "compact")
        self.setCheckable(True)
        self.setIcon(icon("help", palette))
        self.setToolTip(tr("What does this do? (F1)"))
        self.setAccessibleName(tr("Help: {name}", name=name))
        self.toggled.connect(panel.setVisible)
        self.f1 = QShortcut(QKeySequence(Qt.Key.Key_F1), editor)
        self.f1.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.f1.activated.connect(self.toggle)


class WordsDialog(QDialog):
    """Help > Words used here: the terms every user meets, explained."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Words used here"))
        self.resize(480, 560)
        content = QWidget()
        content.setObjectName("scrollPage")
        layout = QVBoxLayout(content)
        layout.setSpacing(SPACING_XS)
        for name, entry in all_help()[TERMS].items():
            title = _text(entry.label or name)
            title.setProperty("class", "headline-sm")
            layout.addWidget(title)
            layout.addWidget(_text(f"{entry.short} {entry.more}".strip()))
            layout.addSpacing(SPACING_MD)
        layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        scroll.viewport().setAutoFillBackground(False)
        outer = QVBoxLayout(self)
        outer.addWidget(scroll)


__all__ = ["HelpButton", "HelpPanel", "WordsDialog"]
