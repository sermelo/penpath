"""Unit tests for vpype executable resolution."""

from __future__ import annotations

import os
import shutil
import sys
import sysconfig
from pathlib import Path

import pytest

from penpath.core.output.vpype import RUN_VPYPE, _command, resolve_vpype_path


def test_resolve_vpype_path_returns_a_custom_path_unchanged() -> None:
    assert resolve_vpype_path("/custom/vpype") == "/custom/vpype"
    assert resolve_vpype_path(r"C:\tools\vpype.exe") == r"C:\tools\vpype.exe"


def test_resolve_vpype_path_prefers_path_when_vpype_is_on_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/vpype" if name == "vpype" else None)
    assert resolve_vpype_path("vpype") == "/usr/bin/vpype"


def test_resolve_vpype_path_falls_back_to_the_scripts_dir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without vpype on PATH, the fallback is the interpreter's scripts dir.

    ``sysconfig.get_path("scripts")`` is venv-aware, unlike
    ``sys.executable`` (a symlink to the base interpreter on POSIX venvs).
    """
    pytest.importorskip("vpype")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    executable = "vpype.exe" if os.name == "nt" else "vpype"
    expected = Path(sysconfig.get_path("scripts")) / executable
    assert resolve_vpype_path("vpype") == str(expected)
    assert expected.is_file()  # vpype is a dev/test dependency


def test_the_standalone_app_runs_its_own_vpype(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Even with another vpype on ``PATH``, which may be a different version."""
    app = tmp_path / ("penpath.exe" if os.name == "nt" else "penpath")
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/vpype")
    monkeypatch.setattr(sys, "executable", str(app))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert resolve_vpype_path() == str(app)
    assert _command(resolve_vpype_path()) == [str(app), RUN_VPYPE]
    assert _command("/custom/vpype") == ["/custom/vpype"]


@pytest.mark.skipif(os.name != "nt", reason="only Windows needs a console program")
def test_the_windows_app_uses_its_console_program(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    console = tmp_path / "penpath-cli.exe"
    console.touch()
    monkeypatch.setattr(sys, "executable", str(tmp_path / "penpath.exe"))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert _command(resolve_vpype_path()) == [str(console), RUN_VPYPE]
