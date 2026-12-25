"""The main window: canvas, History / Inspector / Options docks, menus and the jobs list."""

from __future__ import annotations

import contextlib
import json
import shutil
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from importlib.util import find_spec
from pathlib import Path
from typing import Any, Literal, TypeVar, cast

import yaml
from PySide6.QtCore import QLocale, QObject, QPoint, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDockWidget,
    QFileDialog,
    QInputDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QToolBar,
    QToolButton,
    QWidget,
)

from penpath import __version__
from penpath.core.image.depth_model import ModelError, ModelFile
from penpath.core.image.load import ImageLoadError
from penpath.core.machine import MachineAnswerError
from penpath.core.models import Paper, Project
from penpath.core.preview import PreviewError
from penpath.core.profiles import ProfileError
from penpath.core.resolve import build_project
from penpath.core.session import (
    JobEvent,
    JobQueue,
    Node,
    PlanCost,
    Session,
    SessionError,
    StageCache,
    VariantError,
    Vary,
    apply_event,
    apply_variants,
    create_session,
    disable_step,
    edit_step,
    fix_seed,
    format_size,
    load_session,
    make_variations,
    plan_cost,
    protected_nodes,
    save_session,
)
from penpath.core.session.export import ExportError, ExportFormat, ExportResult, export_node
from penpath.core.session.image_steps import (
    ImageResult,
    apply_result,
    compute,
    current_image,
    download_models,
    erase_params,
    missing_models,
    rerun_input,
    stale_on_path,
    store_rerun,
)
from penpath.core.session.jobs import drawing_from_bytes
from penpath.core.session.parts import check_can_layer, load_groups, store_groups
from penpath.core.session.recovery import (
    LOCK_FILE,
    crashed,
    is_recovery_folder,
    last_valid,
    lock,
    new_recovery_folder,
    open_elsewhere,
    recoverable,
    repair_node,
    unfinished,
    unlock,
)
from penpath.core.session.store import LoadedSession, SnapshotProblem, copy_session
from penpath.core.session.variants import Step, VariantCapError, apply_chains, with_values
from penpath.core.suggest import Advice, Suggestion, suggest
from penpath.gui.canvas import PreviewCanvas
from penpath.gui.compare import CompareView
from penpath.gui.crop_dialog import CropDialog
from penpath.gui.export import PROFILE_KEY, ExportDialog, PlotNumbersLabel, saved_profile
from penpath.gui.fields import step_label
from penpath.gui.gallery import GALLERY_PREFIX, StyleGallery
from penpath.gui.help_panel import WordsDialog
from penpath.gui.history import HistoryPanel, status_word
from penpath.gui.inspector import PALETTE_KEY, Inspector
from penpath.gui.language import (
    LANGUAGE_KEY,
    LANGUAGES,
    SYSTEM,
    current,
    mark,
    resolve,
    say,
    tr,
    trn,
)
from penpath.gui.machine_dialog import MachineDialog
from penpath.gui.mask_editor import MaskEditor, Mode
from penpath.gui.parts_dialog import PartsDialog
from penpath.gui.recovery import UpgradeReport, version_note
from penpath.gui.suggestions import (
    SUGGEST_PREFIX,
    SuggestDialog,
    card_projects,
    suggestion_title,
)
from penpath.gui.tasks import BackgroundTask, TaskBar, TaskControl, download_question
from penpath.gui.text_overlay import Bounds
from penpath.gui.theme import LIGHT, THEMES, Palette, ThemeManager, ThemeName, icon
from penpath.gui.tray import OptionsTray
from penpath.gui.variations import VariationsDialog

PHOTO_FILTER = mark("Pictures (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp);;All files (*)")
DRAWING_FILTER = mark("Drawings (*.svg *.gcode);;All files (*)")
SESSION_SUFFIX = ".penpath"
DRAWN_KINDS = ("draw", "finish")
DRAFT_ID = "draft"
THEME_TEXT: dict[ThemeName, str] = {
    "light": mark("Light"),
    "dark": mark("Dark"),
    "system": mark("System"),
}
"""Job-queue id of the Inspector's draft preview (never a session node id)."""
"""Steps whose node has a drawing to compute (``open`` and ``image`` show a picture)."""
AUTOSAVE_MS = 120_000
"""Autosave interval for changes not saved at once (job statuses); steps save at once."""
OPEN_KEY = "session/open"
"""QSettings key: the session folder open in the window (cleared on a clean close)."""
SaveAnswer = Literal["save", "discard", "cancel"]
RestoreAnswer = Literal["restore", "discard", "later"]
T = TypeVar("T")


def _exec(dialog: QDialog) -> bool:
    """Run a dialog; whether it was accepted."""
    return dialog.exec() == QDialog.DialogCode.Accepted


def parse_values(text: str) -> dict[str, object]:
    """Parse ``key = value`` lines (values in YAML: ``0.5``, ``true``, ``[1, 2]``).

    Raises
    ------
    SessionError
        For a line without ``=`` or a value that is not valid YAML.
    """
    values: dict[str, object] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, raw = line.partition("=")
        if not sep or not key.strip():
            raise SessionError(tr("line {number}: write key = value", number=number))
        try:
            values[key.strip()] = yaml.safe_load(raw.strip()) if raw.strip() else None
        except yaml.YAMLError as e:
            raise SessionError(tr("line {number}: {e}", number=number, e=e)) from e
    return values


class _Events(QObject):
    """Carries job events from the queue's thread to the window's (queued signal)."""

    arrived = Signal(object)


