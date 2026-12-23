"""The style gallery: every style and preset drawn on the current picture (#347).

An interactive ``penpath compare``: one card per PFM and per preset, each a
draft drawn by the job queue from the active step's project with only the
style changed. Cards are drawn lazily, the visible ones first. Search and a
family filter narrow the grid; a detail pane shows a larger preview and the
description. *Use* adds a drawing step with that style, *Use & edit* puts it
in the Inspector as a draft to tune before Apply, and ticking several cards
then *Try in parallel* makes a variant group (one branch per style).
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import count
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QMouseEvent, QPixmap, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from penpath.core.drawing.registry import get_pfm_description, list_pfms
from penpath.core.models import Project
from penpath.core.session import JobEvent, Node
from penpath.core.session.variants import VariantError, with_values
from penpath.gui.language import mark, say, tr
from penpath.gui.theme import SPACING_MD, SPACING_SM

if TYPE_CHECKING:
    from penpath.gui.main_window import MainWindow

GALLERY_PREFIX = "gallery:"
"""Job-queue node ids of gallery drafts start with this (never a session node id)."""
CARD_PX = 168
DETAIL_PX = 420
ALL_FAMILIES = mark("All families")
OTHER = mark("Other")

FAMILIES: dict[str, tuple[str, ...]] = {
    "contour": (mark("Lines and outlines"),),
    "edge_sketch": (mark("Lines and outlines"),),
    "relief": (mark("Lines and outlines"),),
    "wavefront": (mark("Lines and outlines"),),
    "hatch": (mark("Hatching"),),
    "flow_hatch": (mark("Hatching"),),
    "patch_hatch": (mark("Hatching"),),
    "pen_and_ink": (mark("Hatching"),),
    "regions": (mark("Hatching"),),
    "sketch_lines": (mark("Hatching"),),
    "sketch_squares": (mark("Hatching"),),
    "stipple": (mark("Dots and meshes"),),
    "triangles": (mark("Dots and meshes"),),
    "tsp": (mark("Dots and meshes"), mark("One line")),
    "spiral_sawtooth": (mark("One line"),),
    "squiggle": (mark("One line"),),
}
"""Family (or families) of each style, for the filter; a style not listed is "Other"."""


@dataclass(frozen=True)
class StyleEntry:
    """One card: a style's defaults or one of its presets."""

    id: str
    """What :func:`~penpath.core.session.variants.with_values` takes as ``pfm``."""
    pfm: str
    preset: str | None
    description: str
    families: tuple[str, ...]

    @property
    def title(self) -> str:
        """``flow_hatch`` or ``flow_hatch · single``."""
        if self.preset is None:
            return self.pfm
        short = self.preset.split(":", 1)[-1].removeprefix(f"{self.pfm}_")
        return f"{self.pfm} · {short}"

    def matches(self, text: str, family: str) -> bool:
        """Whether the card passes the search text and the family filter."""
        if family != ALL_FAMILIES and family not in self.families:
            return False
        needle = text.strip().lower()
        return not needle or needle in f"{self.id} {self.title} {self.description}".lower()


def style_entries() -> list[StyleEntry]:
    """Every registered style's defaults, then its presets (as ``penpath compare``)."""
    from penpath.presets import list_sheet_entries

    return [
        StyleEntry(
            id=entry.preset or entry.pfm,
            pfm=entry.pfm,
            preset=entry.preset,
            description=get_pfm_description(entry.pfm),
            families=FAMILIES.get(entry.pfm, (OTHER,)),
        )
        for entry in list_sheet_entries()
    ]


def families() -> list[str]:
    """Return the family filter's choices, in a stable order."""
    seen: dict[str, None] = {}
    for name in list_pfms():
        for family in FAMILIES.get(name, (OTHER,)):
            seen.setdefault(family, None)
    return [ALL_FAMILIES, *seen]


