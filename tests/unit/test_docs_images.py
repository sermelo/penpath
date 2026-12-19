"""Guard the user-facing docs' image layout: links resolve, task-id paths are gone."""

from __future__ import annotations

import re
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
# Markdown targets only, so CLI output names in fenced commands are not treated as links.
_LINK = re.compile(r"\]\(([^)\s]+\.(?:png|jpg|jpeg|svg))\)")
_DOC_LINKS = (
    (_REPO_ROOT / "README.md", _REPO_ROOT),
    (_REPO_ROOT / "docs" / "FEATURES.md", _REPO_ROOT / "docs"),
    (_REPO_ROOT / "docs" / "GALLERY.md", _REPO_ROOT / "docs"),
    (_REPO_ROOT / "docs" / "GUI.md", _REPO_ROOT / "docs"),
)
_TEXT_FILES = (_REPO_ROOT / "README.md", *_REPO_ROOT.glob("docs/*.md"))


def test_every_local_doc_image_link_exists() -> None:
    """A reader never hits a broken image link in README, FEATURES, GALLERY or GUI."""
    for doc, base in _DOC_LINKS:
        targets = _LINK.findall(doc.read_text(encoding="utf-8"))
        local = [target for target in targets if not target.startswith(("http://", "https://"))]
        assert local, f"{doc.name} has no local image links"
        missing = [target for target in local if not (base / target).is_file()]
        assert not missing, f"{doc.name} links missing images: {missing}"


def test_no_task_id_or_previews_image_paths_remain() -> None:
    """Evidence lives in feature folders now, not in task-id or previews trees."""
    for doc in _TEXT_FILES:
        text = doc.read_text(encoding="utf-8")
        assert "images/luc-" not in text, f"{doc} still links a task-id image folder"
        assert "previews/" not in text, f"{doc} still links the removed previews tree"
