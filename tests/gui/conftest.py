"""GUI tests: need PySide6 and pytest-qt; run without a display (offscreen)."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6", reason="the GUI tests need penpath[gui]")
pytest.importorskip("pytestqt", reason="the GUI tests need pytest-qt")


@pytest.fixture(autouse=True)
def _isolated_settings(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Keep the app's saved choices (theme) out of the user's real settings."""
    from PySide6.QtCore import QSettings

    folder = tmp_path_factory.mktemp("qsettings")
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(folder))


@pytest.fixture(autouse=True)
def _english() -> Iterator[None]:
    """Leave no other language behind (the computer's own is never used)."""
    from penpath.gui import language

    yield
    language.use(language.ENGLISH)


@pytest.fixture(autouse=True)
def _no_real_recovery(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep recovery folders out of the user's data folder; never block on a save prompt.

    Closing a window with an unsaved session would ask Save / Don't save /
    Cancel in a modal box; tests that care set ``window.ask_save`` themselves.
    """
    from penpath.gui.main_window import MainWindow

    monkeypatch.setenv("PENPATH_RECOVERY_DIR", str(tmp_path_factory.mktemp("recovery")))
    monkeypatch.setattr(MainWindow, "_ask_save", lambda self: "discard")
    monkeypatch.setattr(MainWindow, "_ask_restore", lambda self, folder: "later")