def trimmed(preview: Path, size: int) -> QPixmap:
    """Return a preview cropped to its drawing (the blank page margin left out), scaled."""
    from PIL import Image, ImageOps

    pixmap = QPixmap(str(preview))
    try:
        with Image.open(preview) as image:
            box = ImageOps.invert(image.convert("L")).point(lambda v: 255 if v > 8 else 0).getbbox()
    except OSError:
        box = None
    if box is not None:
        left, top, right, bottom = box
        pad = 4
        rect = QRect(left - pad, top - pad, right - left + 2 * pad, bottom - top + 2 * pad)
        pixmap = pixmap.copy(rect.intersected(pixmap.rect()))
    return pixmap.scaled(
        size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
    )


class StyleCard(QFrame):
    """A card: preview, title, a tick for *Try in parallel*."""

    clicked = Signal(object)
    activated = Signal(object)

    def __init__(self, entry: StyleEntry, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.entry = entry
        self.setProperty("class", "card")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(say(entry.description))
        self.image = QLabel(tr("waiting"))
        self.image.setFixedSize(CARD_PX, CARD_PX)
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setWordWrap(True)
        self.image.setProperty("class", "muted")
        self.tick = QCheckBox(entry.title)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING_SM, SPACING_SM, SPACING_SM, SPACING_SM)
        layout.addWidget(self.image)
        layout.addWidget(self.tick)
        self.state = "waiting"
        """``waiting``, ``drawing``, ``ready`` or ``failed``."""
        self.preview: Path | None = None
        self.reason = ""

    def set_state(self, state: str, *, preview: Path | None = None, reason: str = "") -> None:
        """Show where the card's draft is."""
        self.state = state
        self.reason = reason
        if preview is not None:
            self.preview = preview
            self.image.setPixmap(trimmed(preview, CARD_PX))
        elif state == "failed":
            self.image.setText(tr("failed: {reason}", reason=reason))
        elif state == "drawing":
            self.image.setText(tr("drawing..."))
        else:
            self.image.clear()
            self.image.setText(tr("waiting"))

    def is_visible_in_view(self) -> bool:
        """Whether some of the card shows in the scroll area now."""
        return self.isVisible() and not self.visibleRegion().isEmpty()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Select the card."""
        self.clicked.emit(self.entry)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Use the style."""
        self.activated.emit(self.entry)
        super().mouseDoubleClickEvent(event)


