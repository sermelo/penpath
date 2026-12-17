"""Unit tests for vpype executable resolution."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from penpath.core.output.vpype import resolve_vpype_path, vpype_available


def test_resolve_vpype_path_returns_a_custom_path_unchanged() -> None:
    assert resolve_vpype_path("/custom/vpype") == "/custom/vpype"
    assert resolve_vpype_path(r"C:\tools\vpype.exe") == r"C:\tools\vpype.exe"


def test_resolve_vpype_path_prefers_path_then_the_interpreter() -> None:
    scripts = "Scripts" if os.name == "nt" else "bin"
    executable = "vpype.exe" if os.name == "nt" else "vpype"
    fallback = str(Path(sys.executable).resolve().parent / scripts / executable)
    assert resolve_vpype_path("vpype") == (shutil.which("vpype") or fallback)


def test_vpype_available_reflects_the_resolved_path() -> None:
    resolved = resolve_vpype_path("vpype")
    assert vpype_available("vpype") == (shutil.which(resolved) is not None)
