"""GUI tests: need PySide6 and pytest-qt; run without a display (offscreen)."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6", reason="the GUI tests need penpath[gui]")
pytest.importorskip("pytestqt", reason="the GUI tests need pytest-qt")
