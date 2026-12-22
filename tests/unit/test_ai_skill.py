"""The AI skill (``skills/penpath``) is well formed and matches what penpath offers.

Its commands run in ``tests/integration/test_readme_commands.py``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from PIL import Image

from penpath.core.drawing.registry import list_pfms
from penpath.core.profiles import list_profile_sources
from penpath.core.project import load_yaml

_ROOT = Path(__file__).resolve().parents[2]
_SKILL = _ROOT / "skills" / "penpath"
_FILES = sorted(_SKILL.rglob("*.md"))
_TABLE_NAME = re.compile(r"^\| `([a-z0-9_]+)`", re.MULTILINE)
_LINK = re.compile(r"\]\(([^)\s]+)\)")


def _read(name: str) -> str:
    return (_SKILL / name).read_text(encoding="utf-8")


def test_frontmatter_follows_the_agent_skills_format() -> None:
    """``name`` matches the folder; the description fits the format's limit."""
    _, frontmatter, body = _read("SKILL.md").split("---\n", 2)
    meta = yaml.safe_load(frontmatter)
    assert set(meta) == {"name", "description"}
    assert meta["name"] == _SKILL.name
    assert 100 < len(meta["description"]) <= 1024
    assert "Use when" in meta["description"]
    assert len(body.splitlines()) < 500, "move details to references/"


def test_the_style_table_lists_every_pfm() -> None:
    """A new or removed style must be added to or removed from the skill."""
    assert sorted(_TABLE_NAME.findall(_read("references/styles.md"))) == sorted(list_pfms())


def test_the_machine_table_lists_every_builtin_profile(tmp_path: Path) -> None:
    """The profiles an agent can pick are the ones penpath ships."""
    builtin = list_profile_sources(tmp_path / "none.yaml")
    assert sorted(_TABLE_NAME.findall(_read("references/machine.md"))) == sorted(builtin)


def test_links_point_at_files_inside_the_skill() -> None:
    """The folder is copied on its own, so a link must not leave it."""
    linked = set()
    for file in _FILES:
        for target in _LINK.findall(file.read_text(encoding="utf-8")):
            if target.startswith(("https://", "#")):
                continue
            path = (file.parent / target).resolve()
            assert path.is_file(), f"{file.name}: {target}"
            assert path.is_relative_to(_SKILL), f"{file.name}: {target}"
            linked.add(path)
    assert linked == {f for f in _FILES if f.name != "SKILL.md"}, "a reference nobody links"


def test_the_project_example_loads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The project file an agent copies is valid."""
    monkeypatch.chdir(tmp_path)
    Image.new("RGB", (8, 8), "white").save("photo.jpg")
    (example,) = re.findall(r"```yaml\n(.*?)```", _read("references/styles.md"), re.DOTALL)
    Path("project.yaml").write_text(example, encoding="utf-8")
    project = load_yaml(Path("project.yaml"))
    assert project.pfm.pfm_type == "flow_hatch"
