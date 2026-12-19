"""The app's identity: name, icon and Windows taskbar id (#379)."""

from __future__ import annotations

import sys

import pytest
from PySide6.QtWidgets import QApplication

import penpath.gui.app as app_module
from penpath.gui.main_window import MainWindow


def test_icon_file_is_packaged_and_loads(qapp: QApplication) -> None:
    assert app_module.ICON_FILE.is_file()
    icon = app_module.app_icon()
    assert not icon.isNull()
    pixmap = icon.pixmap(64, 64)
    assert pixmap.width() == 64
    assert not pixmap.toImage().isNull()


def test_brand_sets_name_and_window_icon(qapp: QApplication, qtbot) -> None:  # type: ignore[no-untyped-def]
    app_module.brand(qapp)
    assert qapp.applicationName() == "penpath"
    assert qapp.applicationDisplayName() == "penpath"
    assert qapp.desktopFileName() == "penpath"
    assert not qapp.windowIcon().isNull()
    window = MainWindow()
    qtbot.addWidget(window)
    assert not window.windowIcon().isNull()
    assert window.windowTitle().endswith("penpath")


def test_application_returns_the_running_app(qapp: QApplication) -> None:
    assert app_module.application() is qapp


def test_windows_app_id_is_only_set_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class _Shell32:
        def SetCurrentProcessExplicitAppUserModelID(self, value: str) -> int:  # ruff: ignore[non-lowercase-function-name]
            calls.append(value)
            return 0

    class _Windll:
        shell32 = _Shell32()

    import ctypes

    monkeypatch.setattr(ctypes, "windll", _Windll(), raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    app_module._set_windows_app_id()
    assert calls == []
    monkeypatch.setattr(sys, "platform", "win32")
    app_module._set_windows_app_id()
    assert calls == [app_module.APP_USER_MODEL_ID]
