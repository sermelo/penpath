"""Tests that checked-in Python-version declarations agree with requires-python."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
_WORKFLOWS_DIR = _REPO_ROOT / ".github" / "workflows"
_PYTHON_CLASSIFIER = re.compile(r"^Programming Language :: Python :: (\d+)\.(\d+)$")


def _minimum_python() -> tuple[int, int]:
    pyproject = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    specifier = pyproject["project"]["requires-python"]
    match = re.match(r">=(\d+)\.(\d+)", specifier)
    assert match is not None, f"Unsupported requires-python: {specifier}"
    return int(match.group(1)), int(match.group(2))


def _python_ceiling() -> tuple[int, int] | None:
    """The ``<X.Y`` bound of requires-python, if any (#412)."""
    pyproject = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    match = re.search(r"<(\d+)\.(\d+)", pyproject["project"]["requires-python"])
    return None if match is None else (int(match.group(1)), int(match.group(2)))


def _version(value: str) -> tuple[int, int]:
    match = re.match(r"(\d+)\.(\d+)", value)
    assert match is not None, f"Unsupported Python version: {value}"
    return int(match.group(1)), int(match.group(2))


_MATRIX_PYTHON = "${{ matrix.python-version }}"


def _job_python_versions(job: dict[str, Any]) -> list[str]:
    """Return the Python versions a job's setup-python steps install, matrix expanded."""
    versions: list[str] = []
    for step in job["steps"]:
        if not step.get("uses", "").startswith("actions/setup-python@"):
            continue
        pin = str(step["with"]["python-version"])
        if pin == _MATRIX_PYTHON:
            versions.extend(str(v) for v in job["strategy"]["matrix"]["python-version"])
        else:
            versions.append(pin)
    return versions


def _setup_python_pins() -> dict[str, list[str]]:
    pins: dict[str, list[str]] = {}
    for path in sorted(_WORKFLOWS_DIR.glob("*.y*ml")):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        pins[path.name] = [
            version for job in workflow["jobs"].values() for version in _job_python_versions(job)
        ]
    return pins


def test_ci_python_pins_satisfy_requires_python() -> None:
    """Every setup-python pin in ci.yml must meet the project's minimum Python version."""
    pins = _setup_python_pins()["ci.yml"]
    minimum = _minimum_python()

    assert pins, "No setup-python pins found in ci.yml"
    for pin in pins:
        assert _version(pin) >= minimum, f"Python {pin} is below requires-python {minimum}"


def test_all_workflow_python_pins_satisfy_requires_python() -> None:
    """Every setup-python pin in any workflow must meet requires-python."""
    pins_by_workflow = _setup_python_pins()
    minimum = _minimum_python()

    assert pins_by_workflow, f"No workflows found in {_WORKFLOWS_DIR}"
    assert any(pins_by_workflow.values()), "No workflow declares a setup-python pin"
    for workflow, pins in pins_by_workflow.items():
        for pin in pins:
            assert _version(pin) >= minimum, (
                f"Python {pin} in {workflow} is below requires-python {minimum}"
            )


def test_python_classifiers_satisfy_requires_python() -> None:
    """Advertised Python classifiers must not claim versions below requires-python."""
    pyproject = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    classifiers = pyproject["project"]["classifiers"]
    python_classifiers = [
        classifier for classifier in classifiers if _PYTHON_CLASSIFIER.match(classifier)
    ]
    minimum = _minimum_python()

    assert python_classifiers, "No Programming Language :: Python :: X.Y classifier found"
    for classifier in python_classifiers:
        match = _PYTHON_CLASSIFIER.match(classifier)
        assert match is not None
        version = int(match.group(1)), int(match.group(2))
        assert version >= minimum, f"Classifier {classifier!r} is below requires-python {minimum}"


def test_workflows_and_classifiers_stay_below_the_python_ceiling() -> None:
    """Nothing tests or advertises a Python that requires-python excludes (#412).

    vpype 1.15 declares ``Requires-Python <3.14``: pip refuses it there, so penpath
    declares the same ceiling and CI must not test a setup pip users can't get.
    """
    ceiling = _python_ceiling()
    assert ceiling == (3, 14), "Drop this ceiling only with a vpype release that allows it (#413)"
    for workflow, pins in _setup_python_pins().items():
        for pin in pins:
            assert _version(pin) < ceiling, f"Python {pin} in {workflow} is not supported"
    pyproject = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    for classifier in pyproject["project"]["classifiers"]:
        match = _PYTHON_CLASSIFIER.match(classifier)
        if match is not None:
            assert (int(match.group(1)), int(match.group(2))) < ceiling, classifier
    nightly = (_REPO_ROOT / "scripts" / "nightly.sh").read_text(encoding="utf-8")
    for pin in re.findall(r"--python (\d+\.\d+)", nightly):
        assert _version(pin) < ceiling, f"scripts/nightly.sh uses Python {pin}"


def test_inline_python_in_workflows_runs_on_every_supported_python() -> None:
    """``python -c`` code in workflows compiles as written (#412).

    Python 3.14 strips the common indentation of ``-c`` code; 3.13 and older raise
    IndentationError, which broke the wheel checks when CI moved to 3.13.
    """
    blocks = []
    for path in sorted(_WORKFLOWS_DIR.glob("*.y*ml")):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job in workflow["jobs"].values():
            for step in job["steps"]:
                for code in re.findall(
                    r'python -c "\n(.*?)\n"', str(step.get("run", "")), re.DOTALL
                ):
                    blocks.append((path.name, step.get("name"), code))
    assert blocks, "expected the wheel checks' inline Python"
    for workflow, name, code in blocks:
        compile(code, f"{workflow}: {name}", "exec")


def test_ci_covers_every_supported_python_minor() -> None:
    """CI runs tests on each minor from requires-python up to every classifier version."""
    pyproject = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    classified = set()
    for classifier in pyproject["project"]["classifiers"]:
        match = _PYTHON_CLASSIFIER.match(classifier)
        if match is not None:
            classified.add((int(match.group(1)), int(match.group(2))))
    minimum = _minimum_python()
    newest = max(classified)
    expected = {(3, minor) for minor in range(minimum[1], newest[1] + 1)}
    assert classified == expected, "Classifiers must list every minor from the floor up"

    tested = {_version(pin) for pin in _setup_python_pins()["ci.yml"]}
    assert expected <= tested, f"CI does not test {sorted(expected - tested)}"


def _ci_workflow() -> dict[str, Any]:
    workflow = yaml.safe_load((_WORKFLOWS_DIR / "ci.yml").read_text(encoding="utf-8"))
    assert isinstance(workflow, dict)
    return workflow


def _ci_jobs() -> dict[str, dict[str, Any]]:
    jobs = _ci_workflow()["jobs"]
    assert isinstance(jobs, dict)
    return jobs


def _run_command(job: dict[str, object], step_name: str) -> str:
    for step in job["steps"]:
        if step.get("name") == step_name:
            return str(step["run"])
    raise AssertionError(f"No {step_name!r} step found in job")


def _pytest_targets(command: str) -> list[str]:
    tokens = shlex.split(command)
    index = tokens.index("pytest") + 1
    targets: list[str] = []
    skip_next = False
    for token in tokens[index:]:
        if skip_next:
            skip_next = False
        elif token in {"-m", "-n", "--dist"}:
            skip_next = True
        elif not token.startswith("-"):
            targets.append(token)
    return targets


def _needs(job: dict[str, object]) -> set[str]:
    needs = job.get("needs", [])
    if isinstance(needs, str):
        return {needs}
    return {str(entry) for entry in needs}


def _pytest_ini() -> dict[str, object]:
    pyproject = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    options = pyproject["tool"]["pytest"]["ini_options"]
    assert isinstance(options, dict)
    return options


def test_pytest_default_excludes_slow_and_registers_the_marker() -> None:
    """A bare pytest run is fast; --strict-markers knows the slow marker."""
    options = _pytest_ini()
    assert "-m 'not slow'" in str(options["addopts"])
    markers = options["markers"]
    assert isinstance(markers, list)
    assert any(str(marker).startswith("slow:") for marker in markers)


def test_pytest_marker_filters_override_the_default() -> None:
    """Both explicit -m expressions replace, not add to, the default filter."""

    def collected(expression: str) -> str:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "--collect-only",
                "-q",
                "-m",
                expression,
                "tests/unit/test_ci_config.py",
                "tests/integration/test_sketch_lines_gate.py",
            ],
            cwd=_REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        return result.stdout

    slow = collected("slow")
    assert "<Module test_sketch_lines_gate.py>" in slow
    assert "<Module test_ci_config.py>" not in slow

    everything = collected("slow or not slow")
    assert "<Module test_sketch_lines_gate.py>" in everything
    assert "<Module test_ci_config.py>" in everything


