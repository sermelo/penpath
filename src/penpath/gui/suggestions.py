"""The Suggest dialog: five ways to draw the current picture, best first (#254).

``penpath suggest`` in the window. The picture is measured in the background
(:func:`penpath.core.suggest.suggest`); then each suggestion is a card with a
draft preview, drawn by the job queue, and the reason it suits the photo. *Use*
adds it as a drawing step; ticking several cards and *Try in parallel* makes a
variant group. A suggestion sets the style, its settings and the image settings
(what the command would), and keeps the page, pens, texts and frame.

The dialog stays on the step it was opened on, so using two suggestions gives
two branches of that step, not one on top of the other.
"""

from __future__ import annotations

import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from penpath.core.models import Project
from penpath.core.session import JobEvent, Node
from penpath.core.session.variants import VariantError, with_values
from penpath.core.suggest import Advice, Kind, Need, Suggestion, share_masks
from penpath.gui.gallery import trimmed
from penpath.gui.language import mark, say, tr
from penpath.gui.theme import SPACING_MD, SPACING_SM

if TYPE_CHECKING:
    from penpath.gui.main_window import MainWindow

SUGGEST_PREFIX = "suggest:"
"""Job-queue node ids of the cards' drafts start with this (never a session node id)."""
PICTURE_PX = 200
COLUMNS = 3
CARD_SCALE = 0.707
"""Side of a card's paper relative to the step's: A5 for A4."""

KIND_TEXT: dict[Kind, str] = {
    "person": mark("This looks like a photo of a person."),
    "subject": mark("This looks like a photo with one clear subject."),
    "building": mark("This looks like a building or a street."),
    "scene": mark("This looks like a scene without one clear subject."),
    "graphic": mark("This looks like a picture in flat colours, like a logo."),
}
NEED_TEXT: dict[Need, str] = {
    "grainy": mark("It is grainy: the noise is removed first, and the subject was not looked for."),
    "small": mark("It is small: it is enlarged first."),
    "flat": mark("It is flat: its tones are stretched."),
    "dark": mark("It is dark: the shadows are opened first."),
    "colourful": mark("It is colourful: try a palette of pens afterwards, on the Pens tab."),
}
NO_MODELS = mark("The subject was not looked for, so the suggestions are more general.")
SMALL_NO_MODELS = mark("It is small: it may lack detail.")


def suggestion_title(suggestion: Suggestion) -> str:
    """Name a suggestion: its style, and the background's when it has another."""
    background = suggestion.image.get("background_pfm")
    return f"{suggestion.pfm} + {background}" if background else suggestion.pfm


def draft_project(project: Project) -> Project:
    """Return the project for a card: half the paper's area, without texts or frame.

    Several times faster than the full page, whose fine detail a card can't show
    (``penpath suggest --render`` does the same).
    """
    paper = project.paper
    top, right, bottom, left = (side * CARD_SCALE for side in paper.margins_mm)
    small = paper.model_copy(
        update={
            "width_mm": paper.width_mm * CARD_SCALE,
            "height_mm": paper.height_mm * CARD_SCALE,
            "margin_mm": (top, right, bottom, left),
        }
    )
    return project.model_copy(update={"paper": small, "text": [], "frame": None})


def card_projects(base: Project, advice: Advice, folder: Path) -> list[Project | str]:
    """Return what each card draws, or why it can't. Slow: call it off the GUI thread.

    ``folder`` keeps cut-out photos the cards share while the dialog is open.
    """
    projects: list[Project | str] = []
    for suggestion in advice.suggestions:
        try:
            project = draft_project(with_values(base, suggestion.values()))
        except VariantError as error:
            projects.append(str(error))
        else:
            projects.append(share_masks(project, folder))
    return projects


def advice_text(advice: Advice) -> str:
    """Say what the photo shows and what is done to prepare it."""
    lines = [say(KIND_TEXT[advice.kind])]
    if not advice.models:
        lines.append(say(NO_MODELS))
    for need in advice.needs:
        small_as_is = need == "small" and not advice.models
        lines.append(say(SMALL_NO_MODELS if small_as_is else NEED_TEXT[need]))
    return " ".join(lines)


