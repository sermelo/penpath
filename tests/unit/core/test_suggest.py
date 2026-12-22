"""Tests for the photo measurements and the suggestion rules (#254)."""

from __future__ import annotations

import shlex
from collections import Counter
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from penpath.core import suggest as module
from penpath.core.convert import draw_project
from penpath.core.image.depth_model import ModelError
from penpath.core.resolve import build_project
from penpath.core.session.jobs import big_models
from penpath.core.session.variants import with_values
from penpath.core.suggest import (
    MAX_PER_STYLE,
    RULES,
    SUGGESTIONS,
    PhotoFacts,
    advise,
    measure_photo,
    picture_kind,
    render_suggestions,
    share_masks,
    suggest,
)

ROOT = Path(__file__).parents[3]
SOURCES = ROOT / "docs" / "images" / "sources"
PLAIN = PhotoFacts(
    width=1600,
    height=1200,
    noise=0.5,
    tone_range=0.7,
    dark=0.2,
    colour=20.0,
    flat_colour=0.1,
    edges=0.08,
    straight=0.05,
    upright=0.2,
    skin=0.0,
)
FACTS = {
    "scene": PLAIN,
    "subject": replace(PLAIN, subject=0.4, background_edges=0.09),
    "person": replace(PLAIN, subject=0.4, background_edges=0.09, skin=0.2, person=True),
    "building": replace(PLAIN, straight=0.3, upright=0.7),
    "graphic": replace(PLAIN, flat_colour=0.97),
}


@pytest.fixture
def photo(tmp_path: Path) -> Path:
    """Small shaded disc on a light ground, with a space in its name."""
    rows, cols = np.mgrid[0:90, 0:120]
    grey = np.where((rows - 45) ** 2 + (cols - 60) ** 2 < 900, 40 + cols, 225).astype(np.uint8)
    path = tmp_path / "my photo.png"
    Image.fromarray(grey).convert("RGB").save(path)
    return path


@pytest.mark.parametrize("kind", list(RULES))
def test_kind_and_five_varied_suggestions(kind: str) -> None:
    advice = advise(FACTS[kind])
    assert advice.kind == kind
    assert len(advice.suggestions) == SUGGESTIONS
    styles = Counter(item.pfm.partition(":")[0] for item in advice.suggestions)
    assert max(styles.values()) <= MAX_PER_STYLE
    assert all(item.reason for item in advice.suggestions)


@pytest.mark.parametrize("kind", list(RULES))
def test_every_command_is_a_valid_project(kind: str, photo: Path) -> None:
    """Hardest case: every preparation at once. Building the project validates each name."""
    facts = replace(FACTS[kind], width=300, height=200, noise=15.0, tone_range=0.3, dark=0.8)
    for item in advise(facts).suggestions:
        project = item.project(photo, photo.with_suffix(".svg"))
        assert type(project).model_validate(project.model_dump()) == project
        assert [step.name for step in project.image.filters.steps][:2] == [
            "denoise",
            "shadows_highlights",
        ]
        assert project.image.upscale == "auto"
        assert project.image.auto_levels_clip == 0.5


def test_no_preparation_for_a_good_photo() -> None:
    advice = advise(FACTS["scene"])
    assert advice.notes == ()
    assert all(not item.filters and not item.image for item in advice.suggestions)


def test_background_is_only_removed_when_it_costs_ink() -> None:
    calm = replace(FACTS["person"], background_edges=0.0)
    assert not any("remove_background" in item.image for item in advise(calm).suggestions)
    busy = [item.image.get("remove_background") for item in advise(FACTS["person"]).suggestions]
    assert "people" in busy
    dark = replace(calm, background_ink=0.6)
    assert advise(dark).suggestions[0].image["remove_background"] == "people"


def test_an_unchecked_scene_starts_with_a_style_that_suits_subjects() -> None:
    assert advise(replace(PLAIN, subject=0.0)).suggestions[0].pfm == "regions"
    assert advise(PLAIN).suggestions[0].pfm == "flow_hatch"


def test_paper_follows_the_photo() -> None:
    assert {item.paper for item in advise(PLAIN).suggestions} == {"297x210"}
    portrait = replace(PLAIN, width=1200, height=1600)
    assert {item.paper for item in advise(portrait).suggestions} == {"a4"}


def test_command_quotes_the_photo_and_matches_the_arguments() -> None:
    item = advise(FACTS["person"]).suggestions[0]
    command = item.command("my photo.jpg", "out.svg")
    assert shlex.split(command) == ["penpath", *item.arguments("my photo.jpg", "out.svg")]
    assert "'my photo.jpg'" in command


@pytest.mark.parametrize(
    ("name", "kind"),
    [("cathedral.jpg", "scene"), ("cat_noisy.jpg", "scene"), ("owl.jpg", "scene")],
)
def test_without_models_no_subject_is_claimed(name: str, kind: str) -> None:
    facts = measure_photo(SOURCES / name, models=False)
    assert facts.subject is None
    assert picture_kind(facts) == kind


