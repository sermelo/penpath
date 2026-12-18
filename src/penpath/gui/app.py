"""Start the desktop app: ``penpath gui [PATH]``."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from PySide6.QtWidgets import QApplication

from penpath import __version__
from penpath.gui.main_window import SESSION_SUFFIX, MainWindow


def open_path(window: MainWindow, path: Path) -> None:
    """Open what ``path`` is: a session folder, a drawing (SVG / G-code) or a photo."""
    if path.is_dir() or path.suffix == SESSION_SUFFIX:
        window.open_session(path)
    elif path.suffix.lower() in (".svg", ".gcode"):
        window.open_drawing(path)
    else:
        window.open_photo(path)


def application(argv: Sequence[str] | None = None) -> QApplication:
    """Return the running QApplication, creating it if needed."""
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    app = QApplication(list(argv) if argv is not None else sys.argv[:1])
    app.setApplicationName("penpath")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("penpath")
    return app


def run(path: Path | None = None) -> int:
    """Open the main window (and ``path``, if given) and run until it is closed.

    Without a path, a session left open by a crash is offered for restoring.

    Returns
    -------
    int
        The application's exit code.
    """
    app = application()
    window = MainWindow()
    window.show()
    if path is not None:
        open_path(window, path)
    else:
        window.offer_recovery()
    return app.exec()


__all__ = ["application", "open_path", "run"]
