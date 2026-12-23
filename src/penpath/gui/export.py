"""Export dialog and the plot numbers under the canvas (#345).

The dialog writes files from any finished node (the current one, a pinned one
or a variant) with :func:`penpath.core.session.export.export_node`; the
machine profile is chosen here, not as a step. :class:`PlotNumbersLabel`
shows the shown drawing's ink, time, lifts and pens, computed off the GUI
thread.
"""

from __future__ import annotations

import sys
import tempfile
from collections.abc import Callable, Sequence
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QSettings, QStorageInfo, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from penpath.core.profiles import ProfileError, list_profiles, machine_files
from penpath.core.session import Node
from penpath.core.session.export import (
    EXPORT_FORMATS,
    ExportError,
    ExportFormat,
    ExportResult,
    PlotNumbers,
    export_paths,
    file_stem,
    format_duration,
    format_length,
    plot_numbers,
)
from penpath.core.session.sd_card import card_name, is_card, save_to_card
from penpath.gui.history import status_word
from penpath.gui.language import mark, say, tr, trn
from penpath.gui.theme import SPACING_SM

if TYPE_CHECKING:
    from penpath.gui.main_window import MainWindow

PROFILE_KEY = "export/profile"
"""QSettings key of the last machine profile (also used for the plot time on the view)."""
FORMATS_KEY = "export/formats"
FORMAT_LABELS: dict[ExportFormat, str] = {
    "svg": mark("SVG drawing"),
    "gcode": mark("G-code for"),
    "project": mark("Project YAML + command line"),
}


def numbers_text(value: PlotNumbers) -> str:
    """Return the numbers in one line, as :meth:`PlotNumbers.text`, in the app's language."""
    parts = [tr("ink {length}", length=format_length(value.ink_mm))]
    if value.seconds is not None:
        parts.append(
            tr(
                "{time} on {machine}",
                time=format_duration(value.seconds),
                machine=value.profile,
            )
        )
    lifts = trn(value.lifts, "{count} lift", "{count} lifts")
    pens = trn(len(value.pens), "{count} pen", "{count} pens")
    parts.extend((lifts, pens))
    return " · ".join(parts)


def saved_profile(settings: QSettings | None = None) -> str | None:
    """Return the machine profile chosen last (``None``: never chosen)."""
    value = (settings or QSettings()).value(PROFILE_KEY, None)
    return str(value) if value else None


def profiles() -> list[str]:
    """Machine profiles to choose from (built-in and the user's)."""
    try:
        return list_profiles()
    except ProfileError:  # a broken user profiles file: offer the built-in ones
        return list_profiles(Path(__file__).with_name("no-user-profiles.yaml"))


class _Done(QObject):
    finished = Signal(object, object, object)