class MainWindow(QMainWindow):
    """penpath's main window.

    The ``open_*``, ``save*`` and node methods do the work without dialogs
    (tests and ``penpath gui PATH`` call them); the menu actions ask first and
    show errors in a message box.

    Parameters
    ----------
    parent : QWidget | None, optional
        Parent widget.
    workers : int | None, optional
        Worker processes of the job queue; default ``cores - 1``.
    use_vpype : bool, optional
        Optimise full results with vpype (when it is installed).
    theme : ThemeManager | None, optional
        The app's look; default one made for the running application (it applies
        the saved choice: light, dark or following the system).
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        workers: int | None = None,
        use_vpype: bool = True,
        theme: ThemeManager | None = None,
    ) -> None:
        super().__init__(parent)
        app = QApplication.instance()
        if theme is None and isinstance(app, QApplication):
            theme = app.findChild(ThemeManager) or ThemeManager(app)
        self.theme = theme
        self.session: Session | None = None
        self.session_folder: Path | None = None
        self.recovery_folder: Path | None = None
        """Where an unsaved session is autosaved (``None`` until it has steps)."""
        self.loaded: LoadedSession | None = None
        """How the open session folder loaded: its problems and penpath version."""
        self.recovered: list[str] = []
        """Nodes queued again after a crash."""
        self._pending = False
        """Changes not written yet (the autosave timer writes them)."""
        self._closed = False
        """Set by :meth:`closeEvent`: job events still on their way are dropped."""
        self.queue: JobQueue | None = None
        self._workers = workers
        self._use_vpype = use_vpype
        self._temp_cache: tempfile.TemporaryDirectory[str] | None = None
        self._cleaning: threading.Thread | None = None
        self._shown: tuple[str, bool] | None = None
        """The node and draft flag whose drawing the canvas shows."""
        self._events = _Events()
        self._events.arrived.connect(self._on_event)
        self.canvas = PreviewCanvas(self)
        self.setCentralWidget(self.canvas)
        self.history = HistoryPanel()
        self.history.preview_of = self._preview_of
        self.history.nodeClicked.connect(self.checkout)
        self.history.contextRequested.connect(self._node_menu)
        self.inspector = Inspector()
        self.inspector.draftChanged.connect(self._draft_changed)
        self.inspector.applyRequested.connect(self.apply_draft)
        self.inspector.imageStepRequested.connect(self._image_step_clicked)
        self.inspector.editorRequested.connect(self._editor_clicked)
        self.inspector.varyRequested.connect(lambda key: self.open_variations(keys=[key]))
        self.inspector.textsShown.connect(self.show_texts)
        self.canvas.texts.edited.connect(self.inspector.edit_text)
        self._draft: Node | None = None
        """The draft being previewed (not in the session)."""
        self._draft_job: int | None = None
        self.ask_leave: Callable[[], str] = self._ask_leave
        """Asks what to do with a draft when leaving the step: apply, discard or stay."""
        self.ask_save: Callable[[], SaveAnswer] = self._ask_save
        """Asks what to do with an unsaved session's steps: save, discard or cancel."""
        self.ask_restore: Callable[[Path], RestoreAnswer] = self._ask_restore
        """Asks whether to restore a session left open by a crash."""
        self.ask_download: Callable[[list[ModelFile]], bool] = self._ask_download
        """Asks whether to download missing model files (name, size, licence shown)."""
        self.task: BackgroundTask | None = None
        """The image step, rerun or download running in the background, if any."""
        self.run_dialog: Callable[[QDialog], bool] = _exec
        """Runs a modal dialog (editor, variations); ``True`` when accepted (tests replace it)."""
        self.autosave_timer = QTimer(self)
        self.autosave_timer.setInterval(AUTOSAVE_MS)
        self.autosave_timer.timeout.connect(self._autosave_tick)
        self.autosave_timer.start()
        self.options = OptionsTray()
        self.options.preview_of = self._preview_of
        self.options.nodeClicked.connect(self.checkout)
        self.options.contextRequested.connect(self._node_menu)
        self.history_dock = self._dock(
            "history", tr("History"), self.history, Qt.DockWidgetArea.LeftDockWidgetArea
        )
        self.inspector_dock = self._dock(
            "inspector", tr("Inspector"), self.inspector, Qt.DockWidgetArea.RightDockWidgetArea
        )
        self.options_dock = self._dock(
            "options", tr("Options"), self.options, Qt.DockWidgetArea.BottomDockWidgetArea
        )
        self.layers_menu = QMenu(tr("&Layers"), self)
        self.travel_action = QAction(tr("Show &travel"), self, checkable=True)
        self.travel_action.toggled.connect(self.canvas.set_travel)
        self.jobs_menu = QMenu(tr("Jobs"), self)
        self.jobs_menu.aboutToShow.connect(self._fill_jobs)
        self.jobs_button = QToolButton(self)
        self.jobs_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.jobs_button.setMenu(self.jobs_menu)
        self.jobs_button.setText(tr("Jobs"))
        self._menus()
        if self.theme is not None:
            self.theme.changed.connect(self._apply_palette)
            self._apply_palette(self.theme.palette)
        self.canvas.zoomChanged.connect(self._show_zoom)
        self.plot_numbers = PlotNumbersLabel(self)
        self.statusBar().addPermanentWidget(self.plot_numbers)
        self.task_bar = TaskBar(self)
        self.statusBar().addPermanentWidget(self.task_bar)
        self.export_dialog: ExportDialog | None = None
        self.gallery: StyleGallery | None = None
        self.suggestions: SuggestDialog | None = None
        self.compare: CompareView | None = None
        self.ask_many: Callable[[int], bool] = self._ask_many
        """Asks whether to make more variants than the cap (12) at once."""
        self.resize(1200, 800)
        self._update_title()

    # -- opening and saving (no dialogs) -------------------------------------------

    def open_photo(self, path: str | Path) -> None:
        """Start an unsaved session on a photo and show it.

        Raises
        ------
        ImageLoadError
            If the file is not a picture penpath can read.
        """
        path = Path(path).resolve()
        self.canvas.show_photo(path)
        self._set_session(Session(build_project(path), params={"photo": path.name}), None)

    def open_session(self, folder: str | Path, *, force: bool = False) -> list[str]:
        """Load a session folder and show its active node; return its snapshot problems.

        A folder left open by a penpath that stopped without closing is
        restored: the jobs that were queued or running are queued again
        (:attr:`recovered`). A recovery folder (an unsaved session) opens
        unsaved, as it was.

        Raises
        ------
        SessionError
            If the folder holds no readable session, or (without ``force``)
            another running penpath has it open.
        """
        folder = Path(folder)
        other = open_elsewhere(folder)
        if other is not None and not force:
            raise SessionError(
                tr(
                    "{name} is open in another penpath (process {pid} on {host}, since {since})",
                    name=folder.name,
                    pid=other.pid,
                    host=other.host,
                    since=other.since,
                )
            )
        was_crashed = crashed(folder)
        loaded = load_session(folder)
        if is_recovery_folder(folder):
            self._set_session(loaded.session, None, recovery=folder)
        else:
            self._set_session(loaded.session, folder)
        self.loaded = loaded
        self.recovered = []
        if was_crashed:
            for node in unfinished(loaded.session):
                node.status = "new"
                self.recovered.append(node.id)
            self.history.refresh()
            self.options.refresh()
        self.show_node(loaded.session.active_id)
        if self.queue is not None:
            for node_id in self.recovered:
                self.queue.submit(loaded.session.node(node_id))
        notes = []
        if was_crashed:
            count = len(self.recovered)
            notes.append(
                trn(
                    count,
                    "restored after a crash; {count} job queued again",
                    "restored after a crash; {count} jobs queued again",
                )
            )
        if (note := version_note(loaded.saved_with)) is not None:
            notes.append(note)
        if notes:
            self.statusBar().showMessage("; ".join(notes))
        return [f"{p.node_id}: {p.message}" for p in loaded.problems]

    def open_drawing(self, path: str | Path) -> None:
        """Show an SVG or a penpath G-code file as a simulated plot.

        Raises
        ------
        PreviewError
            If the file cannot be rendered.
        """
        self.canvas.show_drawing(path)
        self._shown = None
        self.plot_numbers.show_svg(Path(path), saved_profile())
        self._fill_layers()
        self._update_title(Path(path).name)

    def save_session_as(self, folder: str | Path) -> Path:
        """Save the open session into a new folder (``NAME.penpath``) and keep using it.

        Raises
        ------
        SessionError
            If there is no session, or the folder already holds files.
        """
        if self.session is None:
            raise SessionError(tr("nothing to save: open a photo first"))
        folder = Path(folder)
        if folder.suffix != SESSION_SUFFIX:
            folder = folder.with_name(folder.name + SESSION_SUFFIX)
        root = self.session.root
        if root.project is None:
            raise SessionError(tr("the session's photo is missing"))
        if len(self.session) == 1 and self.session_folder is None:
            session = create_session(folder, root.project.image.path, project=root.project)
        else:
            source = self.session_folder or self.recovery_folder
            session = copy_session(self.session, folder, from_folder=source).session
        if self.queue is not None and self.queue.cache.folder.is_dir():
            shutil.copytree(self.queue.cache.folder, folder / "cache", dirs_exist_ok=True)
        self._release(discard=True)  # the recovery folder, if any: now saved for real
        self._set_session(session, folder)
        self.show_node(session.active_id)
        return folder

    def save(self) -> Path | None:
        """Save the session into its folder; ``None`` if it has none yet (use save-as)."""
        if self.session is None or self.session_folder is None:
            return None
        save_session(self.session, self.session_folder)
        self._pending = False
        self.clean_cache()
        return self.session_folder

    def autosave(self) -> Path | None:
        """Write the session now: into its folder, or an unsaved one into its recovery folder.

        An unsaved session gets a recovery folder once it has more than the
        photo. Errors are shown in the status bar, never raised (the timer
        tries again). Returns the folder written, if any.
        """
        session = self.session
        if session is None:
            return None
        try:
            if self.session_folder is not None:
                return self.save()
            if self.recovery_folder is None:
                if len(session) == 1:
                    self._pending = False
                    return None
                self.recovery_folder = new_recovery_folder(session)
                self._mark_open(self.recovery_folder)
            else:
                save_session(session, self.recovery_folder)
        except (OSError, SessionError) as error:
            self.statusBar().showMessage(tr("autosave failed: {error}", error=error))
            return None
        self._pending = False
        self._update_title()
        self.clean_cache()
        return self.recovery_folder

    @property
    def unsaved(self) -> bool:
        """Whether closing would lose steps: a session with steps but no folder of its own."""
        return self.session is not None and self.session_folder is None and len(self.session) > 1

    def offer_recovery(self) -> Path | None:
        """Offer to restore a session left open by a crash (the newest); return it if restored."""
        last = QSettings().value(OPEN_KEY, None)
        found = recoverable([Path(str(last))] if last else [])
        if not found:
            return None
        folder = found[0]
        answer = self.ask_restore(folder)
        if answer == "restore":
            problems = self._try(self.open_session, folder)
            if problems is not None and self.loaded is not None and self.loaded.problems:
                self.show_upgrade_report()
            return folder if problems is not None else None
        if answer == "discard":
            if is_recovery_folder(folder):
                shutil.rmtree(folder, ignore_errors=True)
            else:
                (folder / LOCK_FILE).unlink(missing_ok=True)
            if last and Path(str(last)) == folder:
                QSettings().remove(OPEN_KEY)
        return None

    # -- after an upgrade ----------------------------------------------------------

    def repair(
        self, node_id: str, values: dict[str, object], *, drop: list[str] | None = None
    ) -> Node:
        """Make a fixed copy of a step that no longer loads, and show it.

        Raises
        ------
        SessionError
            If the copy still does not validate (nothing is made then).
        """
        node = repair_node(self._session(), node_id, drop=drop, values=values)
        self._tree_changed()
        return node

    def revert(self, node_id: str) -> Node:
        """Go to the last step above a broken one that loads."""
        target = last_valid(self._session(), node_id)
        self.checkout(target.id)
        return target

    def show_upgrade_report(self) -> UpgradeReport | None:
        """Show the steps that did not load, with Edit and Revert (``None`` if there are none)."""
        if self.loaded is None or not self.loaded.problems:
            return None
        report = UpgradeReport(self, self.loaded.problems, self.loaded.saved_with)
        report.show()
        return report

    def problem(self, node_id: str) -> SnapshotProblem | None:
        """Return why a step did not load, if it did not."""
        if self.loaded is None:
            return None
        return next((p for p in self.loaded.problems if p.node_id == node_id), None)

    # -- moving around the tree ----------------------------------------------------

    def checkout(self, node_id: str) -> None:
        """Make a node active and show it (asks first if the Inspector has a draft)."""
        if self.session is None:
            return
        if node_id != self.session.active_id and not self.leave_draft():
            self.history.select_active()
            return
        self.session.checkout(node_id)
        self.history.select_active()
        self.show_node(node_id)

    def undo(self) -> None:
        """Go to the parent step."""
        if self.session is not None and self.leave_draft() and self.session.undo() is not None:
            self.history.select_active()
            self.show_node(self.session.active_id)

    def redo(self) -> None:
        """Go back down the last-used child."""
        if self.session is not None and self.leave_draft() and self.session.redo() is not None:
            self.history.select_active()
            self.show_node(self.session.active_id)

    def show_node(self, node_id: str) -> None:
        """Show a node: its drawing if computed, else its picture while the queue works.

        For a drawing step the draft and the full result are queued (draft first)
        and shown as they arrive.
        """
        if self.session is None:
            return
        node = self.session.node(node_id)
        self._shown = None
        self.plot_numbers.show_svg(None, None)
        if self.gallery is not None:
            self.gallery.set_base(node)
        if self.inspector.base is not node:
            self.inspector.set_base(node)
            self._drop_draft()
        if node.project is None:
            self.canvas.clear()
            self.statusBar().showMessage(f"{node.label or node.id}: {node.problem}")
            return
        if stale_on_path(self.session, node.id):
            self.canvas.show_photo(node.project.image.path)
            self.statusBar().showMessage(
                tr("{node}: an image step above it runs again first", node=node.label or node.id)
            )
            self.rerun_stale(node.id)
            self._fill_layers()
            return
        if self.queue is not None:
            self.queue.set_focus(viewing=node.id, group=node.group)
        if node.kind in DRAWN_KINDS and self.queue is not None:
            for draft in (False, True):
                output = self.queue.result(node, draft=draft)
                if output is not None:
                    self._show_result(node.id, draft, output.svg)
                    if not draft:
                        return
                    break
            if self._shown is None:
                older = self.queue.older_result(node)
                if older is not None:
                    self._show_result(node.id, True, older[0].svg)
                    self.statusBar().showMessage(
                        tr(
                            "made with penpath {older}; redrawing with {version}",
                            older=older[1],
                            version=__version__,
                        )
                    )
            if self._shown is None:
                self.canvas.show_photo(node.project.image.path)
            self.queue.submit(node, draft=True)
            self.queue.submit(node)
        else:
            self.canvas.show_photo(node.project.image.path)
        self._fill_layers()

    # -- the draft (Inspector) ---------------------------------------------------------

    def leave_draft(self) -> bool:
        """Settle a draft before leaving the step: apply, discard or stay (``False``)."""
        if not self.inspector.has_draft:
            return True
        answer = self.ask_leave()
        if answer == "apply":
            return self.apply_draft() is not None
        if answer == "discard":
            self.inspector.discard()
            return True
        return False

    def apply_draft(self) -> Node | None:
        """Record the Inspector's draft as one child step of the active node and show it."""
        if self.session is None or not self.inspector.has_draft:
            return None
        try:
            project = self.inspector.draft_project()
        except VariantError as error:
            self.statusBar().showMessage(str(error))
            return None
        values = dict(self.inspector.values)
        params: dict[str, object] = {"set": {k: v for k, v in values.items() if k != PALETTE_KEY}}
        if PALETTE_KEY in values:
            params["palette"] = values[PALETTE_KEY]
        label = step_label({k: v for k, v in values.items() if k != PALETTE_KEY}) or str(
            values.get(PALETTE_KEY)
        )
        node = self.session.apply(self.inspector.step_kind(), project, params, label=label)  # type: ignore[arg-type]
        self._drop_draft()
        self._tree_changed()
        return node

    def _draft_changed(self, project: Project | None) -> None:
        """Preview a draft at low resolution (``None``: back to the step's own view)."""
        if self.session is None:
            return
        self._drop_draft()
        if project is None:
            self.show_node(self.session.active_id)
            return
        node = Node(
            id=DRAFT_ID,
            parent=self.session.active_id,
            kind=self.inspector.step_kind(),  # type: ignore[arg-type]
            params={},
            # The seed Apply will store (#408), so the preview is the step's drawing.
            project=fix_seed(project),
            label="draft",
        )
        self._draft = node
        if self.queue is None:
            return
        self.queue.set_focus(editing=DRAFT_ID, viewing=DRAFT_ID)
        cached = self.queue.result(node, draft=True)
        if cached is not None:
            self._show_result(DRAFT_ID, True, cached.svg)
            return
        self._draft_job = self.queue.submit(node, draft=True)
        self.statusBar().showMessage(tr("computing the draft preview..."))

    def show_texts(self) -> None:
        """Show the Text tab's texts on the drawing, ready to drag."""
        texts = self.inspector.shown_texts() if self.canvas.source is not None else []
        node = self._draft or (self.inspector.base if texts else None)
        project = node.project if node is not None else None
        paper = (
            project.paper if project is not None else Paper(name="a4", width_mm=210, height_mm=297)
        )
        self.canvas.texts.show_texts(texts, paper, self._ink_box(texts), self.canvas.px_per_mm)

    def _ink_box(self, texts: Sequence[Mapping[str, object]]) -> Bounds | None:
        """Return the shown drawing's ink box, if a text is placed relative to it."""
        if all(text["relative_to"] == "page" for text in texts):
            return None
        node = self._draft or self.inspector.base
        if node is None or self.queue is None:
            return None
        for draft in (True, False):
            output = self.queue.result(node, draft=draft)
            if output is not None and output.drawing is not None:
                return drawing_from_bytes(output.drawing.read_bytes()).ink_box_mm()
        return None

    def _drop_draft(self) -> None:
        """Forget the previewed draft and cancel its job."""
        if self._draft is not None and self.queue is not None:
            self.queue.cancel(DRAFT_ID)
        self._draft = None
        self._draft_job = None

    # -- styles (gallery) --------------------------------------------------------------

    def use_style(self, pfm: str) -> Node | None:
        """Add a drawing step in style ``pfm`` (a PFM id, ``flow_hatch:single``) and show it.

        Returns ``None`` when the Inspector's draft was kept (Stay) or the style
        does not validate (the reason is in the status bar).
        """
        if self.session is None or not self.leave_draft():
            return None
        base = self.session.active
        if base.project is None:
            return None
        try:
            project = with_values(base.project, {"pfm": pfm})
        except VariantError as error:
            self.statusBar().showMessage(str(error))
            return None
        node = self.session.apply("draw", project, {"set": {"pfm": pfm}}, label=pfm)
        self._tree_changed()
        return node

    def edit_style(self, pfm: str) -> None:
        """Put style ``pfm`` in the Inspector as a draft and show its Style tab."""
        if self.session is None or self.session.active.project is None:
            return
        self.inspector.edit("pfm", pfm)
        self.inspector_dock.show()
        self.inspector_dock.raise_()
        for index in range(self.inspector.tabs.count()):
            if self.inspector.tabs.tabText(index).startswith(tr("Style")):
                self.inspector.tabs.setCurrentIndex(index)

    def try_styles(self, pfms: list[str]) -> list[Node]:
        """Make a variant group, one drawing step per style, under the active step; queue it.

        More than the cap (12) asks first (:attr:`ask_many`).
        """
        if self.session is None or not pfms or not self.leave_draft():
            return []
        axes = [Vary("pfm", pfms)]
        name = "styles: " + ", ".join(pfms)
        try:
            group, nodes = apply_variants(self.session, "draw", axes, name=name)
        except VariantCapError:
            if not self.ask_many(len(pfms)):
                return []
            group, nodes = apply_variants(self.session, "draw", axes, name=name, confirm=True)
        except VariantError as error:
            self.statusBar().showMessage(str(error))
            return []
        if self.queue is not None:
            self.queue.submit_group(self.session, group.id)
        self._tree_changed()
        return nodes

    # -- variations -------------------------------------------------------------

    def variation_cost(self, projects: Sequence[Project], base: Node) -> PlanCost:
        """Count the variants already drawn and estimate the others' time (from the cache)."""
        if self.queue is None or base.project is None:
            return PlanCost(len(projects), 0, None)
        return plan_cost(
            projects,
            base.project,
            self.queue.cache,
            use_vpype=self.queue.use_vpype,
            workers=self.queue.max_workers,
        )

    def open_variations(
        self, *, node_id: str | None = None, keys: Sequence[str] = ()
    ) -> list[Node]:
        """Open the variations dialog on a step (default the active one); make what it gives.

        ``keys`` are the settings it starts with (a "Vary..." button's).
        Returns the variants made (none when cancelled).
        """
        if self.session is None or not self.leave_draft():
            return []
        base = self.session.node(node_id or self.session.active_id)
        if base.project is None:
            self.statusBar().showMessage(tr("this step does not load; it cannot be varied"))
            return []
        dialog = VariationsDialog(
            self.inspector.field_specs(),
            base,
            cost=lambda projects: self.variation_cost(projects, base),
            keys=keys,
            palette=self.theme.palette if self.theme is not None else LIGHT,
            parent=self,
        )
        if not self.run_dialog(dialog):
            return []
        return self.make_variations(dialog.axes(), base=base.id, name=dialog.name())

    def make_variations(
        self, axes: Sequence[Vary], *, base: str | None = None, name: str = ""
    ) -> list[Node]:
        """Make a variant group under ``base`` (default the active step) and queue it.

        The active step does not move. More than the cap (12) asks first
        (:attr:`ask_many`); a combination that does not validate is reported in
        the status bar and nothing is made.
        """
        session = self._session()
        try:
            try:
                group, nodes = make_variations(session, axes, base=base, name=name)
            except VariantCapError as error:
                if not self.ask_many(error.count):
                    return []
                group, nodes = make_variations(session, axes, base=base, name=name, confirm=True)
        except VariantError as error:
            self.statusBar().showMessage(str(error))
            return []
        if self.queue is not None:
            self.queue.submit_group(session, group.id)
        self._tree_changed()
        self.statusBar().showMessage(
            tr("{nodes} variants in {name}", nodes=len(nodes), name=group.name), 5000
        )
        return nodes

    def show_gallery(self) -> StyleGallery | None:
        """Open the style gallery (one at a time) on the active step; return it."""
        if self.session is None:
            self.statusBar().showMessage(tr("Open a photo first"))
            return None
        if self.gallery is None:
            self.gallery = StyleGallery(self)
            self.gallery.finished.connect(self._gallery_closed)
        self.gallery.show()
        self.gallery.raise_()
        return self.gallery

    def _gallery_closed(self) -> None:
        self.gallery = None

    # -- suggestions -------------------------------------------------------------------

    def show_suggestions(self) -> SuggestDialog | None:
        """Open the suggestions for the active step's picture; return the dialog.

        The picture is measured in the background. Missing subject models are
        offered for download first; without them the suggestions are more general.
        """
        if self.session is None or self.session.active.project is None:
            self.statusBar().showMessage(tr("Open a photo first"))
            return None
        base = self.session.active
        if self.suggestions is not None:
            if self.suggestions.base is base:
                self.suggestions.raise_()
                return self.suggestions
            self.suggestions.close()
        models = find_spec("onnxruntime") is not None
        missing = [
            model
            for subject in ("people", "any")
            for model in missing_models({"step": "cutout", "subject": subject})
        ]
        if models and missing and not self.ask_download(missing):
            models = False
        project = base.draft()
        dialog = SuggestDialog(self, base)

        def work(control: TaskControl) -> tuple[Advice, list[Project | str]]:
            if models and missing:
                download_models(missing, control.download_progress)
            control.progress(tr("Looking at the photo..."))
            advice = suggest(project.image.path, models=models, download=False)
            control.check()
            return advice, card_projects(project, advice, dialog.folder)

        def show(found: tuple[Advice, list[Project | str]]) -> None:
            if self.suggestions is dialog:  # else it was closed just as the work ended
                dialog.show_advice(*found)

        task = self._run_task(
            work, tr("suggestions"), show, failed=lambda error: dialog.show_failure(str(error))
        )
        if task is None:
            dialog.close()
            return None
        self.suggestions = dialog
        task.cancelled.connect(lambda: dialog.show_failure(tr("Stopped.")))
        dialog.finished.connect(lambda _result: self._suggestions_closed(dialog, task))
        dialog.show()
        return dialog

    def _suggestions_closed(self, dialog: SuggestDialog, task: BackgroundTask) -> None:
        if task.running:
            task.cancel()
        if self.suggestions is dialog:
            self.suggestions = None

    def use_suggestions(self, base_id: str, chosen: Sequence[Suggestion]) -> list[Node]:
        """Add suggestions under a step: one is shown at once, several make a variant group.

        Returns the new steps; none when the Inspector's draft was kept (Stay) or
        the step is gone (the reason is in the status bar).
        """
        session = self.session
        if session is None or not chosen or not self.leave_draft():
            return []
        chains = [[Step("draw", item.values(), suggestion_title(item))] for item in chosen]
        try:
            session.checkout(base_id)
            if len(chosen) == 1:
                step = chains[0][0]
                project = with_values(session.active.draft(), step.values)
                nodes = [
                    session.apply("draw", project, {"set": dict(step.values)}, label=step.label)
                ]
            else:
                name = "suggestions: " + ", ".join(chain[0].label for chain in chains)
                group, nodes = apply_chains(session, chains, name=name)
                if self.queue is not None:
                    self.queue.submit_group(session, group.id)
        except (SessionError, VariantError) as error:
            self.statusBar().showMessage(str(error))
            return []
        self._tree_changed()
        return nodes

    def _ask_many(self, count: int) -> bool:
        answer = QMessageBox.question(
            self,
            tr("Many variants"),
            tr("Make {count} variants? Each one is drawn in the background.", count=count),
        )
        return answer == QMessageBox.StandardButton.Yes

    def image_folder(self) -> Path:
        """Where image steps store their pictures: the session folder, else its recovery folder.

        An unsaved session gets its recovery folder now (Save as copies the
        pictures along).
        """
        session = self._session()
        if self.session_folder is not None:
            return self.session_folder
        if self.recovery_folder is None:
            self.recovery_folder = new_recovery_folder(session)
            self._mark_open(self.recovery_folder)
            self._update_title()
        return self.recovery_folder

    def start_image_step(
        self, params: dict[str, object], *, result: ImageResult | None = None
    ) -> BackgroundTask | None:
        """Run an image step on the active node in the background; its node is added when done.

        Missing model files are offered for download first (``ask_download``).
        With ``result`` (an editor's preview) nothing is computed again.

        Returns
        -------
        BackgroundTask | None
            The running task; ``None`` if nothing was started (another task
            runs, the download was declined, or ``result`` was applied at once).
        """
        session = self._session()
        base = session.active
        if result is not None:
            self._image_step_done(base.id, result)
            return None
        missing = missing_models(params)
        if missing and not self.ask_download(missing):
            return None
        name = str(params.get("step", tr("image step"))).replace("_", " ")

        def work(control: TaskControl) -> ImageResult:
            if missing:
                download_models(missing, control.download_progress)
            control.progress(f"{name}...")
            return compute(current_image(base), params, download=False)

        return self._run_task(work, name, lambda done: self._image_step_done(base.id, done))

    def _image_step_done(self, base_id: str, result: ImageResult) -> None:
        """Add a finished image step under the node it was started on, and show it."""
        session = self.session
        if session is None:
            return
        try:
            session.node(base_id)
        except SessionError:
            self.statusBar().showMessage(tr("the step it was made on was deleted: result dropped"))
            return
        if session.active_id != base_id:
            if not self.leave_draft():
                self.statusBar().showMessage(
                    tr("{label}: not added (draft kept)", label=result.label)
                )
                return
            session.checkout(base_id)
        apply_result(session, self.image_folder(), result)
        self.history.select_active()
        self._tree_changed()

    def _run_task(
        self,
        function: Callable[[TaskControl], object],
        name: str,
        done: Callable[[Any], None],
        failed: Callable[[object], None] | None = None,
    ) -> BackgroundTask | None:
        """Start a background task (one at a time) shown in the status bar.

        ``done`` gets its result, ``failed`` its error. They are connected before
        the task starts, so a quick one can't finish unheard, and before
        :meth:`_task_ended`, which looks at what ``done`` stored.
        """
        if self.task is not None and self.task.running:
            self.statusBar().showMessage(tr("wait: {name} is still running", name=self.task.name))
            return None
        task = BackgroundTask(function, name, self)
        self.task = task
        task.finished.connect(done)
        if failed is not None:
            task.failed.connect(failed)
        task.failed.connect(self._task_failed)
        task.cancelled.connect(
            lambda: self.statusBar().showMessage(tr("{name}: cancelled", name=name), 5000)
        )
        for signal in (task.finished, task.failed, task.cancelled):
            signal.connect(self._task_ended)
        self.task_bar.follow(task)
        task.start()
        return task

    def _task_failed(self, error: object) -> None:
        if isinstance(error, (ImageLoadError, ModelError, SessionError, OSError, ValueError)):
            QMessageBox.warning(self, "penpath", str(error))
        else:
            QMessageBox.critical(self, "penpath", f"{type(error).__name__}: {error}")

    def _task_ended(self, *_args: object) -> None:
        """Continue the reruns of the step being looked at once a task ends."""
        if self.session is not None and stale_on_path(self.session, self.session.active_id):
            QTimer.singleShot(0, self._show_active)

    def _show_active(self) -> None:
        if self.session is not None:
            self.show_node(self.session.active_id)

    def rerun_stale(self, node_id: str) -> BackgroundTask | None:
        """Run the first stale image step on the way to ``node_id`` again, in the background.

        A replay (#338) marks an image step ``stale`` when its input picture
        changed; it is run again when it, or a step below it, is shown or exported.
        """
        session = self._session()
        stale = stale_on_path(session, node_id)
        if not stale:
            return None
        if self.task is not None and self.task.running:
            return None
        node = stale[0]
        image, params = rerun_input(session, node.id)
        missing = missing_models(params)
        if missing and not self.ask_download(missing):
            self.statusBar().showMessage(
                tr("{node}: needs a model to run again", node=node.label or node.id)
            )
            return None
        label = node.label or node.id

        def work(control: TaskControl) -> ImageResult:
            if missing:
                download_models(missing, control.download_progress)
            control.progress(tr("running {label} again...", label=label))
            return compute(image, params, download=False)

        return self._run_task(
            work, tr("rerun {label}", label=label), lambda done: self._rerun_done(node.id, done)
        )

    def _rerun_done(self, node_id: str, result: ImageResult) -> None:
        session = self.session
        if session is None:
            return
        try:
            store_rerun(session, self.image_folder(), node_id, result)
        except SessionError as error:
            self.statusBar().showMessage(str(error))
            return
        self.history.refresh()
        self.autosave()
        if session.active_id in session.delete_plan(node_id):  # it waited for this picture
            QTimer.singleShot(0, self._show_active)
        dialog = self.export_dialog
        if dialog is not None and dialog.isVisible() and dialog.node_id is not None:
            self.want_full_result(dialog.node_id)  # the next stale step, or the drawing

    def open_editor(self, name: str) -> BackgroundTask | None:
        """Open the crop/rotate, cut-out or erase editor on the active picture; apply its step.

        Returns the background task computing the step, if one was started.
        """
        session = self._session()
        if session.active.project is None or not self.leave_draft():
            return None
        image = current_image(session.active)
        dialog: CropDialog | MaskEditor
        if name == "crop":
            dialog = CropDialog(image, self)
        else:
            dialog = MaskEditor(
                image, cast("Mode", name), ask_download=self.ask_download, parent=self
            )
        if not self.run_dialog(dialog):
            return None
        if isinstance(dialog, CropDialog):
            params = dialog.params()
            return self.start_image_step(params) if params is not None else None
        if dialog.mode == "erase":
            params = erase_params(self.image_folder(), dialog.region(), grow=dialog.grow())
            preview = dialog.preview_result()
            result = ImageResult(preview.image, params, "erase") if preview is not None else None
            return self.start_image_step(params, result=result)
        return self.start_image_step(dialog.params(), result=dialog.preview_result())

    def open_parts(self) -> Node | None:
        """Open the parts window on the active step; return the drawing step it made.

        Raises
        ------
        SessionError
            If the step has a setting that parts do not work with, such as several pens.
        """
        session = self._session()
        if session.active.project is None or not self.leave_draft():
            return None
        node = session.active
        project = node.draft()
        check_can_layer(project)
        image = current_image(node)
        saved, problem = None, ""
        try:
            saved = load_groups(session, node, image.size, rest=tr("the rest"))
        except ValueError as error:
            problem = tr("The parts of this step can't be shown: {error}", error=error)
        dialog = PartsDialog(
            image,
            project.pfm.pfm_type,
            main_pen=project.palette[0],
            saved=saved,
            ask_download=self.ask_download,
            parent=self,
        )
        if problem:
            dialog.status.setText(problem)
        else:
            dialog.start()
        if not self.run_dialog(dialog) or dialog.parts is None:
            return None
        made = store_groups(session, self.image_folder(), dialog.parts, dialog.groups)
        self.history.select_active()
        self._tree_changed()
        return made

    def _editor_clicked(self, name: str) -> None:
        if name == "parts":
            self._try(self.open_parts)
        else:
            self._try(self.open_editor, name)

    def _image_step_clicked(self, name: str, kwargs: dict[str, object]) -> None:
        self._try(lambda: self.start_image_step({"step": name, **kwargs}))

    def _ask_download(self, models: list[ModelFile]) -> bool:
        answer = QMessageBox.question(
            self,
            tr("Download models"),
            download_question(models),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _ask_leave(self) -> str:
        box = QMessageBox(self)
        box.setWindowTitle(tr("Unapplied changes"))
        box.setText(tr("The Inspector has changes that are not applied yet."))
        apply = box.addButton(tr("Apply"), QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton(tr("Discard"), QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(tr("Stay"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        return "apply" if clicked is apply else "discard" if clicked is discard else "stay"

    # -- node actions (no dialogs) -------------------------------------------------

    def rename_node(self, node_id: str, label: str) -> None:
        """Rename a node."""
        self._session().set_label(node_id, label)
        self._changed(node_id)

    def set_note(self, node_id: str, note: str) -> None:
        """Attach a note to a node."""
        self._session().set_note(node_id, note)
        self._changed(node_id)

    def toggle_pin(self, node_id: str) -> None:
        """Pin or unpin a node."""
        session = self._session()
        session.pin(node_id, not session.node(node_id).pinned)
        self._changed(node_id)

    def edit_as_branch(self, node_id: str, values: dict[str, object]) -> Node:
        """Edit a step as a new branch (the later steps replayed onto it); show it.

        Raises
        ------
        SessionError
            If a key is unknown or a value invalid (nothing is made then).
        """
        replayed = edit_step(self._session(), node_id, values)
        self._tree_changed()
        return replayed.base

    def disable(self, node_id: str) -> Node:
        """Leave a step out: its later steps are replayed onto its parent; show the result.

        Raises
        ------
        SessionError
            If the steps below cannot be replayed without it.
        """
        disable_step(self._session(), node_id)
        self._tree_changed()
        return self._session().active

    def delete_branch(self, node_id: str, *, force: bool = False) -> list[str]:
        """Delete a node and its branch; their jobs are cancelled and cache entries freed.

        Raises
        ------
        SessionError
            For the root, or a branch with pinned nodes or open groups without ``force``.
        """
        session = self._session()
        doomed = session.delete_plan(node_id)
        if self.queue is not None:
            self.queue.cancel(node_id, session)
        deleted = session.delete(node_id, force=force)
        if self.queue is not None:
            self.queue.cache.forget_nodes(doomed)
        self._tree_changed()  # autosaves, which cleans the cache
        return deleted

    def resolve_group(self, group_id: str) -> list[str]:
        """Resolve a variant group: keep its pinned steps, delete the others (no question).

        Returns the deleted ids. The deleted steps' jobs are cancelled and
        their cache entries freed.

        Raises
        ------
        SessionError
            If a branch to delete holds members of another open group.
        """
        session = self._session()
        if self.queue is not None:
            for node in session.members(group_id):
                if not node.pinned:
                    self.queue.cancel(node.id, session)
        deleted = session.resolve_group(group_id)
        if self.queue is not None:
            self.queue.cache.forget_nodes(deleted)
        self._tree_changed()  # autosaves, which cleans the cache
        return deleted

    def show_compare(self, source: str | None = None) -> CompareView | None:
        """Open the compare view (one at a time) on ``group:ID``, ``pinned`` or ``all``."""
        if self.session is None:
            self.statusBar().showMessage(tr("Open a photo first"))
            return None
        if self.compare is None:
            self.compare = CompareView(self)
            self.compare.finished.connect(self._compare_closed)
        if source is not None:
            self.compare.show_source(source)
        self.compare.show()
        self.compare.raise_()
        return self.compare

    def _compare_closed(self) -> None:
        self.compare = None

    def cancel_node(self, node_id: str) -> None:
        """Cancel a node's jobs and those of the nodes below it."""
        if self.queue is not None and self.session is not None:
            self.queue.cancel(node_id, self.session)

    def retry_node(self, node_id: str) -> None:
        """Queue a failed or cancelled node again."""
        if self.queue is not None:
            node = self._session().node(node_id)
            node.reason = None
            self.queue.submit(node)

    # -- export (no dialogs) -------------------------------------------------------

    def export_folder(self) -> Path:
        """Where exports go by default: the session's ``exports/`` folder, else home."""
        if self.session_folder is not None:
            return self.session_folder / "exports"
        return Path.home()

    def full_svg(self, node_id: str) -> Path | None:
        """Return a node's finished (full, not draft) drawing, if the queue has made it."""
        if self.queue is None or self.session is None:
            return None
        node = self.session.node(node_id)
        if node.kind not in DRAWN_KINDS or node.project is None:
            return None
        if stale_on_path(self.session, node_id):
            return None  # its picture is a placeholder until the stale step runs again
        output = self.queue.result(node)
        return output.svg if output is not None else None

    def want_full_result(self, node_id: str) -> None:
        """Queue a node's full drawing if it is not made yet (export needs it)."""
        if self.queue is None or self.session is None or self.full_svg(node_id) is not None:
            return
        if stale_on_path(self.session, node_id):
            self.rerun_stale(node_id)
            return
        node = self.session.node(node_id)
        if (
            node.kind in DRAWN_KINDS
            and node.project is not None
            and node.status
            not in (
                "queued",
                "running",
                "failed",
            )
        ):
            self.queue.submit(node)

    def export_node(
        self,
        node_id: str,
        folder: str | Path,
        *,
        name: str | None = None,
        formats: tuple[ExportFormat, ...] | list[ExportFormat] = ("svg",),
        profile: str | None = None,
        overwrite: bool = False,
    ) -> ExportResult:
        """Export a node's drawing (SVG, G-code for ``profile``, project YAML) into ``folder``.

        The profile is remembered: the plot time under the canvas uses it.

        Raises
        ------
        ExportError
            If the drawing is not finished yet (it is queued then), or the
            export is refused (see :func:`penpath.core.session.export.export_node`).
        """
        svg = self.full_svg(node_id)
        if svg is None:
            self.want_full_result(node_id)
            raise ExportError(
                tr(
                    "{label} is still being drawn: export when it is ready",
                    label=self._label(node_id),
                )
            )
        result = export_node(
            self._session(),
            node_id,
            svg,
            folder,
            name=name,
            formats=formats,
            profile=profile,
            overwrite=overwrite,
        )
        if profile and "gcode" in formats:
            QSettings().setValue(PROFILE_KEY, profile)
            if self._shown is not None and not self._shown[1] and self.canvas.source is not None:
                self.plot_numbers.show_svg(self.canvas.source, profile)
        return result

    # -- jobs ----------------------------------------------------------------------

    def _start_queue(self) -> None:
        """Start a queue on the session's cache (a temporary one for an unsaved session)."""
        self._stop_queue()
        if self.session_folder is not None:
            folder = self.session_folder / "cache"
        else:
            # Windows cannot delete a file still open (the drawing on screen):
            # leaving one behind in the temp folder must not stop "Save as".
            self._temp_cache = tempfile.TemporaryDirectory(
                prefix="penpath-cache-", ignore_cleanup_errors=True
            )
            folder = Path(self._temp_cache.name)
        self.queue = JobQueue(
            StageCache(folder),
            workers=self._workers,
            use_vpype=self._use_vpype,
            listener=self._events.arrived.emit,
        )

    def kept_nodes(self) -> set[str]:
        """Nodes whose cached results clean-up keeps: protected ones and those with jobs."""
        if self.session is None:
            return set()
        keep = protected_nodes(self.session)
        if self.queue is not None:
            keep.update(node_id for _, node_id, _, _ in self.queue.pending())
        if self._shown is not None:
            keep.add(self._shown[0])
        return keep

    def clean_cache(
        self, *, limit_bytes: int | None = None, wait: bool = False
    ) -> threading.Thread | None:
        """Bring the session's cache down to its limit (2 GiB), off the GUI thread.

        Runs after every save and autosave (so also after a branch is deleted
        or a group resolved) and when the window closes.

        Least recently used results go first; those of :meth:`kept_nodes` stay.
        One clean-up runs at a time: a call while one runs does nothing and
        returns ``None``. ``limit_bytes=0`` removes everything that can be
        rebuilt; ``wait`` blocks until it is done (closing, tests).
        """
        if self.queue is None or (self._cleaning is not None and self._cleaning.is_alive()):
            return None
        cache = self.queue.cache
        keep = self.kept_nodes()

        def run() -> None:
            # A file in use (Windows) or already gone: the next clean-up tries again.
            with contextlib.suppress(OSError):
                cache.clean(keep, limit_bytes=limit_bytes)

        thread = threading.Thread(target=run, name="penpath-cache-clean", daemon=True)
        self._cleaning = thread
        thread.start()
        if wait:
            thread.join()
        return thread

    def ask_clear_cache(self) -> threading.Thread | None:
        """File > Clear cache: say how much can be freed, then free it if confirmed."""
        if self.queue is None:
            self.statusBar().showMessage(tr("No session open: nothing cached."))
            return None
        freeable = self.queue.cache.rebuildable_bytes(self.kept_nodes())
        if freeable == 0:
            self.statusBar().showMessage(tr("Nothing to clear: every cached result is in use."))
            return None
        if not self._ask_clear(freeable):
            return None
        thread = self.clean_cache(limit_bytes=0)
        if thread is not None:
            self.statusBar().showMessage(
                tr("Clearing {freeable} of cached results...", freeable=format_size(freeable))
            )
        return thread

    def _ask_clear(self, freeable: int) -> bool:
        answer = QMessageBox.question(
            self,
            tr("Clear cache"),
            tr(
                "{freeable} can be freed. The results of the active step, pinned steps, "
                "open variant groups and running jobs are kept; anything else is drawn "
                "again when you next look at it.\n\nClear the cache?",
                freeable=format_size(freeable),
            ),
        )
        return answer == QMessageBox.StandardButton.Yes

    def _stop_queue(self) -> None:
        self._wait_cleaning()
        if self.queue is not None:
            self.queue.close()
            self.queue = None
        if self._temp_cache is not None:
            self._temp_cache.cleanup()
            self._temp_cache = None

    def _on_event(self, event: JobEvent) -> None:
        """Apply a job event on the GUI thread: status, progress, and the canvas."""
        if self.session is None or self._closed:
            return
        if event.node_id == DRAFT_ID:
            self._draft_event(event)
            return
        if self.compare is not None and not event.draft:
            self.compare.job_event(event)
        if event.node_id.startswith(GALLERY_PREFIX):
            if self.gallery is not None:
                self.gallery.job_event(event)
            return
        if event.node_id.startswith(SUGGEST_PREFIX):
            if self.suggestions is not None:
                self.suggestions.job_event(event)
            return
        apply_event(self.session, event)
        if not event.draft and event.status != "progress":
            self._pending = True
        if event.status == "progress":
            if not event.draft:
                self.history.set_progress(event.node_id, event.message)
                self.options.set_progress(event.node_id, event.message)
        else:
            self.history.set_progress(event.node_id, None)
            self.options.set_progress(event.node_id, None)
        self._update_jobs_button()
        if self.export_dialog is not None and not event.draft and event.status != "progress":
            self.export_dialog.refresh()
        if event.status != "ready" or event.output is None:
            return
        if event.node_id != self.session.active_id or self._shown == (event.node_id, False):
            return
        self._show_result(event.node_id, event.draft, event.output.svg)
        self.history.update_node(event.node_id)

    def _draft_event(self, event: JobEvent) -> None:
        """Show the draft preview when its (latest) job is done."""
        if self._draft is None or event.job_id != self._draft_job:
            return
        if event.status == "ready" and event.output is not None:
            self._show_result(DRAFT_ID, True, event.output.svg)
            self.statusBar().showMessage(tr("draft preview (Apply to keep it)"))
        elif event.status in ("failed", "cancelled"):
            self.statusBar().showMessage(
                tr(
                    "draft preview {status}: {message}",
                    status=status_word(event.status),
                    message=event.message,
                )
            )

    def _show_result(self, node_id: str, draft: bool, svg: Path) -> None:
        """Put a node's drawing on the canvas, keeping the zoom when it replaces its draft."""
        try:
            self.canvas.show_drawing(svg)
        except PreviewError as error:
            self.statusBar().showMessage(str(error))
            return
        self._shown = (node_id, draft)
        self.show_texts()
        self.plot_numbers.show_svg(svg, saved_profile(), draft=draft)
        self.statusBar().showMessage(tr("draft") if draft else "", 2000)
        self._fill_layers()

    def picture_of(self, node: Node) -> tuple[Path | None, str | None]:
        """Return the best picture of a step and, for an older penpath's result, its version.

        The full drawing's preview, else its draft's, else one made by an
        older penpath (with that version), else the step's photo.
        """
        if self.queue is not None and node.kind in DRAWN_KINDS and node.project is not None:
            for draft in (False, True):
                output = self.queue.result(node, draft=draft)
                if output is not None:
                    return output.preview, None
            older = self.queue.older_result(node)
            if older is not None:
                return older[0].preview, older[1]
        return (node.project.image.path if node.project is not None else None), None

    def _preview_of(self, node: Node) -> Path | None:
        """Return a node's preview image, if the queue has made it."""
        if self.queue is None or node.kind not in DRAWN_KINDS:
            return None
        output = self.queue.result(node) or self.queue.result(node, draft=True)
        return output.preview if output is not None else None

    def _fill_jobs(self) -> None:
        """List running and queued jobs with Cancel, failed nodes with Retry and Details."""
        self.jobs_menu.clear()
        if self.queue is None or self.session is None:
            self.jobs_menu.addAction(tr("No session")).setEnabled(False)
            return
        pending = self.queue.pending()
        for _job, node_id, draft, state in pending:
            label = self._label(node_id)
            if draft:
                label = tr("{label} (draft)", label=label)
            text = tr("Cancel {label}: {state}", label=label, state=status_word(state))
            self.jobs_menu.addAction(text, partial(self.cancel_node, node_id))
        stopped = [n for n in self.session if n.status in ("failed", "cancelled")]
        if pending and stopped:
            self.jobs_menu.addSeparator()
        for node in stopped:
            sub = self.jobs_menu.addMenu(f"{node.label or node.id}: {status_word(node.status)}")
            sub.addAction(tr("Retry"), partial(self.retry_node, node.id))
            sub.addAction(tr("Details"), partial(self._details, node))
        if not pending and not stopped:
            self.jobs_menu.addAction(tr("No jobs")).setEnabled(False)

    def _details(self, node: Node) -> None:
        QMessageBox.information(
            self, node.label or node.id, node.reason or tr("no reason recorded")
        )

    def _update_jobs_button(self) -> None:
        count = len(self.queue.pending()) if self.queue is not None else 0
        self.jobs_button.setText(tr("Jobs ({count})", count=count) if count else tr("Jobs"))

    # -- menus -------------------------------------------------------------------------

    def _menus(self) -> None:
        """Build the File, Edit, View and Help menus and the toolbar."""
        file_menu = self.menuBar().addMenu(tr("&File"))
        self._action(
            file_menu, tr("&Open photo..."), self._ask_photo, QKeySequence.StandardKey.Open
        )
        self._action(file_menu, tr("Open &session..."), self._ask_session, "Ctrl+Shift+O")
        self._action(file_menu, tr("Open &drawing..."), self._ask_drawing, "Ctrl+D")
        file_menu.addSeparator()
        self._action(file_menu, tr("&Save"), self._save_clicked, QKeySequence.StandardKey.Save)
        self._action(
            file_menu, tr("Save &as..."), self._ask_save_as, QKeySequence.StandardKey.SaveAs
        )
        file_menu.addSeparator()
        self.export_action = self._action(file_menu, tr("&Export..."), self.ask_export, "Ctrl+E")
        file_menu.addSeparator()
        self._action(file_menu, tr("Set up a &machine..."), self._ask_new_machine)
        self._action(file_menu, tr("C&lear cache..."), self.ask_clear_cache)
        file_menu.addSeparator()
        self._action(file_menu, tr("&Quit"), self.close, QKeySequence.StandardKey.Quit)

        edit = self.menuBar().addMenu(tr("&Edit"))
        self.undo_action = self._action(edit, tr("&Undo (go to parent)"), self.undo, "Ctrl+Z")
        self.redo_action = self._action(edit, tr("&Redo"), self.redo, "Ctrl+Shift+Z")

        view = self.menuBar().addMenu(tr("&View"))
        self._action(view, tr("Zoom &in"), self.canvas.zoom_in, QKeySequence.StandardKey.ZoomIn)
        self._action(view, tr("Zoom &out"), self.canvas.zoom_out, QKeySequence.StandardKey.ZoomOut)
        self._action(view, tr("&Fit"), self.canvas.fit, "Ctrl+0")
        self._action(view, tr("&Actual size"), self.canvas.actual_size, "Ctrl+1")
        view.addSeparator()
        self.gallery_action = self._action(
            view, tr("Style &gallery..."), self.show_gallery, "Ctrl+G"
        )
        self.suggest_action = self._action(
            view, tr("&Suggest styles..."), self.show_suggestions, "Ctrl+Shift+G"
        )
        self.suggest_action.setToolTip(tr("Suggest five ways to draw this photo, best first"))
        self.compare_action = self._action(
            view, tr("&Compare..."), partial(self.show_compare, None), "Ctrl+K"
        )
        view.addSeparator()
        view.addAction(self.travel_action)
        view.addMenu(self.layers_menu)
        view.addSeparator()
        for dock in (self.history_dock, self.inspector_dock, self.options_dock):
            view.addAction(dock.toggleViewAction())
        view.addSeparator()
        self.theme_menu = view.addMenu(tr("T&heme"))
        self.theme_actions: dict[ThemeName, QAction] = {}
        group = QActionGroup(self)
        for name in THEMES:
            action = QAction(say(THEME_TEXT[name]), self, checkable=True)
            action.setData(name)
            action.triggered.connect(partial(self.set_theme, name))
            group.addAction(action)
            self.theme_menu.addAction(action)
            self.theme_actions[name] = action
        self.theme_menu.setEnabled(self.theme is not None)
        if self.theme is not None:
            self.theme_actions[self.theme.name].setChecked(True)

        self._language_menu(view)

        help_menu = self.menuBar().addMenu(tr("&Help"))
        self._action(help_menu, tr("&Words used here..."), self.show_words)

        toolbar = QToolBar(tr("Main"), self)
        toolbar.setObjectName("main_toolbar")
        toolbar.setMovable(False)
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        toolbar.addAction(self.undo_action)
        toolbar.addAction(self.redo_action)
        toolbar.addSeparator()
        toolbar.addAction(self.export_action)
        toolbar.addAction(self.suggest_action)
        toolbar.addAction(self.gallery_action)
        toolbar.addAction(self.compare_action)
        toolbar.addSeparator()
        toolbar.addWidget(self.jobs_button)
        self.addToolBar(toolbar)
        self._fill_layers()

    def _language_menu(self, view: QMenu) -> None:
        """Add View > Language, with the saved choice ticked."""
        menu = view.addMenu(tr("&Language"))
        saved = str(QSettings().value(LANGUAGE_KEY, SYSTEM))
        self.language_actions: dict[str, QAction] = {}
        group = QActionGroup(self)
        for code, name in {SYSTEM: tr("Same as the computer"), **LANGUAGES}.items():
            action = QAction(name, self, checkable=True)
            action.setChecked(code == (saved if saved in LANGUAGES else SYSTEM))
            action.triggered.connect(partial(self.set_language, code))
            group.addAction(action)
            menu.addAction(action)
            self.language_actions[code] = action

    def set_language(self, choice: str) -> None:
        """Remember the app's language: a code, or ``system``. It changes at the next start."""
        QSettings().setValue(LANGUAGE_KEY, choice)
        self.language_actions[choice].setChecked(True)
        code = resolve(choice, QLocale.system().name())
        if code != current():
            self.statusBar().showMessage(
                tr("Restart penpath to see it in {language}.", language=LANGUAGES[code])
            )
        else:
            self.statusBar().clearMessage()

    def show_words(self) -> WordsDialog:
        """Explain the app's words (style, draft, seed...) in a window that can stay open."""
        dialog = WordsDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.show()
        return dialog

    def set_theme(self, name: ThemeName) -> None:
        """Switch the look: ``light``, ``dark`` or ``system`` (remembered)."""
        if self.theme is None:
            return
        self.theme.apply(name)
        self.theme_actions[name].setChecked(True)

    def _apply_palette(self, palette: Palette) -> None:
        """Repaint what is drawn with theme colours rather than the stylesheet."""
        self.canvas.set_palette(palette)
        self.history.set_palette(palette)
        self.options.set_palette(palette)
        self.inspector.set_palette(palette)
        self.undo_action.setIcon(icon("undo", palette))
        self.redo_action.setIcon(icon("redo", palette))
        self.export_action.setIcon(icon("export", palette))
        self.suggest_action.setIcon(icon("suggest", palette))
        self.gallery_action.setIcon(icon("gallery", palette))
        self.jobs_button.setIcon(icon("jobs", palette))
        self.jobs_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)

    def _action(
        self,
        menu: QMenu,
        text: str,
        slot: Callable[[], object],
        shortcut: QKeySequence.StandardKey | str | None = None,
    ) -> QAction:
        """Add a menu action."""
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(slot)
        menu.addAction(action)
        return action

    def _dock(self, name: str, title: str, widget: QWidget, area: Qt.DockWidgetArea) -> QDockWidget:
        """Add a dock."""
        dock = QDockWidget(title, self)
        dock.setObjectName(f"{name}_dock")
        dock.setWidget(widget)
        self.addDockWidget(area, dock)
        return dock

    def _fill_layers(self) -> None:
        """One checkable entry per layer of the drawing shown."""
        self.layers_menu.clear()
        layers = self.canvas.layers
        self.layers_menu.setEnabled(bool(layers))
        self.travel_action.setEnabled(self.canvas.source is not None)
        for layer in layers:
            action = QAction(layer.label, self.layers_menu, checkable=True)
            action.setChecked(self.canvas.is_layer_visible(layer.id))
            action.toggled.connect(
                lambda on, layer_id=layer.id: self.canvas.set_layer_visible(layer_id, on)
            )
            self.layers_menu.addAction(action)

    def node_actions(self, node_id: str) -> QMenu:
        """Return the right-click menu of a node (the dialogs run when chosen)."""
        node = self._session().node(node_id)
        menu = QMenu(self)
        menu.addAction(tr("Rename..."), lambda: self._ask_rename(node_id))
        menu.addAction(tr("Note..."), lambda: self._ask_note(node_id))
        menu.addAction(tr("Unpin") if node.pinned else tr("Pin"), lambda: self.toggle_pin(node_id))
        if node.status in ("queued", "running"):
            menu.addAction(tr("Cancel job"), lambda: self.cancel_node(node_id))
        elif node.status in ("failed", "cancelled"):
            menu.addAction(tr("Retry"), lambda: self.retry_node(node_id))
        menu.addAction(
            tr("Try variations..."), lambda: self.open_variations(node_id=node_id)
        ).setEnabled(node.project is not None)
        if node.group is not None:
            group_id = node.group
            menu.addAction(tr("Compare group..."), lambda: self.show_compare(f"group:{group_id}"))
        exportable = node.kind in DRAWN_KINDS and node.project is not None
        menu.addAction(tr("Export..."), lambda: self.ask_export(node_id)).setEnabled(exportable)
        menu.addSeparator()
        editable = node.parent is not None and node.project is not None
        branch = menu.addAction(tr("Edit as new branch..."), lambda: self._ask_edit(node_id))
        branch.setEnabled(editable)
        off = menu.addAction(tr("Disable step"), lambda: self._try(self.disable, node_id))
        off.setEnabled(editable)
        count = len(self._session().delete_plan(node_id))
        delete = menu.addAction(
            trn(count, "Delete branch ({count} step)...", "Delete branch ({count} steps)..."),
            lambda: self.ask_delete(node_id),
        )
        delete.setEnabled(node.parent is not None)
        return menu

    def _node_menu(self, node_id: str, pos: QPoint) -> None:
        self.node_actions(node_id).exec(pos)

    # -- dialogs -------------------------------------------------------------------

    def _ask_photo(self) -> None:
        if not self.leave_draft() or not self.settle_unsaved():
            return
        path, _ = QFileDialog.getOpenFileName(self, tr("Open photo"), "", say(PHOTO_FILTER))
        if path:
            self._try(self.open_photo, path)

    def _ask_session(self) -> None:
        if not self.leave_draft() or not self.settle_unsaved():
            return
        folder = QFileDialog.getExistingDirectory(self, tr("Open session folder (NAME.penpath)"))
        if not folder:
            return
        try:
            self.open_session(folder)
        except SessionError as error:
            if "open in another penpath" not in str(error):
                QMessageBox.warning(self, "penpath", str(error))
                return
            answer = QMessageBox.question(
                self, "penpath", tr("{error}.\nOpen it anyway?", error=error)
            )
            if (
                answer != QMessageBox.StandardButton.Yes
                or self._try(lambda: self.open_session(folder, force=True)) is None
            ):
                return
        self.show_upgrade_report()

    def _ask_save(self) -> SaveAnswer:
        box = QMessageBox(self)
        box.setWindowTitle(tr("Save the session?"))
        box.setText(tr("This session has steps that are not saved in a session folder."))
        save = box.addButton(tr("Save as..."), QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton(tr("Don't save"), QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        return "save" if clicked is save else "discard" if clicked is discard else "cancel"

    def _ask_restore(self, folder: Path) -> RestoreAnswer:
        name = tr("an unsaved session") if is_recovery_folder(folder) else folder.name
        box = QMessageBox(self)
        box.setWindowTitle(tr("Restore session?"))
        box.setText(tr("penpath closed unexpectedly while {name} was open. Restore it?", name=name))
        restore = box.addButton(tr("Restore"), QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton(tr("Discard"), QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(tr("Later"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        return "restore" if clicked is restore else "discard" if clicked is discard else "later"

    def _ask_drawing(self) -> None:
        if not self.leave_draft():
            return
        path, _ = QFileDialog.getOpenFileName(self, tr("Open drawing"), "", say(DRAWING_FILTER))
        if path:
            self._try(self.open_drawing, path)

    def _ask_save_as(self) -> None:
        if self.session is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Save session as"), f"{self.session.root.label}{SESSION_SUFFIX}"
        )
        if path:
            self._try(self.save_session_as, path)

    def _save_clicked(self) -> None:
        if self.session is None:
            return
        if self.session_folder is None:
            self._ask_save_as()
        else:
            self._try(self.save)

    def ask_export(self, node_id: str | None = None) -> ExportDialog:
        """Open the export dialog (on ``node_id``, default the active node); return it."""
        if self.export_dialog is not None:
            self.export_dialog.close()
        dialog = ExportDialog(self, node_id)
        dialog.finished.connect(lambda _code: setattr(self, "export_dialog", None))
        self.export_dialog = dialog
        dialog.show()
        return dialog

    def _ask_new_machine(self) -> None:
        self.ask_machine()

    def ask_machine(self, name: str | None = None) -> MachineDialog | None:
        """Open the questions about a new machine, or about ``name`` (``None``: unreadable)."""
        try:
            dialog = MachineDialog(self.export_dialog or self, name)
        except (ProfileError, MachineAnswerError) as error:
            self.statusBar().showMessage(str(error), 10_000)
            return None
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.accepted.connect(lambda: self._machine_saved(dialog.machine_name))
        dialog.open()
        return dialog

    def _machine_saved(self, name: str | None) -> None:
        if name is None:
            return
        QSettings().setValue(PROFILE_KEY, name)
        self.plot_numbers.forget(name)
        if self._shown is not None and not self._shown[1] and self.canvas.source is not None:
            self.plot_numbers.show_svg(self.canvas.source, name)
        if self.export_dialog is not None:
            self.export_dialog.use_machine(name)
        self.statusBar().showMessage(
            tr("{name} is saved, and chosen in File > Export.", name=name), 10_000
        )

    def _ask_rename(self, node_id: str) -> None:
        text, ok = QInputDialog.getText(
            self, tr("Rename step"), tr("Name:"), text=self._label(node_id)
        )
        if ok:
            self.rename_node(node_id, text)

    def _ask_note(self, node_id: str) -> None:
        note = self._session().node(node_id).note
        text, ok = QInputDialog.getMultiLineText(self, tr("Note"), tr("Note on this step:"), note)
        if ok:
            self.set_note(node_id, text)

    def _ask_edit(self, node_id: str) -> None:
        changes = self._session().diff(node_id)
        current = "\n".join(f"{c.key} = {json.dumps(c.after)}" for c in changes)
        text, ok = QInputDialog.getMultiLineText(
            self,
            tr("Edit as new branch"),
            tr("Values to set (key = value, one per line):"),
            current,
        )
        if ok:
            self._try(lambda: self.edit_as_branch(node_id, parse_values(text)))

    def ask_delete(self, node_id: str) -> None:
        """Ask, then delete a step and its branch."""
        count = len(self._session().delete_plan(node_id))
        answer = QMessageBox.question(
            self,
            tr("Delete branch"),
            tr(
                "Delete {label} and the steps below it ({count})?",
                label=self._label(node_id),
                count=count,
            ),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.delete_branch(node_id)
        except SessionError as error:
            force = QMessageBox.question(
                self, tr("Delete branch"), tr("{error}.\nDelete anyway?", error=error)
            )
            if force == QMessageBox.StandardButton.Yes:
                self._try(lambda: self.delete_branch(node_id, force=True))

    def _try(self, action: Callable[..., T], *args: object) -> T | None:
        """Run an action; show its error in a message box instead of raising."""
        try:
            return action(*args)
        except (ImageLoadError, ModelError, PreviewError, SessionError, OSError) as error:
            QMessageBox.warning(self, "penpath", str(error))
            return None

    # -- updates -------------------------------------------------------------------

    def _session(self) -> Session:
        if self.session is None:
            raise SessionError(tr("no session is open"))
        return self.session

    def _label(self, node_id: str) -> str:
        try:
            node = self._session().node(node_id)
        except SessionError:
            return node_id
        return node.label or node.id

    def _set_session(
        self, session: Session, folder: Path | None, *, recovery: Path | None = None
    ) -> None:
        """Switch to a session: unmark the old one, new job queue, tree, title."""
        if recovery is None or recovery != self.recovery_folder:
            self._release()
        if self.suggestions is not None:  # they are for a step of the old session
            self.suggestions.close()
        self.session = session
        self.session_folder = folder
        self.recovery_folder = recovery
        self.loaded = None
        self.recovered = []
        self._pending = False
        for marked in (folder, recovery):
            if marked is not None:
                self._mark_open(marked)
        self._shown = None
        self._start_queue()
        self.history.set_session(session)
        self.options.set_session(session)
        self.inspector.set_base(session.active)
        self._fill_layers()
        self._update_title()
        self._update_jobs_button()

    def _changed(self, node_id: str) -> None:
        """One node's details changed: show it, save."""
        self.history.update_node(node_id)
        self.options.refresh()
        self.autosave()

    def _tree_changed(self) -> None:
        """Nodes were added or removed: rebuild the tree, show the active node, save."""
        self.history.refresh()
        self.options.refresh()
        if self.compare is not None:
            self.compare.fill_sources()
            self.compare.refresh()
        self.show_node(self._session().active_id)
        self.autosave()

    def _autosave_tick(self) -> None:
        """Timer: write what is pending (job statuses, the active step)."""
        if self._pending:
            self.autosave()

    def _mark_open(self, folder: Path) -> None:
        """Mark a folder open by this window (for crash detection)."""
        try:
            lock(folder)
        except OSError as error:
            self.statusBar().showMessage(
                tr("cannot mark {name} open: {error}", name=folder.name, error=error)
            )
        QSettings().setValue(OPEN_KEY, str(folder))

    def _release(self, *, discard: bool = False) -> None:
        """Let go of the open session: unmark its folder; drop a discarded recovery folder."""
        for folder in (self.session_folder, self.recovery_folder):
            if folder is None:
                continue
            unlock(folder)
            if QSettings().value(OPEN_KEY, None) == str(folder):
                QSettings().remove(OPEN_KEY)
        if self.recovery_folder is not None and discard:
            shutil.rmtree(self.recovery_folder, ignore_errors=True)
        self.recovery_folder = None

    def settle_unsaved(self) -> bool:
        """Before closing or replacing an unsaved session with steps: save, discard or stay.

        Returns ``True`` when it is fine to go on.
        """
        if not self.unsaved:
            return True
        answer = self.ask_save()
        if answer == "cancel":
            return False
        if answer == "save":
            self._ask_save_as()
            return not self.unsaved
        self._release(discard=True)
        return True

    def _show_zoom(self, zoom: float) -> None:
        self.statusBar().showMessage(f"{zoom * 100:.0f} %", 2000)

    def _update_title(self, shown: str | None = None) -> None:
        """Window title: what is open and whether the session is saved."""
        if shown is not None:
            self.setWindowTitle(f"{shown} - penpath")
        elif self.session is None:
            self.setWindowTitle("penpath")
        elif self.session_folder is None:
            mark = "*" if self.unsaved else ""
            self.setWindowTitle(f"{mark}{self.session.root.label} (not saved) - penpath")
        else:
            self.setWindowTitle(f"{self.session_folder.name} - penpath")

    def closeEvent(self, event: QCloseEvent) -> None:  # ruff: ignore[non-lowercase-function-name] (Qt override)
        """Settle a draft, save a session that has a folder, stop the jobs, close."""
        if not self.leave_draft() or not self.settle_unsaved():
            event.ignore()
            return
        self._try(self.save)
        self._release(discard=True)  # settled: a recovery folder left is not wanted
        if self.export_dialog is not None:
            self.export_dialog.close()
        if self.gallery is not None:
            self.gallery.close()
        if self.suggestions is not None:
            self.suggestions.close()
        if (compare := self.compare) is not None:
            compare.close()
            compare.wait_stopped()
        self.plot_numbers.close_pool()  # before the cache is cleaned: it reads from it
        if self.session_folder is not None:
            self._wait_cleaning()
            self.clean_cache(wait=True)
        self._stop_queue()
        self._closed = True
        event.accept()

    def _wait_cleaning(self) -> None:
        """Let a running clean-up finish (it holds the cache's lock while it works)."""
        if self._cleaning is not None:
            self._cleaning.join()
            self._cleaning = None


__all__ = ["DRAFT_ID", "DRAWN_KINDS", "MainWindow", "parse_values"]
