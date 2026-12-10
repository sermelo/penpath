"""Every project-file example in the docs loads with the real loader."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from PIL import Image

from penpath.core.project import load_yaml

ROOT = Path(__file__).resolve().parents[2]
DOCS = [ROOT / "README.md", ROOT / "docs" / "CLI.md"]
_YAML_BLOCK = re.compile(r"```yaml\n(.*?)```", re.DOTALL)


def _project_examples() -> list[tuple[str, str]]:
    """``(label, yaml)`` for each YAML block that is a whole project file."""
    examples = []
    for doc in DOCS:
        for index, block in enumerate(_YAML_BLOCK.findall(doc.read_text(encoding="utf-8"))):
            # Machine profiles also start with ``version: 1``; projects have ``image:``.
            is_project = re.search(r"^image:$", block, re.MULTILINE)
            if is_project and re.search(r"^version: 1$", block, re.MULTILINE):
                examples.append((f"{doc.name}#{index}", block))
    return examples


EXAMPLES = _project_examples()


def test_the_docs_have_project_examples() -> None:
    assert len(EXAMPLES) >= 4  # README: example + minimal; CLI.md: full + minimal


@pytest.mark.parametrize(("label", "text"), EXAMPLES, ids=[label for label, _ in EXAMPLES])
def test_project_example_loads(
    label: str, text: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    Image.new("RGB", (8, 8), "white").save(tmp_path / "photo.jpg")
    project_file = tmp_path / "project.yaml"
    project_file.write_text(text, encoding="utf-8")
    project = load_yaml(project_file)
    assert project.image.path.name == "photo.jpg", label