class StyleGallery(QDialog):
    """Every style drawn on the active step's picture.

    Parameters
    ----------
    window : MainWindow
        The window whose session and job queue are used.
    """

    _generations = count(1)

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.setWindowTitle(tr("Style gallery"))
        self.resize(1100, 720)
        self.window_ = window
        self.base: Node | None = None
        self._generation = 0
        self._requested: set[str] = set()
        self.cards: dict[str, StyleCard] = {}
        self.selected: StyleEntry | None = None

        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Search styles"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.family = QComboBox()
        for family in families():
            self.family.addItem(say(family), family)
        self.family.currentTextChanged.connect(self._filter)
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.family)

        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setSpacing(SPACING_MD)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setWidget(self.grid_host)
        self.scroll_area.verticalScrollBar().valueChanged.connect(self._schedule)
        self.scroll_area.viewport().installEventFilter(self)
        self.scroll_area.setMinimumWidth(CARD_PX * 2 + 6 * SPACING_MD)
        for entry in style_entries():
            card = StyleCard(entry)
            card.clicked.connect(self.select)
            card.activated.connect(self.use)
            card.tick.toggled.connect(self._update_buttons)
            self.cards[entry.id] = card

        self.detail_image = QLabel()
        self.detail_image.setMinimumSize(DETAIL_PX // 2, DETAIL_PX // 2)
        self.detail_image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail_title = QLabel(tr("Pick a style"))
        self.detail_title.setProperty("class", "headline-sm")
        self.detail_text = QLabel()
        self.detail_text.setWordWrap(True)
        self.detail_text.setProperty("class", "muted")
        self.use_button = QPushButton(tr("Use"))
        self.use_button.setProperty("class", "primary")
        self.use_button.clicked.connect(lambda: self.selected and self.use(self.selected))
        self.edit_button = QPushButton(tr("Use && edit"))
        self.edit_button.clicked.connect(lambda: self.selected and self.use_and_edit(self.selected))
        buttons = QHBoxLayout()
        buttons.addWidget(self.use_button)
        buttons.addWidget(self.edit_button)
        buttons.addStretch(1)
        detail = QWidget()
        detail.setMaximumWidth(DETAIL_PX + 2 * SPACING_MD)
        detail_layout = QVBoxLayout(detail)
        detail_layout.addWidget(self.detail_image, 1)
        detail_layout.addWidget(self.detail_title)
        detail_layout.addWidget(self.detail_text)
        detail_layout.addLayout(buttons)

        splitter = QSplitter()
        splitter.addWidget(self.scroll_area)
        splitter.addWidget(detail)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        splitter.setSizes([700, DETAIL_PX // 2 + 100])

        self.status = QLabel()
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
        layout.addLayout(top)
        layout.addWidget(splitter, 1)
        layout.addLayout(bottom)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self.request_visible)
        self._columns = 0
        self._layout_cards()
        self.select(None)
        self._update_buttons()
        self.set_base(window.session.active if window.session else None)

    # -- the picture -----------------------------------------------------------------

    def set_base(self, node: Node | None) -> None:
        """Draw the cards for this step's picture (the active step); old drafts are dropped."""
        if node is self.base and node is not None:
            return
        self._cancel_jobs()
        self.base = node
        self._generation = next(self._generations)
        self._requested.clear()
        for card in self.cards.values():
            card.preview = None
            card.set_state("waiting")
        if node is None or node.project is None:
            self.status.setText(
                tr("Open a photo first.") if node is None else tr("This step does not load.")
            )
        else:
            self.status.setText(tr("Styles drawn on {node}.", node=node.label or node.id))
        self.select(self.selected)
        self._schedule()

    def project_for(self, entry: StyleEntry) -> Project:
        """Return the base step's project drawn in ``entry``'s style.

        Raises
        ------
        VariantError
            If the style does not validate on this project.
        """
        if self.base is None or self.base.project is None:
            raise VariantError(tr("no picture to draw on"))
        return with_values(self.base.project, {"pfm": entry.id})

    def node_id(self, entry: StyleEntry) -> str:
        """Return the queue id of a card's draft (changes with the picture)."""
        return f"{GALLERY_PREFIX}{self._generation}:{entry.id}"

    # -- drawing the cards ---------------------------------------------------------------

    def request_visible(self) -> list[str]:
        """Queue drafts of the shown cards not asked for yet; return their ids."""
        queue = self.window_.queue
        if queue is None or self.base is None or self.base.project is None:
            return []
        asked = []
        for entry_id, card in self.cards.items():
            if entry_id in self._requested or not card.is_visible_in_view():
                continue
            self._requested.add(entry_id)
            asked.append(entry_id)
            try:
                project = self.project_for(card.entry)
            except VariantError as error:
                card.set_state("failed", reason=str(error))
                continue
            card.set_state("drawing")
            node = Node(
                id=self.node_id(card.entry),
                parent=self.base.id,
                kind="draw",
                params={},
                project=project,
                label=card.entry.title,
            )
            queue.submit(node, draft=True)
        return asked

    def job_event(self, event: JobEvent) -> None:
        """Show a finished (or failed) draft on its card (events of an old picture are ignored)."""
        prefix = f"{GALLERY_PREFIX}{self._generation}:"
        if not self._generation or not event.node_id.startswith(prefix):
            return
        card = self.cards.get(event.node_id.removeprefix(prefix))
        if card is None:
            return
        if event.status == "ready" and event.output is not None:
            card.set_state("ready", preview=event.output.preview)
            if self.selected is card.entry:
                self.select(card.entry)
        elif event.status in ("failed", "cancelled"):
            card.set_state("failed", reason=event.message)
            self._requested.discard(card.entry.id)

    def _cancel_jobs(self) -> None:
        queue = self.window_.queue
        if queue is None or not self._generation:
            return
        prefix = f"{GALLERY_PREFIX}{self._generation}:"
        self._generation = 0  # the cancel events that follow belong to no picture now
        for entry in list(self._requested):
            queue.cancel(prefix + entry)

    def _schedule(self) -> None:
        self._timer.start()

    # -- the grid ----------------------------------------------------------------------

    def visible_entries(self) -> list[StyleEntry]:
        """Return the cards that pass the search and the family filter, in order."""
        return [
            card.entry
            for card in self.cards.values()
            if card.entry.matches(self.search.text(), str(self.family.currentData()))
        ]

    def _filter(self) -> None:
        self._layout_cards(force=True)
        self._schedule()

    def _layout_cards(self, *, force: bool = False) -> None:
        """Put the passing cards in rows that fit the width."""
        width = max(self.scroll_area.viewport().width(), CARD_PX + 2 * SPACING_MD)
        columns = max(1, width // (CARD_PX + 2 * SPACING_SM + SPACING_MD))
        if columns == self._columns and not force:
            return
        self._columns = columns
        for card in self.cards.values():
            self.grid.removeWidget(card)
            card.hide()
        for index, entry in enumerate(self.visible_entries()):
            card = self.cards[entry.id]
            self.grid.addWidget(card, index // columns, index % columns)
            card.show()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Reflow when the grid's viewport changes size (dialog or splitter)."""
        if watched is self.scroll_area.viewport() and event.type() == QEvent.Type.Resize:
            self._layout_cards()
            self._schedule()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event: QResizeEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Reflow the cards and draw the newly shown ones."""
        super().resizeEvent(event)
        self._layout_cards()
        self._schedule()

    def showEvent(self, event: QShowEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Draw the cards in view once the dialog is on screen."""
        super().showEvent(event)
        self._layout_cards(force=True)
        self._schedule()

    # -- details and actions -----------------------------------------------------------

    def select(self, entry: StyleEntry | None) -> None:
        """Show a card in the detail pane (``None``: nothing picked)."""
        self.selected = entry
        has_base = self.base is not None and self.base.project is not None
        self.use_button.setEnabled(entry is not None and has_base)
        self.edit_button.setEnabled(entry is not None and has_base)
        if entry is None:
            self.detail_title.setText(tr("Pick a style"))
            self.detail_text.setText(tr("Click a card to see it larger; double-click to use it."))
            self.detail_image.clear()
            return
        card = self.cards[entry.id]
        self.detail_title.setText(entry.title)
        families_text = ", ".join(say(f) for f in entry.families)
        lines = [f"{say(entry.description)}."]
        if entry.preset:
            lines.append(tr("Preset {preset} of {style}.", preset=entry.preset, style=entry.pfm))
        lines.append(tr("Family: {families}.", families=families_text))
        self.detail_text.setText("\n".join(lines))
        if card.preview is not None:
            self.detail_image.setPixmap(trimmed(card.preview, DETAIL_PX))
        else:
            self.detail_image.clear()
            self.detail_image.setText(card.reason or tr("the preview is being drawn"))

    def ticked(self) -> list[StyleEntry]:
        """Return the ticked cards, in grid order."""
        return [card.entry for card in self.cards.values() if card.tick.isChecked()]

    def _update_buttons(self) -> None:
        count_ = len(self.ticked())
        self.parallel_button.setText(
            tr("Try in parallel ({count})", count=count_) if count_ else tr("Try in parallel")
        )
        self.parallel_button.setEnabled(count_ >= 2)

    def use(self, entry: StyleEntry) -> Node | None:
        """Add a drawing step in this style under the active step and show it."""
        return self.window_.use_style(entry.id)

    def use_and_edit(self, entry: StyleEntry) -> None:
        """Put the style in the Inspector as a draft (tune it, then Apply)."""
        self.window_.edit_style(entry.id)

    def try_in_parallel(self) -> list[Node]:
        """Make a variant group: one drawing step per ticked style; untick them."""
        ids = [entry.id for entry in self.ticked()]
        nodes = self.window_.try_styles(ids)
        if nodes:
            for card in self.cards.values():
                card.tick.setChecked(False)
            self.status.setText(tr("{nodes} styles added as a variant group.", nodes=len(nodes)))
        return nodes

    def closeEvent(self, event: object) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Stop drawing cards."""
        self._cancel_jobs()
        self._requested.clear()
        super().closeEvent(event)  # type: ignore[arg-type]


__all__ = [
    "ALL_FAMILIES",
    "FAMILIES",
    "GALLERY_PREFIX",
    "StyleCard",
    "StyleEntry",
    "StyleGallery",
    "families",
    "style_entries",
    "trimmed",
]