def test_grain_is_told_apart_from_texture() -> None:
    noisy = measure_photo(SOURCES / "cat_noisy.jpg", models=False).noise
    leaves = measure_photo(SOURCES / "olive_tree.jpg", models=False).noise
    assert noisy > 10.0 > 3.0 > leaves


def _masks(monkeypatch: pytest.MonkeyPatch, people: bool, anything: bool) -> None:
    def fake(_path: object, _photo: object, size: tuple[int, int], **_: object) -> object:
        box = np.zeros((size[1], size[0]), dtype=bool)
        box[size[1] // 4 : -size[1] // 4, size[0] // 4 : -size[0] // 4] = True
        return {"people": box & people, "any": box & anything}

    monkeypatch.setattr(module, "_subject_masks", fake)


@pytest.mark.parametrize(("colour", "person"), [((224, 172, 140), True), ((90, 140, 60), False)])
def test_people_need_skin(
    colour: tuple[int, int, int], person: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The people model also fires on animals and flowers, so skin decides."""
    _masks(monkeypatch, people=True, anything=True)
    image = Image.new("RGB", (400, 400), (60, 90, 160))
    ImageDraw.Draw(image).ellipse((110, 110, 290, 290), fill=colour)
    path = tmp_path / "blob.png"
    image.save(path)
    assert measure_photo(path).person is person


def test_a_stray_dark_blob_does_not_make_the_photo_dark(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake(_path: object, _photo: object, size: tuple[int, int], **_: object) -> object:
        blob = np.zeros((size[1], size[0]), dtype=bool)
        blob[:20, :20] = True
        return {"people": blob, "any": blob}

    monkeypatch.setattr(module, "_subject_masks", fake)
    image = Image.new("RGB", (400, 400), (200, 200, 200))
    ImageDraw.Draw(image).rectangle((0, 0, 20, 20), fill="black")
    path = tmp_path / "light.png"
    image.save(path)
    assert measure_photo(path).dark < 0.01


def test_models_are_not_used_on_a_grainy_photo(monkeypatch: pytest.MonkeyPatch) -> None:
    _masks(monkeypatch, people=True, anything=True)
    assert measure_photo(SOURCES / "cat_noisy.jpg").subject is None


def test_missing_models_become_a_note(photo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(*_args: object, **_kwargs: object) -> object:
        raise ModelError("needs the optional 'ml' extra")

    monkeypatch.setattr(module, "_subject_masks", missing)
    advice = suggest(photo)
    assert "needs the optional 'ml' extra" in advice.notes[0]
    assert not any("upscale" in item.image for item in advice.suggestions)
    assert len(advice.suggestions) == SUGGESTIONS


def test_sheet_shows_every_suggestion_and_reports_a_failure(photo: Path) -> None:
    advice = suggest(photo, models=False)
    broken = replace(advice.suggestions[1], settings={"no_such_setting": 1})
    advice = replace(advice, suggestions=(advice.suggestions[0], broken))
    sheet, errors = render_suggestions(advice, photo, workers=2, tile_px=200)
    assert list(errors) == [2]
    assert "no_such_setting" in errors[2]
    assert sheet.width > 3 * 200
    drawn = np.asarray(sheet.convert("L"))[-200:, 210:410]
    assert (drawn < 100).any()


@pytest.mark.parametrize("kind", list(RULES))
def test_session_values_give_the_drawing_of_the_command(kind: str, photo: Path) -> None:
    """In a session a suggestion replaces an earlier one; the page and pen stay."""
    base = build_project(photo, pfm="hatch", paper="a5", pen="red_fine")
    facts = replace(FACTS[kind], width=300, height=200, noise=9.0, tone_range=0.3)
    for item in advise(facts).suggestions:
        expected = item.project(photo, photo.with_suffix(".svg"))
        used = with_values(base, item.values())
        assert used.pfm == expected.pfm
        assert used.image == expected.image
        assert (used.paper, used.pen) == (base.paper, base.pen)
        base = used


def test_shared_masks_give_the_same_drawing(
    photo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every automatic mask becomes a file, and what is drawn stays the same."""
    from penpath.core.image import cutout

    def disc(image: Image.Image, _subject: str) -> np.ndarray:
        rows, cols = np.mgrid[0 : image.height, 0 : image.width]
        return ((rows - 45) ** 2 + (cols - 60) ** 2 < 900).astype(np.float64)

    monkeypatch.setenv("PENPATH_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(cutout, "subject_mask", disc)
    items = advise(FACTS["subject"]).suggestions
    folder = tmp_path / "shared"
    folder.mkdir()
    for item in (items[0], items[2], items[4]):  # filter mask, cut-out, background style
        project = replace(item, paper="80x60").project(photo, tmp_path / "x.svg")
        shared = share_masks(project, folder)
        assert big_models(project) == {"cutout"} and not big_models(shared)
        assert draw_project(shared).strokes_by_pen == draw_project(project).strokes_by_pen
    enlarged = replace(items[2], image={"remove_background": "any", "upscale": "auto"})
    project = enlarged.project(photo, tmp_path / "x.svg")
    assert share_masks(project, folder) is project
