"""Unit tests for vpype executable resolution."""

from __future__ import annotations

import os
import shutil
import sysconfig
from pathlib import Path

import pytest

from penpath.core.output.vpype import resolve_vpype_path, vpype_available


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
    monkeypatch.setattr(shutil, "which", lambda name: None)
    executable = "vpype.exe" if os.name == "nt" else "vpype"
    expected = Path(sysconfig.get_path("scripts")) / executable
    assert resolve_vpype_path("vpype") == str(expected)
    assert expected.is_file()  # vpype is a dev/test dependency


def test_vpype_available_reflects_the_resolved_path() -> None:
    resolved = resolve_vpype_path("vpype")
    assert vpype_available("vpype") == (shutil.which(resolved) is not None)