class SuggestionCard(QFrame):
    """One suggestion: its draft, name, reason, a tick and *Use*."""

    def __init__(self, number: int, suggestion: Suggestion, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.number = number
        self.suggestion = suggestion
        self.setProperty("class", "card")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.image = QLabel(tr("waiting"))
        self.image.setFixedSize(PICTURE_PX, PICTURE_PX)
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setWordWrap(True)
        self.image.setProperty("class", "muted")
        self.tick = QCheckBox(f"{number}. {suggestion_title(suggestion)}")
        reason = say(suggestion.reason)
        self.reason = QLabel(f"{reason[:1].upper()}{reason[1:]}.")
        self.reason.setWordWrap(True)
        self.reason.setProperty("class", "muted")
        self.reason.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.use_button = QPushButton(tr("Use"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING_SM, SPACING_SM, SPACING_SM, SPACING_SM)
        layout.addWidget(self.image, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.tick)
        layout.addWidget(self.reason, 1)
        layout.addWidget(self.use_button)
        self.state = "waiting"
        """``waiting``, ``drawing``, ``ready`` or ``failed``."""

    def set_state(self, state: str, *, preview: Path | None = None, reason: str = "") -> None:
        """Show where the card's draft is."""
        self.state = state
        if preview is not None:
            self.image.setPixmap(trimmed(preview, PICTURE_PX))
        elif state == "failed":
            self.image.setText(tr("failed: {reason}", reason=reason))
        elif state == "drawing":
            self.image.setText(tr("drawing..."))


class SuggestDialog(QDialog):
    """Five suggestions for one step's picture; empty until :meth:`show_advice`.

    Parameters
    ----------
    window : MainWindow
        The window whose session and job queue are used.
    base : Node
        The step the suggestions are for (its project must be valid).
    """

    def __init__(self, window: MainWindow, base: Node) -> None:
        super().__init__(window)
        self.setWindowTitle(tr("Suggestions"))
        self.resize(860, 760)
        self.window_ = window
        self.base = base
        self.advice: Advice | None = None
        self.cards: list[SuggestionCard] = []
        # Removed when the dialog closes; a card still being drawn may hold a file open.
        self._folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.folder = Path(self._folder.name)
        """Pictures the cards share."""

        self.summary = QLabel(tr("Looking at the photo..."))
        self.summary.setWordWrap(True)
        host = QWidget()
        self.grid = QGridLayout(host)
        self.grid.setSpacing(SPACING_MD)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(host)

        self.status = QLabel(
            tr("Your page, pens, texts and frame stay as they are in {node}.", node=self.base_name)
        )
        self.status.setWordWrap(True)
        self.status.setProperty("class", "muted")
        self.parallel_button = QPushButton(tr("Try in parallel"))
        self.parallel_button.clicked.connect(self.try_in_parallel)
        close = QPushButton(tr("Close"))
        close.setProperty("class", "ghost")
        close.clicked.connect(self.close)
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.parallel_button)
        bottom.addWidget(close)

        layout = QVBoxLayout(self)
        layout.addWidget(self.summary)
        layout.addWidget(scroll, 1)
        layout.addLayout(bottom)
        self._update_buttons()

    @property
    def base_name(self) -> str:
        """The step's name, as the history shows it."""
        return self.base.label or self.base.id

    def show_advice(self, advice: Advice, projects: Sequence[Project | str]) -> None:
        """Fill the cards and queue their drafts (from :func:`card_projects`)."""
        self.advice = advice
        self.summary.setText(advice_text(advice))
        for index, (suggestion, project) in enumerate(
            zip(advice.suggestions, projects, strict=True)
        ):
            card = SuggestionCard(index + 1, suggestion)
            card.use_button.clicked.connect(lambda _checked=False, c=card: self.use(c))
            card.tick.toggled.connect(self._update_buttons)
            self.cards.append(card)
            self.grid.addWidget(card, index // COLUMNS, index % COLUMNS)
            self._draw(card, project)

    def show_failure(self, message: str) -> None:
        """Say why there are no suggestions."""
        self.summary.setText(message)

    def _draw(self, card: SuggestionCard, project: Project | str) -> None:
        if isinstance(project, str):
            card.set_state("failed", reason=project)
            card.use_button.setEnabled(False)
            card.tick.setEnabled(False)
            return
        queue = self.window_.queue
        if queue is None:
            return
        card.set_state("drawing")
        node = Node(
            id=f"{SUGGEST_PREFIX}{card.number}",
            parent=self.base.id,
            kind="draw",
            params={},
            project=project,
            label=suggestion_title(card.suggestion),
        )
        queue.submit(node, draft=True)

    def job_event(self, event: JobEvent) -> None:
        """Show a finished (or failed) draft on its card."""
        number = event.node_id.removeprefix(SUGGEST_PREFIX)
        card = next((c for c in self.cards if str(c.number) == number), None)
        if card is None:
            return
        if event.status == "ready" and event.output is not None:
            card.set_state("ready", preview=event.output.preview)
        elif event.status in ("failed", "cancelled"):
            card.set_state("failed", reason=event.message)

    def ticked(self) -> list[SuggestionCard]:
        """Return the ticked cards, best first."""
        return [card for card in self.cards if card.tick.isChecked()]

    def _update_buttons(self) -> None:
        count = len(self.ticked())
        self.parallel_button.setText(
            tr("Try in parallel ({count})", count=count) if count else tr("Try in parallel")
        )
        self.parallel_button.setEnabled(count >= 2)

    def use(self, card: SuggestionCard) -> Node | None:
        """Add a suggestion as a drawing step under the dialog's step and show it."""
        nodes = self.window_.use_suggestions(self.base.id, [card.suggestion])
        return nodes[0] if nodes else None

    def try_in_parallel(self) -> list[Node]:
        """Make a variant group of the ticked suggestions; untick them."""
        nodes = self.window_.use_suggestions(self.base.id, [c.suggestion for c in self.ticked()])
        if nodes:
            for card in self.cards:
                card.tick.setChecked(False)
            self.status.setText(
                tr("{nodes} suggestions added as a variant group.", nodes=len(nodes))
            )
        return nodes

    def closeEvent(self, event: object) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Stop drawing cards."""
        if self.window_.queue is not None:
            for card in self.cards:
                if card.state == "drawing":
                    self.window_.queue.cancel(f"{SUGGEST_PREFIX}{card.number}")
        self._folder.cleanup()
        super().closeEvent(event)  # type: ignore[arg-type]


__all__ = [
    "KIND_TEXT",
    "NEED_TEXT",
    "SUGGEST_PREFIX",
    "SuggestDialog",
    "SuggestionCard",
    "advice_text",
    "card_projects",
    "draft_project",
    "suggestion_title",
]
