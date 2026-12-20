"""Tests for the nightly mutation script and the coverage combiner (#399)."""

from __future__ import annotations

import importlib.util
import json
import tomllib
from pathlib import Path
from typing import Any

import pytest
from coverage import CoverageData

_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mutation() -> Any:
    return _load("mutation_nightly")


@pytest.fixture(scope="module")
def combine() -> Any:
    return _load("coverage_combine")


def test_only_existing_non_gui_source_files_are_mutated(mutation: Any) -> None:
    files = mutation.mutable_files(
        [
            "src/penpath/core/cancel.py",
            "src/penpath/core/cancel.py",
            "./src/penpath/api.py",
            "src/penpath/gui/theme.py",
            "src/penpath/core/deleted_long_ago.py",
            "tests/unit/test_ci_config.py",
            "README.md",
        ]
    )
    assert files == ["src/penpath/api.py", "src/penpath/core/cancel.py"]


_PYPROJECT = """\
[project]
name = "x"

[tool.mutmut]
source_paths = ["src/penpath"]
do_not_mutate = ["src/penpath/gui/*"]

[tool.other]
key = 1
"""


def test_only_mutate_goes_into_the_mutmut_section(mutation: Any) -> None:
    # Not the repo's pyproject.toml: during a nightly run it already has only_mutate.
    patched = mutation.with_only_mutate(_PYPROJECT, ["src/penpath/core/cancel.py"])
    data = tomllib.loads(patched)
    assert data["tool"]["mutmut"] == {
        "only_mutate": ["src/penpath/core/cancel.py"],
        "source_paths": ["src/penpath"],
        "do_not_mutate": ["src/penpath/gui/*"],
    }
    assert data["tool"]["other"] == {"key": 1}
    with pytest.raises(ValueError, match="already sets only_mutate"):
        mutation.with_only_mutate(patched, ["src/penpath/api.py"])
    with pytest.raises(ValueError, match=r"no \[tool\.mutmut\]"):
        mutation.with_only_mutate("[project]\nname = 'x'\n", [])


def test_mutmut_settings_leave_the_gui_out_and_run_the_unit_tests() -> None:
    config = tomllib.loads((_SCRIPTS.parent / "pyproject.toml").read_text(encoding="utf-8"))[
        "tool"
    ]["mutmut"]
    assert config["source_paths"] == ["src/penpath"]
    assert "src/penpath/gui/*" in config["do_not_mutate"]
    assert config["pytest_add_cli_args_test_selection"] == ["tests/unit"]
    # Tests read these files; mutmut runs them in a copy of the repo.
    for path in config["also_copy"]:
        assert (_SCRIPTS.parent / path).exists(), path


def test_results_and_module_names(mutation: Any) -> None:
    text = (
        "    penpath.core.cancel.x_check__mutmut_1: survived\n"
        "    penpath.core.cancel.x_check__mutmut_2: killed\n"
        "    penpath.core.cancel.xǁTokenǁcancel__mutmut_1: not checked\n"
        "garbage line\n"
    )
    results = mutation.parse_results(text)
    assert results == {
        "penpath.core.cancel.x_check__mutmut_1": "survived",
        "penpath.core.cancel.x_check__mutmut_2": "killed",
        "penpath.core.cancel.xǁTokenǁcancel__mutmut_1": "not checked",
    }
    modules = ["penpath.core", "penpath.core.cancel"]
    assert (
        mutation.module_of("penpath.core.cancel.x_check__mutmut_1", modules)
        == "penpath.core.cancel"
    )
    assert mutation.dotted("src/penpath/core/session/__init__.py") == "penpath.core.session"
    assert mutation.dotted("src/penpath/core/cancel.py") == "penpath.core.cancel"


def test_report_counts_per_module_and_lists_survivors(mutation: Any, tmp_path: Path) -> None:
    results = {
        "penpath.core.cancel.x_check__mutmut_1": "survived",
        "penpath.core.cancel.x_check__mutmut_2": "killed",
        "penpath.core.cancel.x_check__mutmut_3": "killed",
        "penpath.api.x_convert__mutmut_1": "no tests",
        "penpath.api.x_convert__mutmut_2": "not checked",
    }
    diff = "-    if a < b:\n+    if a <= b:"
    markdown = mutation.write_report(
        tmp_path,
        files=["src/penpath/api.py", "src/penpath/core/cancel.py"],
        since="24 hours ago",
        results=results,
        diffs={"penpath.core.cancel.x_check__mutmut_1": diff},
        stopped=True,
        seconds=90,
    )
    assert "| `penpath.core.cancel` | 2 | 1 | 0 | 0 | 0 | 0 |" in markdown
    assert "| `penpath.api` | 0 | 0 | 1 | 0 | 0 | 1 |" in markdown
    assert "Stopped at the time budget" in markdown
    assert "## Surviving mutants (1)" in markdown
    assert diff in markdown
    assert (tmp_path / "REPORT.md").read_text(encoding="utf-8") == markdown
    saved = json.loads((tmp_path / "results.json").read_text(encoding="utf-8"))
    assert saved["counts"] == {"survived": 1, "killed": 2, "no tests": 1, "not checked": 1}
    assert saved["stopped_at_budget"] is True


def test_nothing_changed_writes_a_short_report(
    mutation: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mutation, "changed_modules", lambda since: [])
    assert mutation.main(["--since", "1 hour ago", "--out", str(tmp_path)]) == 0
    assert "No `src/penpath` module" in (tmp_path / "REPORT.md").read_text(encoding="utf-8")


def _data(path: Path, source: Path, lines: list[int]) -> None:
    data = CoverageData(basename=str(path))
    data.add_lines({str(source): lines})
    data.write()


def test_suites_combine_into_one_report(
    combine: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A line any suite runs counts as covered; a missing suite is named."""
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "module.py"
    source.write_text("a = 1\nb = 2\nc = 3\nd = 4\n", encoding="utf-8")
    data_dir = tmp_path / "coverage-data"
    data_dir.mkdir()
    _data(data_dir / "unit.coverage", source, [1, 2])
    _data(data_dir / "integration.coverage", source, [2, 3])
    summary = tmp_path / "summary.md"

    assert combine.main([str(data_dir), "--summary", str(summary)]) == 0

    text = summary.read_text(encoding="utf-8")
    assert "| unit | 50.0 % |" in text
    assert "| integration | 50.0 % |" in text
    assert "| gui | no data" in text
    assert "| **combined** | **75.0 %** |" in text
    assert (tmp_path / "coverage.xml").is_file()
    assert (tmp_path / "htmlcov" / "index.html").is_file()
    # --keep: the inputs stay for a rerun.
    assert (data_dir / "unit.coverage").is_file()


def test_no_coverage_data_is_an_error(combine: Any, tmp_path: Path) -> None:
    assert combine.main([str(tmp_path)]) == 1
