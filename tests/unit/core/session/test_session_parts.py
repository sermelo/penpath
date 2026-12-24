"""Grouped parts of the photo as a session step (#469): layers, reopening, crops, seeds."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from penpath.core.layers import layer_areas
from penpath.core.models import Pen
from penpath.core.session import Session, copy_session, create_session, load_session, save_session
from penpath.core.session.image_steps import crop_rotate, current_image
from penpath.core.session.parts import (
    PartGroup,
    groups_of_parts,
    load_groups,
    merge_groups,
    split_groups,
    store_groups,
)
from penpath.core.session.replay import disable_step
from penpath.core.session.tree import SessionError

PARTS = np.repeat(np.repeat(np.array([[1, 2], [3, 4]], dtype=np.int32), 30, axis=0), 40, axis=1)
"""Four quarters of an 80 x 60 picture."""


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    photo = tmp_path / "photo.png"
    Image.linear_gradient("L").resize((80, 60)).convert("RGB").save(photo)
    folder = tmp_path / "s.penpath"
    create_session(folder, photo)
    return folder


@pytest.fixture
def session(folder: Path) -> Session:
    return load_session(folder).session


def _groups() -> list[PartGroup]:
    return [
        PartGroup("sky", frozenset({1, 2}), blank=True),
        PartGroup("tree", frozenset({3}), style="flow_hatch:single", density=0.5),
        PartGroup("ground", frozenset({4})),
    ]


def test_merge_then_split() -> None:
    groups = groups_of_parts(PARTS)
    assert [group.name for group in groups] == ["part 1", "part 2", "part 3", "part 4"]
    merged = merge_groups(groups, [2, 0])
    assert [sorted(group.numbers) for group in merged] == [[1, 3], [2], [4]]
    assert merged[0].name == "part 1"
    assert {group.numbers for group in split_groups(merged, [0, 1])} == {
        group.numbers for group in groups
    }


def test_only_groups_with_a_treatment_become_layers(session: Session, folder: Path) -> None:
    node = store_groups(session, folder, PARTS, _groups())
    assert node.kind == "draw" and session.active is node
    assert node.label == "parts: sky blank, tree flow_hatch:single"
    layers = node.draft().layers
    assert [layer.name for layer in layers] == ["sky", "tree"]
    (sky, tree), rest = layer_areas(layers, (80, 60))
    assert np.array_equal(sky, PARTS <= 2)
    assert np.array_equal(tree, PARTS == 3)
    assert np.array_equal(rest, PARTS == 4)


def test_groups_come_back_after_saving_elsewhere(
    session: Session, folder: Path, tmp_path: Path
) -> None:
    store_groups(session, folder, PARTS, _groups())
    save_session(session, folder)
    moved = copy_session(session, tmp_path / "moved.penpath", from_folder=folder).session
    for path in (folder / "assets").iterdir():
        path.unlink()
    found = load_groups(moved, moved.active, (80, 60))
    assert found is not None
    parts, groups = found
    assert [group.name for group in groups] == ["sky", "tree", "ground"]
    assert groups[0].blank and groups[1].density == 0.5 and groups[2].plain
    assert np.array_equal(parts == 3, PARTS == 4)


def test_a_step_without_parts_has_none(session: Session) -> None:
    assert load_groups(session, session.active, (80, 60)) is None


def test_a_project_s_own_layers_leave_a_rest(session: Session, folder: Path) -> None:
    node = store_groups(session, folder, PARTS, _groups())
    node.params = {}
    found = load_groups(session, node, (80, 60), rest="the rest")
    assert found is not None
    assert [group.name for group in found[1]] == ["sky", "tree", "the rest"]


def test_crop_and_rotate_take_the_masks_along(session: Session, folder: Path) -> None:
    store_groups(session, folder, PARTS, _groups())
    # Turned a quarter to the left, the right half is on top; keep that and a bit more.
    node = crop_rotate(session, folder, rotate=90, box=(0, 0, 60, 50))
    size = current_image(node).size
    assert size == (60, 50)
    (sky, tree), _rest = layer_areas(node.draft().layers, size)
    assert np.array_equal(sky, np.rot90(PARTS)[:50, :60] <= 2)
    assert np.array_equal(tree, np.rot90(PARTS)[:50, :60] == 3)


def test_a_part_cropped_away_is_dropped(session: Session, folder: Path) -> None:
    store_groups(session, folder, PARTS, _groups())
    node = crop_rotate(session, folder, box=(40, 0, 80, 60))
    assert [layer.name for layer in node.draft().layers] == ["sky"]


def test_masks_of_another_crop_are_refused(session: Session, folder: Path) -> None:
    crop = crop_rotate(session, folder, box=(0, 0, 80, 30))
    store_groups(session, folder, PARTS[:30], _groups()[:1])
    whole = disable_step(session, crop.id)
    replayed = next(iter(whole.nodes.values()))
    with pytest.raises(ValueError, match="before a crop"):
        layer_areas(replayed.draft().layers, current_image(replayed).size)


def test_layer_styles_get_a_fixed_seed(session: Session, folder: Path) -> None:
    group = PartGroup("tree", frozenset({3}), style="sketch_lines")
    layer = store_groups(session, folder, PARTS, [group]).draft().layers[0]
    assert layer.pfm is not None
    assert layer.pfm.settings.seed is not None


def test_several_pens_are_refused(session: Session, folder: Path) -> None:
    project = session.active.draft()
    project.pen, project.pens = None, [Pen(name="a", width_mm=0.3), Pen(name="b", width_mm=0.3)]
    session.apply("finish", project)
    with pytest.raises(SessionError, match="several pens"):
        store_groups(session, folder, PARTS, _groups())
