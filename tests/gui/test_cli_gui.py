"""``penpath gui PATH`` opens the window with PATH and exits with the app."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner
from PySide6.QtWidgets import QApplication

import penpath.gui.app as app_module
from penpath.cli.main import main
from penpath.gui.main_window import MainWindow

CIRCLE = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference" / "circle.png"


class _App:
    """Stands in for the QApplication: ``exec`` returns at once."""

    def __init__(self, real: QApplication) -> None:
        self.windows: list[MainWindow] = []
        self._real = real

    def exec(self) -> int:
        self.windows = [w for w in self._real.topLevelWidgets() if isinstance(w, MainWindow)]
        for window in self.windows:
            window.close()
        return 3


def test_penpath_gui_opens_the_path(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _App(qapp)
    monkeypatch.setattr(app_module, "application", lambda: fake)
    result = CliRunner().invoke(main, ["gui", str(CIRCLE)])
    assert result.exit_code == 3, result.output
    (window,) = [w for w in fake.windows if w.session is not None]
    assert window.canvas.image_size()[0] > 0
    assert window.session is not None
    assert window.session.root.label == "circle.png"
