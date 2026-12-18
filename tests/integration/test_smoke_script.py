"""Run ``scripts/smoke_test.py`` on awkward paths (spaces, non-ASCII) (#326)."""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path
from types import ModuleType

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "smoke_test.py"


@pytest.fixture(scope="module")
def smoke() -> ModuleType:
    spec = importlib.util.spec_from_file_location("smoke_test", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["smoke_test"] = module
    spec.loader.exec_module(module)
    return module


def test_isolated_path_drops_vpype_and_penpath_folders(
    smoke: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vpype_dir = tmp_path / "with vpype"
    penpath_dir = tmp_path / "bin ñ"
    other = tmp_path / "other"
    for folder in (vpype_dir, penpath_dir, other):
        folder.mkdir()
    (vpype_dir / smoke._vpype_names()[0]).write_text("", encoding="utf-8")
    penpath_exe = penpath_dir / "penpath"
    penpath_exe.write_text("", encoding="utf-8")
    monkeypatch.setenv("PATH", os.pathsep.join([str(vpype_dir), str(penpath_dir), str(other)]))

    assert smoke.isolated_path(penpath_exe) == str(other)


def test_project_file_and_outputs_live_in_the_awkward_folder(smoke: ModuleType) -> None:
    for name in (smoke.DIR_NAME, smoke.IMAGE_NAME, smoke.SVG_NAME, smoke.PROJECT_SVG_NAME):
        assert " " in name
        assert not name.isascii()
    assert f'path: "{smoke.IMAGE_NAME}"' in smoke.PROJECT_YAML


@pytest.mark.skipif(shutil.which("vpype") is None, reason="vpype is not installed")
def test_smoke_script_passes_on_awkward_paths(smoke: ModuleType, tmp_path: Path) -> None:
    """convert, convert --project and gcode on 'smoke dir ñ/foto ñ 写真.png' match the reference."""
    assert smoke.main(["--workdir", str(tmp_path)]) == 0

    work = tmp_path / smoke.DIR_NAME
    for name, digest in smoke.EXPECTED.items():
        assert smoke.sha256(work / name) == digest
