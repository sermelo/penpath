"""Project model and file support for ``background_pen`` / ``subject_outline`` (#255)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image
from pydantic import ValidationError

from penpath.core.drawing.pfm_hatch import HatchSettings
from penpath.core.image.pipeline import FilterPipeline
from penpath.core.models import ImageRef, Paper, Pen, Project, make_pfm_settings
from penpath.core.project import load_yaml, save_yaml


def _project(tmp_path: Path, **extra: object) -> Project:
    photo = tmp_path / "photo.png"
    Image.new("L", (8, 8), 128).save(photo)
    return Project(
        image=ImageRef(path=photo, filters=FilterPipeline(), subject_outline=True),
        paper=Paper(name="A4", width_mm=210, height_mm=297),
        pfm=make_pfm_settings("hatch", HatchSettings()),
        output_path=tmp_path / "out.svg",
        **extra,  # type: ignore[arg-type]
    )


def test_background_pen_round_trips_through_a_project_file(tmp_path: Path) -> None:
    grey = Pen(name="grey", width_mm=0.4, color="#8a8a8a")
    project = _project(tmp_path, pen=Pen(name="fine", width_mm=0.3), background_pen=grey)
    path = tmp_path / "project.yaml"
    save_yaml(project, path)
    assert "background_pen:" in path.read_text()
    loaded = load_yaml(path)
    assert loaded.background_pen == grey
    assert loaded.image.subject_outline is True


def test_background_pen_needs_a_single_pen(tmp_path: Path) -> None:
    pens = [Pen(name="a", width_mm=0.3), Pen(name="b", width_mm=0.3, color="#ff0000")]
    with pytest.raises(ValidationError, match="single 'pen'"):
        _project(tmp_path, pens=pens, background_pen=Pen(name="grey", width_mm=0.3))
