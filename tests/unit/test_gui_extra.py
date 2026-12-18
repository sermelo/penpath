"""Without PySide6, ``penpath gui`` says what to install; core and CLI never import Qt."""

from __future__ import annotations

import subprocess
import sys

from penpath.gui.extra import GUI_EXTRA_HINT


def _run(code: str) -> subprocess.CompletedProcess[str]:
    """Run code in a fresh interpreter (Qt may already be loaded in this one)."""
    return subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=False, timeout=120
    )


def test_core_and_cli_do_not_import_qt() -> None:
    done = _run(
        "import sys, penpath, penpath.core.session, penpath.core.convert, penpath.cli.main\n"
        "print([m for m in sys.modules if m.startswith('PySide6')])\n"
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"


def test_gui_without_pyside6_says_what_to_install() -> None:
    done = _run(
        "import sys\n"
        "sys.modules['PySide6'] = None  # as if the gui extra were not installed\n"
        "from penpath.cli.main import main\n"
        "main(['gui'])\n"
    )
    assert done.returncode == 1
    assert GUI_EXTRA_HINT in done.stderr