def _systems(job: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Return a job's systems on a pull request and after the merge."""
    match = re.fullmatch(
        r"\$\{\{ fromJSON\(github\.event_name == 'pull_request' && '(.+)' \|\| '(.+)'\) \}\}",
        job["strategy"]["matrix"]["os"],
    )
    assert match is not None, job["strategy"]["matrix"]["os"]
    return json.loads(match.group(1)), json.loads(match.group(2))


def test_a_new_push_cancels_only_the_pull_requests_old_run() -> None:
    """Outdated PR runs stop; every run on main finishes (#430)."""
    concurrency = _ci_workflow()["concurrency"]
    assert concurrency["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"
    assert "github.event.pull_request.number || github.run_id" in concurrency["group"]


def test_every_test_step_runs_in_parallel() -> None:
    """All pytest runs use every core (#430); the slow gates, with time limits, run alone."""
    env = _ci_workflow()["env"]
    assert env["OMP_NUM_THREADS"] == env["OPENBLAS_NUM_THREADS"] == "1"
    commands = [
        str(step["run"])
        for job in _ci_jobs().values()
        for step in job["steps"]
        if re.search(r"(run|-m) pytest ", str(step.get("run", "")))
    ]
    assert len(commands) >= 9
    serial = [c for c in commands if "-n auto --dist worksteal" not in c]
    assert serial == ["uv run pytest -v -m 'slow'"]


def test_documentation_only_changes_skip_no_required_check() -> None:
    """Only the extra jobs look at `changes`; a required check always runs (#430)."""
    jobs = _ci_jobs()
    skipping = {name for name, job in jobs.items() if "changes" in _needs(job)}
    assert skipping == {"test-older-python", "gui", "test-windows-macos", "installed-wheel"}
    for name in skipping:
        assert jobs[name]["if"] == "needs.changes.outputs.code == 'true'", name
    for name in ("lint", "typecheck", "test", "integration-rest", "build"):
        assert "if" not in jobs[name], name


def test_documentation_only_changes_are_told_apart() -> None:
    """The pattern of the `changes` job covers the documents and nothing else."""
    command = _run_command(_ci_jobs()["changes"], "Look for anything but documentation")
    match = re.search(r"grep -qvE '([^']+)'", command)
    assert match is not None
    documentation = re.compile(match.group(1))
    for path in ("README.md", "docs/GUI.md", "docs/images/gui/a.png", "skills/penpath/SKILL.md"):
        assert documentation.search(path), path
    for path in ("src/penpath/x.py", "tests/a.md", ".github/workflows/ci.yml", "uv.lock"):
        assert not documentation.search(path), path


def test_a_failure_on_main_opens_an_issue() -> None:
    """Every job that runs after the merge is watched (#430): no PR shows its failure."""
    jobs = _ci_jobs()
    report = jobs["main-failure"]
    assert _needs(report) == set(jobs) - {"changes", "coverage-report", "main-failure"}
    assert "github.event_name == 'push'" in report["if"]
    assert "contains(needs.*.result, 'failure')" in report["if"]
    assert report["permissions"]["issues"] == "write"


def test_ci_runs_every_fast_unit_and_integration_test() -> None:
    """The required jobs select everything but the slow gates."""
    jobs = _ci_jobs()
    rest_command = _run_command(jobs["integration-rest"], "Run integration tests")
    assert _pytest_targets(rest_command) == ["tests/integration"]
    assert "-m 'not slow'" in rest_command
    assert re.findall(r"--ignore=(\S+)", rest_command) == [
        "tests/integration/test_sketch_lines_gate.py"  # slow only
    ]

    unit_command = _run_command(jobs["test"], "Run unit tests with coverage")
    assert "tests/unit" in unit_command
    assert "-m 'not slow'" in unit_command


def test_required_ci_job_names_are_unchanged() -> None:
    """Slow gates add a job; the five required checks keep their names."""
    names = {str(job["name"]) for job in _ci_jobs().values()}
    assert {
        "Lint & Format",
        "Type Check (mypy)",
        "Unit Tests",
        "Integration Tests",
        "Build Wheel",
    } <= names


# Linux arm64 and Windows on ARM (#405).
_ARM_RUNNERS = ["ubuntu-24.04-arm", "windows-11-arm"]


def test_intel_mac_job_runs_the_tests_and_every_extra_off_pull_requests() -> None:
    """macos-latest is Apple silicon, so Intel Macs have a job on main and by hand."""
    job = _ci_jobs()["intel-mac"]

    assert job["runs-on"] == "macos-15-intel"
    assert "workflow_dispatch" in job["if"]
    assert "refs/heads/main" in job["if"]
    assert "x86_64" in _run_command(job, "Check that Python runs on Intel")
    assert ".[ml,gui]" in _run_command(job, "Install penpath with every extra")
    assert _pytest_targets(_run_command(job, "Run unit tests")) == ["tests/unit"]
    assert _pytest_targets(_run_command(job, "Run integration tests")) == ["tests/integration"]
    assert "scripts/smoke_test.py --ml" in _run_command(job, "Run the model-backed commands")
    assert "gui_native_check.py" in _run_command(job, "Walk through the GUI")


def test_windows_and_macos_jobs_run_unit_and_integration() -> None:
    """A non-Linux matrix runs the same non-slow unit and integration tests."""
    job = _ci_jobs()["test-windows-macos"]

    assert job["runs-on"] == "${{ matrix.os }}"
    assert _systems(job) == (
        ["windows-latest"],
        ["windows-latest", "macos-latest", *_ARM_RUNNERS],
    )
    assert "arm64" in _run_command(job, "Check that Python runs natively on ARM")

    unit = _run_command(job, "Run unit tests")
    assert _pytest_targets(unit) == ["tests/unit"]
    assert "-m 'not slow'" in unit

    integration = _run_command(job, "Run integration tests")
    assert _pytest_targets(integration) == ["tests/integration"]
    assert "-m 'not slow'" in integration
    assert "--ignore=tests/integration/test_sketch_lines_gate.py" in integration


def test_windows_and_macos_jobs_smoke_test_the_cli() -> None:
    """The non-Linux jobs run the smoke script (convert + gcode, output bytes checked)."""
    job = _ci_jobs()["test-windows-macos"]
    smoke = _run_command(job, "Smoke test (convert + gcode)")
    assert "scripts/smoke_test.py" in smoke


def test_installed_wheel_job_runs_penpath_from_a_clean_unactivated_venv() -> None:
    """Every OS pip installs the built wheel and runs it with vpype hidden from PATH."""
    job = _ci_jobs()["installed-wheel"]

    systems = ["ubuntu-latest", "windows-latest", "macos-latest", *_ARM_RUNNERS]
    assert _systems(job) == (systems[:2], systems)
    assert "arm64" in _run_command(job, "Check that Python runs natively on ARM")
    assert _job_python_versions(job) == ["3.13"]
    assert "uv build" in _run_command(job, "Build the wheel")
    command = _run_command(job, "Install the wheel into a clean venv and smoke test it")
    assert "python -m venv" in command
    assert 'pip install "${wheel}"' in command, "no extras: a plain install must bring vpype"
    assert "scripts/smoke_test.py" in command
    assert "--isolated-path" in command
    assert "--penpath" in command
    assert "activate" not in command
    assert "uv run" not in command


def test_installed_wheel_job_walks_through_the_gui() -> None:
    """The wheel's gui extra is installed and the walkthrough checks it runs from the wheel."""
    job = _ci_jobs()["installed-wheel"]

    name = "Walk through the GUI from the installed wheel"
    command = _run_command(job, name)
    assert "[gui]" in command
    assert "scripts/gui_native_check.py --installed" in command
    assert "activate" not in command
    assert "uv run" not in command
    step = next(s for s in job["steps"] if s.get("name") == name)
    assert step["env"]["QT_QPA_PLATFORM"] == "offscreen"


def test_ml_job_runs_the_models_on_every_os_with_a_model_cache() -> None:
    """The ml job installs the extra, caches the platform cache folder and runs --ml."""
    job = _ci_jobs()["ml-models"]

    assert "workflow_dispatch" in job["if"]
    assert "refs/heads/main" in job["if"]
    caches = {entry["os"]: entry["cache"] for entry in job["strategy"]["matrix"]["include"]}
    assert caches == {
        "ubuntu-latest": "~/.cache/penpath",
        "windows-latest": "~/AppData/Local/penpath/Cache",
        "macos-latest": "~/Library/Caches/penpath",
        "ubuntu-24.04-arm": "~/.cache/penpath",
        "windows-11-arm": "~/AppData/Local/penpath/Cache",
    }
    assert "--extra ml" in _run_command(job, "Sync dependencies")
    cache_step = next(step for step in job["steps"] if step.get("name") == "Cache the models")
    assert cache_step["uses"].startswith("actions/cache@")
    assert cache_step["with"]["path"] == "${{ matrix.cache }}"
    command = _run_command(job, "Run the model-backed commands")
    assert "scripts/smoke_test.py --ml" in command
    assert "--expect-cache" in command
    env = job.get("env", {})
    assert "PENPATH_CACHE_DIR" not in env
    assert "XDG_CACHE_HOME" not in env


def test_platform_specific_jobs_keep_lint_and_slow_gates_on_linux() -> None:
    """Only the test matrix leaves Linux; lint, mypy, slow and build stay there."""
    jobs = _ci_jobs()
    for name in (
        "lint",
        "typecheck",
        "test",
        "test-older-python",
        "integration-rest",
        "slow-gates",
        "build",
    ):
        assert jobs[name]["runs-on"] == "ubuntu-latest", name


def test_slow_quality_gates_run_only_on_main_push() -> None:
    """The main-only job selects slow tests; PR jobs select none of them."""
    jobs = _ci_jobs()
    slow = jobs["slow-gates"]

    assert slow["name"] == "Quality Gates (Slow)"
    assert slow["if"] == "github.event_name == 'push' && github.ref == 'refs/heads/main'"
    command = _run_command(slow, "Run slow quality gates")
    assert "-m 'slow'" in command
    assert "-m 'not slow'" not in command

    for name in ("test", "integration-rest"):
        commands = [str(step["run"]) for step in jobs[name]["steps"] if "run" in step]
        assert all("-m 'slow'" not in command for command in commands), name


def _nightly_workflow() -> dict[str, object]:
    workflow = yaml.safe_load((_WORKFLOWS_DIR / "nightly.yml").read_text(encoding="utf-8"))
    assert isinstance(workflow, dict)
    return workflow


def _nightly_jobs() -> dict[str, Any]:
    jobs = _nightly_workflow()["jobs"]
    assert isinstance(jobs, dict)
    assert set(jobs) == {"full-suite", "gui-native", "mutation"}
    return jobs


def _nightly_job() -> dict[str, object]:
    job = _nightly_jobs()["full-suite"]
    assert isinstance(job, dict)
    return job


def test_nightly_runs_on_schedule_and_by_hand_only() -> None:
    """A timer and workflow_dispatch start it; a pull request never does."""
    triggers = _nightly_workflow()[True]
    assert isinstance(triggers, dict)
    assert "schedule" in triggers
    assert "workflow_dispatch" in triggers
    assert "pull_request" not in triggers
    assert "push" not in triggers


def _nightly_script() -> Path:
    return _REPO_ROOT / "scripts" / "nightly.sh"


def _nightly_script_text() -> str:
    return _nightly_script().read_text(encoding="utf-8")


def test_nightly_workflow_calls_the_shared_runner() -> None:
    """The workflow delegates its workload to the script a user runs locally."""
    commands = [str(step["run"]) for step in _nightly_job()["steps"] if "run" in step]
    assert any("bash scripts/nightly.sh" in command for command in commands)
    for fragment in ("uv sync", "uv pip install", "/usr/bin/time", "uv run pytest"):
        assert not any(fragment in command for command in commands), fragment


def test_nightly_script_runs_full_unit_and_integration_suite() -> None:
    """One shared runner covers both test directories, including slow gates."""
    script = _nightly_script_text()
    assert "uv run pytest tests/unit tests/integration -vs -m 'slow or not slow'" in script
    assert "-m 'not slow'" not in script


def test_nightly_script_times_one_photo_conversion() -> None:
    """The shared runner records a wall-clock time for a real photo convert."""
    script = _nightly_script_text()
    assert "-f 'penpath convert wall time: %e s'" in script
    assert "--pfm-setting seed=42" in script
    assert "tests/fixtures/images/reference/photo.jpg" in script
    assert "-o /tmp/nightly-photo.svg" in script


def test_nightly_script_syncs_dev_and_vpype_extras() -> None:
    """The shared runner installs the same extras and test tools as the workflow."""
    script = _nightly_script_text()
    assert "uv sync --python 3.13 --extra dev --extra vpype" in script
    assert "uv pip install pytest pytest-cov" in script
    assert os.access(_nightly_script(), os.X_OK)


def test_nightly_command_is_documented() -> None:
    """The exact command a user runs appears in the README and testing guide."""
    for name in ("README.md", "docs/TESTING.md"):
        text = (_REPO_ROOT / name).read_text(encoding="utf-8")
        assert "bash scripts/nightly.sh" in text, name


_QT_APT_STEP = "Install Qt's EGL library"
"""The one allowed apt step: PySide6's wheels load libEGL, which ubuntu-latest lacks (#342)."""


def test_nightly_walks_through_the_gui_natively_on_windows_and_macos() -> None:
    """The native GUI check runs on the real window system and keeps its evidence (#353)."""
    job = _nightly_jobs()["gui-native"]
    assert job["strategy"]["matrix"]["os"] == ["windows-latest", "macos-latest"]
    assert job["strategy"]["matrix"]["scale"] == ["1", "2"]
    assert job["env"]["QT_SCALE_FACTOR"] == "${{ matrix.scale }}"
    assert "QT_QPA_PLATFORM" not in job.get("env", {}), "must not run offscreen"
    commands = [str(step.get("run", "")) for step in job["steps"]]
    assert any("scripts/gui_native_check.py --out gui-check" in c for c in commands)
    assert any("--extra gui" in c for c in commands)
    upload = next(
        s for s in job["steps"] if s.get("uses", "").startswith("actions/upload-artifact@")
    )
    assert upload["if"] == "always()"
    assert upload["with"]["path"] == "gui-check"
    assert (_REPO_ROOT / "scripts" / "gui_native_check.py").is_file()


def test_workflows_do_not_install_system_packages() -> None:
    """Dependencies come from wheels; apt steps broke on some runner images (#232).

    Only the Linux GUI jobs (CI's GUI tests, the PR walkthrough, #398, the
    installed wheel's walkthrough and the app build, #354) may install Qt's EGL
    library, in its own step.
    """
    for workflow in sorted(_WORKFLOWS_DIR.glob("*.yml")):
        data = yaml.safe_load(workflow.read_text(encoding="utf-8"))
        for name, job in data.get("jobs", {}).items():
            for step in job.get("steps", []):
                if "apt-get" not in str(step.get("run", "")):
                    continue
                gui_job = name in ("gui", "gui-screens", "installed-wheel") or (
                    (workflow.name, name) == ("apps.yml", "build")
                )
                allowed = gui_job and step.get("name") == _QT_APT_STEP
                assert allowed, f"{workflow.name} job {name} installs system packages with apt-get"
                assert step.get("if") == "runner.os == 'Linux'"


def test_gitattributes_keeps_text_files_lf() -> None:
    """Byte-exact fixtures must not gain CRLF on Windows checkouts (#235)."""
    attributes = (_REPO_ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "* text=auto eol=lf" in attributes
    for pattern in ("*.png binary", "*.jpg binary", "*.gz binary"):
        assert pattern in attributes


_COMMIT_PREFIX = re.compile(r"^(feat|fix|test|docs|refactor|perf|chore)\([a-z]+\)$")


def test_dependabot_updates_python_deps_and_actions_weekly() -> None:
    """Dependabot covers uv.lock and the workflows' actions; majors stay separate (#329)."""
    config = yaml.safe_load((_REPO_ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    assert config["version"] == 2
    updates = {entry["package-ecosystem"]: entry for entry in config["updates"]}
    assert set(updates) == {"uv", "github-actions"}
    for ecosystem, entry in updates.items():
        assert entry["directory"] == "/", ecosystem
        assert entry["schedule"]["interval"] == "weekly", ecosystem
        assert 0 < entry["open-pull-requests-limit"] <= 5, ecosystem
        assert _COMMIT_PREFIX.match(entry["commit-message"]["prefix"]), ecosystem
        for group in entry.get("groups", {}).values():
            assert "major" not in group["update-types"], ecosystem
    assert (_REPO_ROOT / "uv.lock").is_file()


_CI_TEST_DIRS = ("unit", "integration", "gui")


def test_every_test_file_is_in_a_folder_ci_runs() -> None:
    """CI runs tests/unit, tests/integration and tests/gui by path; others never run."""
    tests_dir = _REPO_ROOT / "tests"
    stray = sorted(
        str(path.relative_to(tests_dir))
        for path in tests_dir.rglob("test_*.py")
        if path.relative_to(tests_dir).parts[0] not in _CI_TEST_DIRS
    )
    assert stray == []


def test_gui_job_installs_vpype_for_the_parity_tests() -> None:
    """tests/gui/test_cli_parity.py compares vpype-optimised files (#395)."""
    job = _ci_jobs()["gui"]
    assert "--extra vpype" in _run_command(job, "Sync dependencies")


def test_nightly_runs_the_property_tests_with_random_examples() -> None:
    """PR CI uses the fixed `ci` hypothesis profile; the nightly explores (#397)."""
    script = (_REPO_ROOT / "scripts" / "nightly.sh").read_text(encoding="utf-8")
    assert 'export HYPOTHESIS_PROFILE="${HYPOTHESIS_PROFILE:-nightly}"' in script
    conftest = (_REPO_ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    assert 'register_profile(\n        "nightly"' in conftest
    assert "derandomize=True" in conftest


def _visual_diff_workflow() -> dict[Any, Any]:
    workflow = yaml.safe_load((_WORKFLOWS_DIR / "visual-diff.yml").read_text(encoding="utf-8"))
    assert isinstance(workflow, dict)
    return workflow


def test_visual_diff_runs_on_pull_requests_and_the_label() -> None:
    """Pushes to a PR and the visual-change label start it; main pushes don't (#396)."""
    triggers = _visual_diff_workflow()[True]
    pull_request = triggers["pull_request"]
    assert {"opened", "synchronize", "labeled", "unlabeled"} <= set(pull_request["types"])
    assert "src/**" in pull_request["paths"]
    assert "scripts/visual_diff.py" in pull_request["paths"]
    assert "push" not in triggers
    job = _visual_diff_workflow()["jobs"]["visual-diff"]
    assert "visual-change" in job["if"]


def test_visual_diff_draws_each_side_with_its_own_install() -> None:
    """The PR's script drives base's and head's own environments, then compares in head's."""
    steps = _visual_diff_workflow()["jobs"]["visual-diff"]["steps"]
    commands = "\n".join(str(step.get("run", "")) for step in steps)
    assert "base/.venv/bin/python head/scripts/visual_diff.py render" in commands
    assert "head/.venv/bin/python head/scripts/visual_diff.py render" in commands
    assert "head/.venv/bin/python head/scripts/visual_diff.py compare" in commands
    checkouts = [s for s in steps if str(s.get("uses", "")).startswith("actions/checkout")]
    assert any("base.sha" in str(s.get("with", {}).get("ref", "")) for s in checkouts)


def test_one_pr_comment_carries_the_drawing_and_gui_reports() -> None:
    """The comment job waits for both diffs and posts or updates one comment (#396, #398)."""
    jobs = _visual_diff_workflow()["jobs"]
    comment = jobs["comment"]
    assert set(comment["needs"]) == {"visual-diff", "gui-screens"}
    assert "always()" in comment["if"]
    post = next(s for s in comment["steps"] if "issues/comments" in str(s.get("run", "")))
    assert post["continue-on-error"] is True
    assert "<!-- penpath-visual-diff -->" in post["run"]  # marker: one comment, updated
    assert "visual-diff/report.md" in post["run"] and "gui-screens/report.md" in post["run"]


def test_gui_screens_walk_through_each_side_offscreen() -> None:
    """Base and PR each run their own walkthrough; the PR's script compares them (#398)."""
    job = _visual_diff_workflow()["jobs"]["gui-screens"]
    assert job["env"]["QT_QPA_PLATFORM"] == "offscreen"
    steps = {s.get("name"): s for s in job["steps"]}
    assert steps["Walk through on base"]["working-directory"] == "base"
    assert steps["Walk through on PR"]["working-directory"] == "head"
    assert "--stable-temp" in steps["Walk through on PR"]["run"]
    assert (
        "head/scripts/gui_screens_diff.py out/gui-base out/gui-head"
        in (steps["Compare screenshots"]["run"])
    )
    assert "--extra gui" in steps["Sync both environments"]["run"]


def _step(job: dict[str, Any], name: str) -> dict[str, Any]:
    for step in job["steps"]:
        if step.get("name") == name:
            return dict(step)
    raise AssertionError(f"No {name!r} step found in job")


def test_unit_integration_and_gui_coverage_combine_in_one_report() -> None:
    """Each suite uploads its data; the report job combines them (#399)."""
    jobs = _ci_jobs()
    suites = {
        "test": ("Run unit tests with coverage", "unit"),
        "integration-rest": ("Run integration tests", "integration"),
        "gui": ("Run GUI tests", "gui"),
    }
    for job_id, (step_name, suite) in suites.items():
        run = _step(jobs[job_id], step_name)
        assert "--cov=penpath" in run["run"], job_id
        assert run["env"]["COVERAGE_FILE"] == f"{suite}.coverage"
        upload = _step(jobs[job_id], "Upload the coverage data")
        assert upload["with"] == {
            "name": f"coverage-{suite}",
            "path": f"{suite}.coverage",
            "retention-days": 7,
        }
    assert _step(jobs["gui"], "Upload the coverage data")["if"] == "runner.os == 'Linux'"

    report = jobs["coverage-report"]
    assert set(report["needs"]) == set(suites)
    assert report["if"] == "always()"
    download = _step(report, "Download the coverage data")
    assert download["with"]["pattern"] == "coverage-*"
    assert "scripts/coverage_combine.py coverage-data" in _step(report, "Combine the suites")["run"]
    assert "Run tests with coverage XML" not in {s.get("name") for s in report["steps"]}


def test_unit_tests_keep_the_coverage_floor_without_the_gui() -> None:
    """The required Unit Tests check still fails under 75 %, measured on non-GUI code."""
    floor = _step(_ci_jobs()["test"], "Check the unit coverage floor")
    assert floor["env"]["COVERAGE_FILE"] == "unit.coverage"
    assert "--fail-under=75" in floor["run"]
    assert "--omit='*/penpath/gui/*'" in floor["run"]
    coverage = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"][
        "coverage"
    ]
    assert "omit" not in coverage["run"], "the GUI job's coverage must be recorded"
    assert coverage["run"]["relative_files"] is True


def test_nightly_mutation_tests_the_changed_modules_with_a_budget() -> None:
    """Run mutmut on the day's changed modules; report even when stopped (#399)."""
    job = _nightly_jobs()["mutation"]
    checkout = next(
        s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/checkout@")
    )
    assert checkout["with"]["fetch-depth"] == 0, "git log --since needs the history"
    run = _step(job, "Run mutmut on the changed modules")["run"]
    assert (
        'scripts/mutation_nightly.py --since "24 hours ago" --budget 120 --out mutation-report'
        in run
    )
    assert job["timeout-minutes"] > 120
    # A runaway mutant must not take the runner down, nor mutmut with it.
    assert "systemd-run --scope" in run
    assert "-p MemoryMax=" in run and "-p OOMPolicy=continue" in run
    assert "-p TasksMax=" in run
    assert "mutmut>=3.10,<4" in _step(job, "Install mutmut")["run"]
    summary = _step(job, "Report in the job summary")
    assert summary["if"] == "always()"
    assert "mutation-report/REPORT.md" in summary["run"] and "GITHUB_STEP_SUMMARY" in summary["run"]
    upload = _step(job, "Upload the report")
    assert upload["if"] == "always()"
    assert upload["with"]["path"] == "mutation-report"


def test_apps_are_tried_before_they_are_released() -> None:
    """The standalone apps draw something, unpacked and packed, before a release gets them."""
    workflow = yaml.safe_load((_WORKFLOWS_DIR / "apps.yml").read_text(encoding="utf-8"))
    build, release = workflow["jobs"]["build"], workflow["jobs"]["release"]
    assert "smoke_test.py" in _run_command(build, "Smoke test the command line")
    assert "--self-test" in _run_command(build, "Draw a photo in the window")
    assert "--self-test" in _run_command(build, "Try the packed app")
    assert release["needs"] == "build" and "tag" in release["if"]
    # Only the job that uploads may write to the repository.
    assert workflow["permissions"] == {"contents": "read"}
    assert "permissions" not in build
    for file in ("app.py", "penpath.spec", "windows.iss", "appimage.sh"):
        assert (_REPO_ROOT / "packaging" / file).is_file()
