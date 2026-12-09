"""Tests that the published package metadata matches the licence in the repository."""

from __future__ import annotations

import shutil
import subprocess
import tomllib
import zipfile
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_GPL_CLASSIFIER = "License :: OSI Approved :: GNU General Public License v3 or later (GPLv3+)"


def test_project_license_is_gplv3_or_later() -> None:
    """Pyproject declares the same or-later grant that README documents."""
    pyproject = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert pyproject["project"]["license"] == "GPL-3.0-or-later"
    assert pyproject["project"]["license-files"] == ["LICENSE"]


def test_classifier_agrees_with_license_expression() -> None:
    """No classifier still advertises the old MIT licence."""
    pyproject = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    classifiers = pyproject["project"]["classifiers"]

    assert _GPL_CLASSIFIER in classifiers
    assert not any("MIT" in classifier for classifier in classifiers)


def test_changelog_exists_for_documented_url() -> None:
    """The Changelog URL in pyproject points at a file users can open."""
    pyproject = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    url = pyproject["project"]["urls"]["Changelog"]

    assert url.endswith("/CHANGELOG.md")
    assert (_REPO_ROOT / "CHANGELOG.md").is_file()


def test_readme_states_the_gplv3_or_later_grant() -> None:
    """The LICENSE text alone does not say 'or later', so README must."""
    readme = (_REPO_ROOT / "README.md").read_text(encoding="utf-8")
    license_section = readme.split("## License", 1)[1].split("## Links", 1)[0]

    assert "either version 3 of the License, or (at your option) any later" in license_section
    assert "[LICENSE](LICENSE)" in license_section
    assert "MIT" not in license_section


def test_built_wheel_carries_gplv3_metadata_and_license(tmp_path: Path) -> None:
    """A user-installed wheel declares GPL-3.0-or-later and ships the full text."""
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not installed")

    result = subprocess.run(
        [uv, "build", "--wheel", "--out-dir", str(tmp_path)],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    wheels = list(tmp_path.glob("*.whl"))
    assert len(wheels) == 1
    with zipfile.ZipFile(wheels[0]) as wheel:
        names = wheel.namelist()
        metadata_names = [name for name in names if name.endswith(".dist-info/METADATA")]
        assert len(metadata_names) == 1
        metadata = wheel.read(metadata_names[0]).decode("utf-8").splitlines()
        assert "License-Expression: GPL-3.0-or-later" in metadata
        assert f"Classifier: {_GPL_CLASSIFIER}" in metadata
        assert any(name.endswith(".dist-info/licenses/LICENSE") for name in names)
