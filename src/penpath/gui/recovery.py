"""The upgrade report: steps that no longer load, with Edit and Revert (#346).

Shown when a session opens with steps whose saved settings this penpath no
longer accepts (a setting was removed or changed). Nothing is migrated
silently: each step is listed with the failing keys; *Edit...* makes a fixed
copy of the step from values the user confirms, *Revert* goes to the last
step above it that loads.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from penpath import __version__
from penpath.core.session import SessionError
from penpath.core.session.recovery import raw_value
from penpath.core.session.store import SnapshotProblem
from penpath.gui.language import tr
from penpath.gui.theme import SPACING_SM

if TYPE_CHECKING:
    from penpath.gui.main_window import MainWindow


def repair_text(window: MainWindow, problem: SnapshotProblem) -> str:
    """Return the ``key = value`` lines an Edit starts from: each failing key's saved value."""
    node = window.session.node(problem.node_id) if window.session else None
    lines = []
    for key in problem.keys:
        value = raw_value(node, key) if node is not None else None
        lines.append(f"{key} = {json.dumps(value)}")
    return "\n".join(lines)


def version_note(saved_with: str | None) -> str | None:
    """Return the note for a session saved by another penpath version (``None``: same one)."""
    if saved_with is None or saved_with == __version__:
        return None
    return tr(
        "Saved with penpath {saved_with}; this is {version}. Results are redrawn "
        'when you look at them; the old ones are shown meanwhile, marked "made '
        'with {saved_with}".',
        saved_with=saved_with,
        version=__version__,
    )


class UpgradeReport(QDialog):
    """Lists the steps that no longer load, each with Edit... and Revert.

    Parameters
    ----------
    window : MainWindow
        The window whose session holds the steps.
    problems : list[SnapshotProblem]
        The steps that did not validate (from loading the session).
    saved_with : str | None
        penpath version that saved the session.
    """

    def __init__(
        self, window: MainWindow, problems: list[SnapshotProblem], saved_with: str | None
    ) -> None:
        super().__init__(window)
        self.setWindowTitle(tr("Some steps no longer load"))
        self.setMinimumWidth(560)
        self.window_ = window
        self.ask_values: Callable[[SnapshotProblem], str | None] = self._ask_values
        """Asks for the ``key = value`` lines of a repair (``None``: cancelled)."""
        layout = QVBoxLayout(self)
        note = version_note(saved_with)
        intro = QLabel(
            (note + "\n\n" if note else "")
            + tr(
                "These steps have settings this penpath no longer accepts. Edit makes a "
                "fixed copy of a step (delete a line to leave that setting out); Revert goes "
                "back to the last step above it that loads. Nothing changes on its own."
            )
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.rows: dict[str, tuple[QLabel, QPushButton, QPushButton]] = {}
        for problem in problems:
            node = window.session.node(problem.node_id) if window.session else None
            name = (node.label if node is not None else "") or problem.node_id
            label = QLabel(f"<b>{name}</b>: {', '.join(problem.keys)}<br>{problem.message}")
            label.setWordWrap(True)
            label.setProperty("class", "muted")
            edit = QPushButton(tr("Edit..."))
            edit.clicked.connect(lambda _=False, p=problem: self.edit(p))
            revert = QPushButton(tr("Revert"))
            revert.setProperty("class", "ghost")
            revert.clicked.connect(lambda _=False, p=problem: self.revert(p))
            row = QHBoxLayout()
            row.setSpacing(SPACING_SM)
            row.addWidget(label, 1)
            row.addWidget(edit)
            row.addWidget(revert)
            holder = QWidget()
            holder.setLayout(row)
            layout.addWidget(holder)
            self.rows[problem.node_id] = (label, edit, revert)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setProperty("class", "error")
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def edit(self, problem: SnapshotProblem) -> bool:
        """Ask for values and make the fixed copy; ``False`` if cancelled or still invalid."""
        from penpath.gui.main_window import parse_values

        text = self.ask_values(problem)
        if text is None:
            return False
        try:
            self.window_.repair(problem.node_id, parse_values(text), drop=problem.keys)
        except SessionError as error:
            self.status.setText(str(error))
            return False
        self._done(problem, "repaired")
        return True

    def revert(self, problem: SnapshotProblem) -> None:
        """Go to the last step above the broken one that loads."""
        self.window_.revert(problem.node_id)
        self._done(problem, "reverted")

    def _done(self, problem: SnapshotProblem, what: str) -> None:
        self.status.setText("")
        label, edit, revert = self.rows[problem.node_id]
        edit.setEnabled(False)
        revert.setEnabled(False)
        label.setText(label.text() + f"<br><i>{what}</i>")

    def _ask_values(self, problem: SnapshotProblem) -> str | None:
        text, ok = QInputDialog.getMultiLineText(
            self,
            tr("Edit step"),
            tr("Values for the new copy (key = value; delete a line to leave it out):"),
            repair_text(self.window_, problem),
        )
        return text if ok else None


__all__ = ["UpgradeReport", "repair_text", "version_note"]
