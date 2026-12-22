"""Start the desktop app: ``penpath gui [PATH]``."""

from __future__ import annotations

import contextlib
import sys
from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QLocale, QSettings, QTranslator
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from penpath import __version__
from penpath.gui.language import ENGLISH, LANGUAGE_KEY, SYSTEM, resolve, use
from penpath.gui.main_window import SESSION_SUFFIX, MainWindow

ICON_FILE = Path(__file__).parent / "assets" / "icons" / "penpath.svg"
"""The app icon (SVG source; Qt renders it at every size the OS asks for)."""

APP_USER_MODEL_ID = "penpath.penpath.gui"
"""Windows taskbar id: groups penpath's windows under its own icon, not python.exe's."""


def app_icon() -> QIcon:
    """Return the penpath app icon."""
    return QIcon(str(ICON_FILE))


def _set_windows_app_id() -> None:
    """On Windows, give the process its own taskbar identity (best effort)."""
    if sys.platform != "win32":
        return
    import ctypes

    with contextlib.suppress(AttributeError, OSError):
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)


def open_path(window: MainWindow, path: Path) -> None:
    """Open what ``path`` is: a session folder, a drawing (SVG / G-code) or a photo."""
    if path.is_dir() or path.suffix == SESSION_SUFFIX:
        window.open_session(path)
    elif path.suffix.lower() in (".svg", ".gcode"):
        window.open_drawing(path)
    else:
        window.open_photo(path)


def application(argv: Sequence[str] | None = None) -> QApplication:
    """Return the running QApplication, creating it if needed.

    A new one gets penpath's name, icon and (on Windows) taskbar id. On macOS
    the application menu keeps the name of the running program ("Python") when
    penpath is started from a pip install: it comes from the app bundle.
    """
    app = QApplication.instance()
    if isinstance(app, QApplication):
        return app
    _set_windows_app_id()
    app = QApplication(list(argv) if argv is not None else sys.argv[:1])
    brand(app)
    return app


def brand(app: QApplication) -> None:
    """Give an application penpath's name, version and icon (every window shows it)."""
    app.setApplicationName("penpath")
    app.setApplicationDisplayName("penpath")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("penpath")
    app.setDesktopFileName("penpath")
    app.setWindowIcon(app_icon())


def set_language(app: QApplication) -> list[QTranslator]:
    """Use the saved language, or the computer's, for the windows made from now on.

    Qt's own texts (OK, Cancel, the file dialogs) come from the translations that
    PySide6 brings; the installed ones are returned.
    """
    code = resolve(str(QSettings().value(LANGUAGE_KEY, SYSTEM)), QLocale.system().name())
    use(code)
    if code != ENGLISH:
        translator = QTranslator(app)
        folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        if translator.load(f"qtbase_{code}", folder):
            app.installTranslator(translator)
            return [translator]
    return []


def run(path: Path | None = None) -> int:
    """Open the main window (and ``path``, if given) and run until it is closed.

    Without a path, a session left open by a crash is offered for restoring.

    Returns
    -------
    int
        The application's exit code.
    """
    app = application()
    set_language(app)
    window = MainWindow()
    window.show()
    if path is not None:
        open_path(window, path)
    else:
        window.offer_recovery()
    return app.exec()


__all__ = [
    "APP_USER_MODEL_ID",
    "ICON_FILE",
    "app_icon",
    "application",
    "brand",
    "open_path",
    "run",
    "set_language",
]
