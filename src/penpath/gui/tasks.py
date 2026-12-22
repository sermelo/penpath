"""Run a slow call (an image step, a model download) off the GUI thread (#350).

:class:`BackgroundTask` runs one function in a Python thread and reports back
through Qt signals, which arrive on the GUI thread. The function gets a
:class:`TaskControl`: ``progress(text, done, total)`` to report, and
``download_progress`` to pass as a model download's callback. Cancel asks the
function to stop: model downloads stop at the next chunk, and model runs at
their next check (the call runs inside :func:`penpath.core.cancel.cancel_scope`).
A call that does not look (denoise) finishes, and its result is dropped.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QPushButton, QWidget

from penpath.core.cancel import Cancelled, cancel_scope
from penpath.core.image.depth_model import ModelFile
from penpath.gui.language import tr


class TaskControl:
    """What a background function can use: progress reports and the cancel check."""

    def __init__(self, task: BackgroundTask) -> None:
        self._task = task

    def cancelled(self) -> bool:
        """Whether Cancel was pressed (also polled by the model runs)."""
        return self._task._stop.is_set()

    def check(self) -> None:
        """Raise :class:`~penpath.core.cancel.Cancelled` if Cancel was pressed."""
        if self.cancelled():
            raise Cancelled("cancelled")

    def progress(self, text: str, done: int = 0, total: int = 0) -> None:
        """Report a stage (``total`` 0: no amount known)."""
        self._task.progressed.emit(text, done, total)

    def download_progress(self, done: int, total: int) -> None:
        """Report a model download's progress; stop it on Cancel (a download callback)."""
        self.check()
        self._task.progressed.emit(
            tr(
                "downloading models: {done:.0f} / {total:.0f} MB",
                done=done / 1000000.0,
                total=total / 1000000.0,
            ),
            done,
            total,
        )


class BackgroundTask(QObject):
    """One call in a background thread, with progress and Cancel.

    Signals arrive on the GUI thread: ``progressed(text, done, total)``, then
    exactly one of ``finished(result)``, ``failed(error)`` or ``cancelled()``.

    Parameters
    ----------
    function : Callable[[TaskControl], Any]
        What to run; it must not touch Qt widgets or the session.
    name : str
        What the task does, for the status bar (``cut out``).
    """

    progressed = Signal(str, int, int)
    finished = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self, function: Callable[[TaskControl], Any], name: str, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self.function = function
        self.name = name
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.control = TaskControl(self)
        self.running = False

    def start(self) -> None:
        """Start the call."""
        self.running = True
        self._thread = threading.Thread(target=self._run, name=f"penpath-{self.name}", daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        """Ask the call to stop."""
        self._stop.set()

    def wait(self, timeout: float | None = None) -> bool:
        """Block until the thread ends (tests); ``False`` on timeout."""
        if self._thread is None:
            return True
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _run(self) -> None:
        try:
            with cancel_scope(self.control):
                result = self.function(self.control)
        except Cancelled:
            self.running = False
            self.cancelled.emit()
            return
        except Exception as error:  # ruff: ignore[catch-exception-or-base-exception] (reported to the user)
            self.running = False
            self.failed.emit(error)
            return
        self.running = False
        if self._stop.is_set():
            self.cancelled.emit()
        else:
            self.finished.emit(result)


class TaskBar(QWidget):
    """Status-bar strip for a running background task: what it does, a bar, Cancel."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.label = QLabel()
        self.bar = QProgressBar()
        self.bar.setMaximumWidth(160)
        self.bar.setTextVisible(False)
        self.cancel_button = QPushButton(tr("Cancel"))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.label)
        layout.addWidget(self.bar)
        layout.addWidget(self.cancel_button)
        self.task: BackgroundTask | None = None
        self.cancel_button.clicked.connect(self._cancel)
        self.hide()

    def follow(self, task: BackgroundTask) -> None:
        """Show a task until it ends."""
        self.task = task
        self.label.setText(f"{task.name}...")
        self.bar.setRange(0, 0)  # busy until a stage reports an amount
        self.cancel_button.setEnabled(True)
        task.progressed.connect(self._progress)
        for signal in (task.finished, task.failed, task.cancelled):
            signal.connect(self._ended)
        self.show()

    def _progress(self, text: str, done: int, total: int) -> None:
        self.label.setText(text)
        if total > 0:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(1000 * done / total))
        else:
            self.bar.setRange(0, 0)

    def _cancel(self) -> None:
        if self.task is not None:
            self.task.cancel()
            self.label.setText(tr("stopping {name}...", name=self.task.name))
            self.cancel_button.setEnabled(False)

    def _ended(self, *_args: object) -> None:
        self.task = None
        self.hide()


def download_question(models: list[ModelFile]) -> str:
    """Text asking to download missing model files: name, size and licence of each."""
    lines = [
        tr(
            "• {name}: {size_bytes:.0f} MB, licence {licence}",
            name=m.name,
            size_bytes=m.size_bytes / 1000000.0,
            licence=m.licence,
        )
        for m in models
    ]
    total = sum(m.size_bytes for m in models) / 1e6
    return (
        tr("This step needs model files that are not downloaded yet:\n\n")
        + "\n".join(lines)
        + tr(
            "\n\nDownload them now ({total:.0f} MB, once; kept in penpath's cache folder)?",
            total=total,
        )
    )


__all__ = ["BackgroundTask", "TaskBar", "TaskControl", "download_question"]