class PlotNumbersLabel(QLabel):
    """Status-bar text with the shown drawing's plot numbers.

    :meth:`show_svg` starts the computation on a worker thread; the text
    changes when it is done (unless another drawing was shown meanwhile).
    Results are kept per (file, profile).
    """

    computed = Signal(object)
    """The :class:`PlotNumbers` just shown (for tests and the tooltip)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("class", "muted")
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="penpath-numbers")
        self._done = _Done()
        self._done.finished.connect(self._finished)
        self._cache: dict[tuple[str, float, str | None], PlotNumbers | str] = {}
        self._wanted: tuple[str, float, str | None] | None = None
        self._closed = False
        self.numbers: PlotNumbers | None = None

    def show_svg(self, svg: Path | None, profile: str | None, *, draft: bool = False) -> None:
        """Show the numbers of ``svg`` (``None`` or a draft: clear them)."""
        self.numbers = None
        if self._closed:  # the window has closed: no worker left to measure
            return
        if svg is None or draft or svg.suffix.lower() != ".svg" or not svg.is_file():
            self._wanted = None
            self.setText(tr("draft preview") if draft else "")
            self.setToolTip("")
            return
        key = (str(svg), svg.stat().st_mtime, profile)
        self._wanted = key
        if key in self._cache:
            self._put(self._cache[key])
            return
        self.setText(tr("measuring the drawing..."))
        future = self._pool.submit(plot_numbers, svg, profile=profile)
        future.add_done_callback(lambda f: self._done.finished.emit(key, f, None))

    def _finished(
        self, key: tuple[str, float, str | None], future: Future[PlotNumbers], _: object
    ) -> None:
        if future.cancelled():
            return
        try:
            value: PlotNumbers | str = future.result()
        except CancelledError:
            return
        except (ExportError, OSError, ValueError) as error:
            value = str(error)
        self._cache[key] = value
        if key == self._wanted:
            self._put(value)

    def _put(self, value: PlotNumbers | str) -> None:
        if isinstance(value, str):
            self.setText(value)
            self.setToolTip("")
            return
        self.numbers = value
        warn = " · ⚠ " + trn(len(value.warnings), "{count} bed warning", "{count} bed warnings")
        self.setText(numbers_text(value) + (warn if value.warnings else ""))
        tip = [
            tr("pens: {names}", names=", ".join(value.pens) or tr("none")),
            tr("strokes: {strokes}", strokes=value.strokes),
        ]
        tip += [tr("pen-up travel: {value:.1f} m", value=value.travel_mm / 1000)]
        if value.profile is None:
            tip.append(tr("plot time: choose a machine profile in File > Export"))
        tip += value.warnings
        self.setToolTip("\n".join(tip))
        self.computed.emit(value)

    def forget(self, profile: str) -> None:
        """Measure again for a machine profile that has changed."""
        self._cache = {key: value for key, value in self._cache.items() if key[2] != profile}

    def close_pool(self) -> None:
        """Stop the worker thread (pending results are dropped, later SVGs ignored).

        Waits for a measurement that is running: it reads an SVG in the cache,
        and Windows can't delete or move a file that is open.
        """
        self._closed = True
        self._pool.shutdown(wait=True, cancel_futures=True)


def find_cards() -> list[Path]:
    """Return the memory cards and USB sticks mounted now that can be written."""
    found = []
    for volume in QStorageInfo.mountedVolumes():
        if not volume.isValid() or not volume.isReady() or volume.isReadOnly():
            continue
        file_system = bytes(volume.fileSystemType().data()).decode(errors="replace")
        root = volume.rootPath()
        if is_card(root, file_system, removable=_removable(root)):
            found.append(Path(root))
    return found


def _removable(root: str) -> bool | None:
    """Return what Windows says about a drive; ``None`` on other systems."""
    if sys.platform != "win32":
        return None
    import ctypes

    return int(ctypes.windll.kernel32.GetDriveTypeW(str(Path(root)))) == 2


def exportable_nodes(window: MainWindow) -> list[Node]:
    """Drawn nodes to export from: the active one first, then pinned and variant nodes."""
    session = window.session
    if session is None:
        return []
    from penpath.gui.main_window import DRAWN_KINDS

    out = [session.active] if session.active.kind in DRAWN_KINDS else []
    for node in session:
        if node.kind in DRAWN_KINDS and node not in out and (node.pinned or node.group):
            out.append(node)
    return [n for n in out if n.project is not None]


class ExportDialog(QDialog):
    """Choose a node, file name, folder, formats and machine profile; export.

    Parameters
    ----------
    window : MainWindow
        The window whose session and job queue are read.
    node_id : str | None, optional
        Node to start on; default the active node.
    """

    def __init__(self, window: MainWindow, node_id: str | None = None) -> None:
        super().__init__(window)
        self.setWindowTitle(tr("Export"))
        self.setMinimumWidth(520)
        self.window_ = window
        self.ask_overwrite: Callable[[Sequence[Path]], bool] = self._ask_overwrite
        """Asks whether existing files may be replaced."""
        self.find_cards: Callable[[], list[Path]] = find_cards
        self.ask_card: Callable[[list[Path]], Path | None] = self._ask_card
        self.ask_card_name: Callable[[Path, str], str | None] = self._ask_card_name
        self._numbers: dict[tuple[str, str | None], PlotNumbers | str] = {}
        settings = QSettings()

        self.node_box = QComboBox()
        self.name_edit = QLineEdit()
        self.folder_edit = QLineEdit(str(window.export_folder()))
        browse = QPushButton(tr("Browse..."))
        browse.setProperty("class", "ghost")
        browse.clicked.connect(self._browse)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(browse)

        saved = settings.value(FORMATS_KEY, ["svg"])
        chosen = (
            [saved]
            if isinstance(saved, str)
            else list(saved or [])
            if isinstance(saved, list)
            else ["svg"]
        )
        self.format_boxes: dict[ExportFormat, QCheckBox] = {}
        formats = QVBoxLayout()
        formats.setSpacing(SPACING_SM)
        self.profile_box = QComboBox()
        self.profile_box.addItems(profiles())
        if (profile := saved_profile(settings)) is not None and profile in profiles():
            self.profile_box.setCurrentText(profile)
        self.new_machine_button = QPushButton(tr("New machine..."))
        self.new_machine_button.setProperty("class", "ghost")
        self.new_machine_button.setToolTip(tr("Set up your own machine by answering questions"))
        self.new_machine_button.clicked.connect(self._new_machine)
        self.edit_machine_button = QPushButton(tr("Change..."))
        self.edit_machine_button.setProperty("class", "ghost")
        self.edit_machine_button.setToolTip(
            tr("Change your answers about this machine (only for machines you set up here)")
        )
        self.edit_machine_button.clicked.connect(
            lambda: window.ask_machine(self.profile_box.currentText())
        )
        for fmt in EXPORT_FORMATS:
            box = QCheckBox(say(FORMAT_LABELS[fmt]))
            box.setChecked(fmt in chosen)
            box.toggled.connect(self._update)
            self.format_boxes[fmt] = box
            if fmt == "gcode":
                row = QHBoxLayout()
                row.addWidget(box)
                row.addWidget(self.profile_box, 1)
                row.addWidget(self.new_machine_button)
                row.addWidget(self.edit_machine_button)
                formats.addLayout(row)
            else:
                formats.addWidget(box)

        self.numbers_label = QLabel()
        self.numbers_label.setWordWrap(True)
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        self.status_label.setProperty("class", "muted")
        self.command_edit = QLineEdit()
        self.command_edit.setReadOnly(True)
        self.command_edit.setPlaceholderText(tr("the command line appears after a project export"))
        copy = QPushButton(tr("Copy"))
        copy.setProperty("class", "ghost")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.command_edit.text()))
        command_row = QHBoxLayout()
        command_row.addWidget(self.command_edit, 1)
        command_row.addWidget(copy)

        form = QFormLayout()
        form.addRow(tr("Step"), self.node_box)
        form.addRow(tr("File name"), self.name_edit)
        form.addRow(tr("Folder"), folder_row)
        form.addRow(tr("Formats"), formats)
        form.addRow(tr("Plot"), self.numbers_label)
        form.addRow(tr("Command"), command_row)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.export_button = self.buttons.addButton(
            tr("Export"), QDialogButtonBox.ButtonRole.AcceptRole
        )
        self.export_button.setProperty("class", "primary")
        self.card_button = self.buttons.addButton(
            tr("Save to SD card..."), QDialogButtonBox.ButtonRole.ActionRole
        )
        self.card_button.setToolTip(
            tr("Write the G-code for the chosen machine to a memory card, with a short name")
        )
        self.card_button.clicked.connect(self.save_to_card)
        self.buttons.accepted.connect(self.export)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.status_label)
        layout.addWidget(self.buttons)

        self._nodes = exportable_nodes(window)
        for node in self._nodes:
            label = node.label or node.id
            if window.session and node.id == window.session.active_id:
                label = tr("{label} (current)", label=label)
            self.node_box.addItem(label, node.id)
        if node_id is not None:
            index = self.node_box.findData(node_id)
            if index < 0 and window.session is not None:
                node = window.session.node(node_id)
                self._nodes.append(node)
                self.node_box.addItem(node.label or node.id, node.id)
                index = self.node_box.count() - 1
            self.node_box.setCurrentIndex(index)
        self.node_box.currentIndexChanged.connect(self._node_changed)
        self.profile_box.currentTextChanged.connect(self._update)
        self._node_changed()

    # -- state ---------------------------------------------------------------------

    @property
    def node_id(self) -> str | None:
        """The node exported."""
        data = self.node_box.currentData()
        return str(data) if data is not None else None

    def formats(self) -> list[ExportFormat]:
        """Return the ticked formats."""
        return [f for f, box in self.format_boxes.items() if box.isChecked()]

    def _node_changed(self) -> None:
        node_id = self.node_id
        if node_id is not None and self.window_.session is not None:
            node = self.window_.session.node(node_id)
            self.name_edit.setText(file_stem(node.label or node.id))
            self.window_.want_full_result(node_id)
        self.command_edit.clear()
        self._update()

    def refresh(self) -> None:
        """Re-check whether the chosen node's drawing is ready (call on job events)."""
        self._update()

    def _new_machine(self) -> None:
        self.window_.ask_machine()

    def use_machine(self, name: str) -> None:
        """Choose a machine that was just set up or changed."""
        self._numbers.clear()
        self.profile_box.blockSignals(True)
        self.profile_box.clear()
        self.profile_box.addItems(profiles())
        self.profile_box.setCurrentText(name)
        self.profile_box.blockSignals(False)
        self.format_boxes["gcode"].setChecked(True)
        self._update()

    def _update(self) -> None:
        """Enable Export when it can run; show the numbers for the chosen profile."""
        node_id = self.node_id
        svg = self.window_.full_svg(node_id) if node_id is not None else None
        ready = svg is not None
        if node_id is None:
            self.status_label.setText(tr("No drawing to export yet: pick a style first."))
        elif not ready:
            status = self.window_.session.node(node_id).status if self.window_.session else ""
            failed = status in ("failed", "cancelled")
            self.status_label.setText(
                tr(
                    "This drawing: {status}. Retry it from the Jobs menu.",
                    status=status_word(status),
                )
                if failed
                else tr("Computing the full drawing... Export is enabled when it is ready.")
            )
        else:
            self.status_label.setText("")
        self.export_button.setEnabled(ready and bool(self.formats()))
        self.card_button.setEnabled(ready)
        self.edit_machine_button.setEnabled(self.profile_box.currentText() in machine_files())
        if svg is None:
            self.numbers_label.setText("")
            return
        key = (str(svg), self.profile_box.currentText() or None)
        if key not in self._numbers:
            try:
                self._numbers[key] = plot_numbers(svg, profile=key[1])
            except ExportError as error:
                self._numbers[key] = str(error)
        numbers = self._numbers[key]
        if isinstance(numbers, str):
            self.numbers_label.setText(numbers)
            return
        lines = [numbers_text(numbers), *(f"⚠ {w}" for w in numbers.warnings)]
        self.numbers_label.setText("\n".join(lines))

    # -- actions -------------------------------------------------------------------

    def export(self) -> ExportResult | None:
        """Write the files; keep the dialog open to show the command (``None``: not done)."""
        node_id = self.node_id
        if node_id is None:
            return None
        folder = Path(self.folder_edit.text()).expanduser()
        name = file_stem(self.name_edit.text() or node_id)
        formats = self.formats()
        existing = [p for p in export_paths(folder, name, formats) if p.exists()]
        if existing and not self.ask_overwrite(existing):
            return None
        profile = self.profile_box.currentText() or None
        try:
            result = self.window_.export_node(
                node_id, folder, name=name, formats=formats, profile=profile, overwrite=True
            )
        except ExportError as error:
            self.status_label.setText(str(error))
            return None
        settings = QSettings()
        settings.setValue(FORMATS_KEY, formats)
        self.command_edit.setText(result.command or "")
        self.status_label.setText(
            tr(
                "Written: {files} in {folder}",
                files=", ".join(p.name for p in result.files),
                folder=folder,
            )
        )
        return result

    def save_to_card(self) -> Path | None:
        """Write the G-code to a memory card (``None``: not done); the card is only added to."""
        node_id = self.node_id
        if node_id is None:
            return None
        cards = self.find_cards()
        if not cards:
            self.status_label.setText(
                tr("No memory card found. Put it in, wait until the computer shows it, and retry.")
            )
            return None
        card = cards[0] if len(cards) == 1 else self.ask_card(cards)
        if card is None:
            return None
        try:
            typed = self.ask_card_name(card, card_name(self.name_edit.text() or node_id, card))
            if typed is None:
                return None
            name = file_stem(typed.strip().removesuffix(".gcode"))
            target = card / f"{name}.gcode"
            if target.exists() and not self.ask_overwrite([target]):
                return None
            with tempfile.TemporaryDirectory(prefix="penpath-card-") as folder:
                made = self.window_.export_node(
                    node_id,
                    folder,
                    name=name,
                    formats=["gcode"],
                    profile=self.profile_box.currentText() or None,
                    overwrite=True,
                )
                saved = save_to_card(made.files[0], card, name, overwrite=True)
        except (ExportError, OSError) as error:
            self.status_label.setText(str(error))
            return None
        self.status_label.setText(
            tr(
                "{file} is on the card ({card}) and was checked. Eject the card before you "
                "take it out.",
                file=saved.name,
                card=card,
            )
        )
        return saved

    def _ask_card(self, cards: list[Path]) -> Path | None:
        text, ok = QInputDialog.getItem(
            self, tr("Save to SD card"), tr("Card:"), [str(c) for c in cards], 0, False
        )
        return Path(text) if ok else None

    def _ask_card_name(self, card: Path, suggested: str) -> str | None:
        text, ok = QInputDialog.getText(
            self,
            tr("Save to SD card"),
            tr("File name on {card} (short names fit the printer's screen):", card=card),
            text=suggested,
        )
        return text if ok and text.strip() else None

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("Export to"), self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)

    def _ask_overwrite(self, existing: Sequence[Path]) -> bool:
        names = "\n".join(p.name for p in existing)
        answer = QMessageBox.question(
            self, tr("Replace files?"), tr("Already there:\n{names}\nReplace them?", names=names)
        )
        return answer == QMessageBox.StandardButton.Yes


__all__ = [
    "FORMATS_KEY",
    "PROFILE_KEY",
    "ExportDialog",
    "PlotNumbersLabel",
    "exportable_nodes",
    "find_cards",
    "profiles",
    "saved_profile",
]
