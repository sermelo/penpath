"""Replay: edit a step in the middle, disable a step, conflicts, image reruns (#338)."""

from __future__ import annotations

from pathlib import Path

import pytest

from penpath.core.resolve import build_project
from penpath.core.session import (
    ReplayError,
    Session,
    Vary,
    apply_variants,
    disable_step,
    edit_step,
    replay_info,
    replay_onto,
    with_values,
)

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "images" / "reference"
CIRCLE = FIXTURES / "circle.png"
SPHERE = FIXTURES / "sphere.png"
GRADIENT = FIXTURES / "gradient.png"
SEED = "pfm.settings.seed"
DENSITY = "pfm.settings.dot_density"
SPLIT = "image.palette_split"


def _step(session: Session, values: dict[str, object], kind: str = "draw", label: str = ""):
    """Apply ``values`` on the active node as a new step."""
    project = with_values(session.active.draft(), values)
    return session.apply(kind, project, {"set": values}, label=label)  # type: ignore[arg-type]


def _chain() -> tuple[Session, list[str]]:
    """Make root -> a (density 0.5) -> b (seed 3) -> c (palette nearest); c active."""
    session = Session(build_project(CIRCLE, pfm="stipple", settings={"seed": 7}))
    ids = [
        _step(session, {DENSITY: 0.5}, label="a").id,
        _step(session, {SEED: 3}, label="b").id,
        _step(session, {SPLIT: "nearest"}, label="c").id,
    ]
    return session, ids


def _get(session: Session, node_id: str, key: str) -> object:
    project = session.node(node_id).draft()
    return {
        SEED: project.pfm.settings.seed,  # type: ignore[union-attr]
        DENSITY: project.pfm.settings.dot_density,  # type: ignore[union-attr]
        SPLIT: project.image.palette_split,
    }[key]


# -- edit as new branch --------------------------------------------------------------


def test_edit_makes_a_sibling_and_replays_the_later_steps() -> None:
    """The edited value reaches the end of the new chain; the old chain is untouched."""
    session, (a, b, c) = _chain()
    count = len(session)

    result = edit_step(session, a, {DENSITY: 0.8})

    assert result.base.parent == session.node(a).parent
    assert result.base.params["edited_from"] == a
    assert list(result.nodes) == [b, c]
    new_c = result.nodes[c]
    chain = [n.id for n in session.path(new_c.id)][1:]
    assert chain == [result.base.id, result.nodes[b].id, new_c.id]
    assert _get(session, new_c.id, DENSITY) == 0.8
    assert _get(session, new_c.id, SEED) == 3
    assert _get(session, new_c.id, SPLIT) == "nearest"
    assert _get(session, c, DENSITY) == 0.5
    assert len(session) == count + 3
    # The user was looking at c: they now look at its copy.
    assert session.active_id == new_c.id
    assert [n.label for n in session.path(new_c.id)][2:] == ["b", "c"]
    assert replay_info(new_c) == {"of": c}
    assert new_c.status == "new"


def test_later_value_wins_and_is_recorded() -> None:
    """A later step that set the edited key keeps its value and says so."""
    session = Session(build_project(CIRCLE, pfm="stipple", settings={"seed": 7}))
    a = _step(session, {SEED: 1}).id
    b = _step(session, {SEED: 2}).id
    c = _step(session, {SPLIT: "nearest"}).id

    result = edit_step(session, a, {SEED: 5})

    assert _get(session, result.base.id, SEED) == 5
    assert _get(session, result.nodes[b].id, SEED) == 2
    assert replay_info(result.nodes[b])["overridden"] == [SEED]
    assert "overridden" not in replay_info(result.nodes[c])


def test_a_later_step_setting_the_same_value_is_no_conflict() -> None:
    """Only a value that actually replaces the edit counts as overridden."""
    session = Session(build_project(CIRCLE, pfm="stipple", settings={"seed": 7}))
    a = _step(session, {SEED: 1}).id
    b = _step(session, {SEED: 2}).id

    result = edit_step(session, a, {SEED: 2})

    assert "overridden" not in replay_info(result.nodes[b])


def test_edit_replays_the_whole_branch_with_groups() -> None:
    """Every branch below the edited step is rebuilt; an unresolved group gets a new group."""
    session, (a, b, _c) = _chain()
    session.checkout(b)
    group, variants = apply_variants(session, "draw", [Vary(SEED, [10, 11])])
    session.checkout(variants[1].id)

    result = edit_step(session, a, {DENSITY: 0.9})

    assert len(result.nodes) == 4
    assert set(result.groups) == {group.id}
    copies = session.members(result.groups[group.id].id)
    assert [_get(session, n.id, SEED) for n in copies] == [10, 11]
    assert all(_get(session, n.id, DENSITY) == 0.9 for n in copies)
    assert session.active_id == result.nodes[variants[1].id].id
    assert result.groups[group.id].name.endswith("(replay)")


def test_resolved_groups_are_not_copied() -> None:
    """Replayed members of a resolved group are plain nodes."""
    session, (a, b, _c) = _chain()
    session.checkout(b)
    group, variants = apply_variants(session, "draw", [Vary(SEED, [10, 11])])
    session.pin(variants[0].id)
    session.resolve_group(group.id)

    result = edit_step(session, a, {DENSITY: 0.9})

    assert result.groups == {}
    assert result.nodes[variants[0].id].group is None
    assert not result.nodes[variants[0].id].pinned


def test_through_replays_only_one_path() -> None:
    """``through`` limits the replay to the path down to one node."""
    session, (a, b, c) = _chain()
    session.checkout(b)
    other = _step(session, {SPLIT: "mix"}).id

    result = edit_step(session, a, {DENSITY: 0.9}, through=other)

    assert list(result.nodes) == [b, other]
    assert c not in result.nodes


def test_through_must_be_below_the_step() -> None:
    """A node outside the branch is refused and nothing is made."""
    session, (a, b, _c) = _chain()
    count = len(session)

    with pytest.raises(ReplayError, match="not below"):
        edit_step(session, b, {DENSITY: 0.9}, through=a)
    assert len(session) == count


def test_edit_refuses_the_root_and_empty_values() -> None:
    """The root has no siblings; an edit must change something."""
    session, (a, _b, _c) = _chain()
    with pytest.raises(ReplayError, match="root"):
        edit_step(session, session.root_id, {SEED: 1})
    with pytest.raises(ReplayError, match="at least one"):
        edit_step(session, a, {})


def test_a_bad_edit_makes_nothing() -> None:
    """An unknown key or invalid value stops the edit before any node is made."""
    session, (a, _b, _c) = _chain()
    count = len(session)
    active = session.active_id

    with pytest.raises(ReplayError, match="unknown key"):
        edit_step(session, a, {"pfm.settings.nope": 1})
    assert len(session) == count
    assert session.active_id == active


def test_edit_a_leaf() -> None:
    """Editing the last step just makes the sibling and looks at it."""
    session, (_a, _b, c) = _chain()

    result = edit_step(session, c, {SPLIT: "mix"})

    assert result.nodes == {}
    assert session.active_id == result.base.id
    assert _get(session, result.base.id, SPLIT) == "mix"


def test_switching_the_pfm_drops_settings_of_the_old_one() -> None:
    """A later step's setting the new PFM lacks is reported as dropped."""
    session, (a, b, c) = _chain()
    session.checkout(b)
    d = _step(session, {DENSITY: 0.7}).id

    result = edit_step(session, a, {"pfm": "hatch"})

    assert replay_info(result.nodes[d])["dropped"] == [DENSITY]
    assert session.node(result.nodes[c].id).draft().pfm.pfm_type == "hatch"


# -- disable step ------------------------------------------------------------------


def test_disable_replays_onto_the_parent() -> None:
    """The step's change is gone from the new chain, later changes stay."""
    session, (a, b, c) = _chain()

    result = disable_step(session, b)

    assert result.base.id == a
    assert [n.id for n in session.path(result.nodes[c].id)][:2] == [session.root_id, a]
    assert _get(session, result.nodes[c].id, SEED) == 7
    assert _get(session, result.nodes[c].id, SPLIT) == "nearest"
    assert _get(session, result.nodes[c].id, DENSITY) == 0.5
    assert session.active_id == result.nodes[c].id
    assert _get(session, c, SEED) == 3


def test_disable_a_leaf_goes_to_the_parent() -> None:
    """Nothing below: nothing made, the parent becomes active."""
    session, (_a, b, c) = _chain()
    count = len(session)

    result = disable_step(session, c)

    assert result.nodes == {}
    assert session.active_id == b
    assert len(session) == count


def test_disable_records_a_later_step_that_set_the_same_key() -> None:
    """A later step setting the disabled step's key keeps it, and says so."""
    session = Session(build_project(CIRCLE, pfm="stipple", settings={"seed": 7}))
    a = _step(session, {SEED: 1}).id
    b = _step(session, {SEED: 2}).id

    result = disable_step(session, a)

    assert _get(session, result.nodes[b].id, SEED) == 2
    assert replay_info(result.nodes[b])["overridden"] == [SEED]


def test_disable_refuses_the_root() -> None:
    """The opened photo cannot be left out."""
    session, _ids = _chain()
    with pytest.raises(ReplayError, match="root"):
        disable_step(session, session.root_id)


# -- image steps ---------------------------------------------------------------------


def _image_step(session: Session, photo: Path) -> str:
    project = session.active.draft()
    project.image.path = photo
    return session.apply("image", project, {"step": "cutout"}, label="cutout").id


def test_image_step_after_a_changed_picture_is_marked_for_rerun() -> None:
    """A replayed image step whose input changed is stale; later steps only inherit the flag."""
    session = Session(build_project(CIRCLE, pfm="stipple", settings={"seed": 7}))
    crop = _image_step(session, SPHERE)
    cut = _image_step(session, GRADIENT)
    image2 = _image_step(session, SPHERE)
    draw = _step(session, {SEED: 4}).id

    result = edit_step(session, crop, {"image.auto_orient": False})

    assert session.node(result.nodes[cut].id).status == "stale"
    assert replay_info(result.nodes[cut])["rerun"] is True
    assert session.node(result.nodes[image2].id).status == "stale"
    assert session.node(result.nodes[draw].id).status == "new"
    assert "rerun" not in replay_info(result.nodes[draw])


def test_image_step_with_the_same_input_is_copied() -> None:
    """Editing a draw step leaves a later image step's asset valid."""
    session = Session(build_project(CIRCLE, pfm="stipple", settings={"seed": 7}))
    a = _step(session, {SEED: 1}).id
    cut = _image_step(session, SPHERE)

    result = edit_step(session, a, {SEED: 2})

    copy = result.nodes[cut]
    assert copy.status == "new"
    assert "rerun" not in replay_info(copy)
    assert session.node(copy.id).draft().image.path == SPHERE


# -- replay_onto ---------------------------------------------------------------------


def test_replay_onto_a_sibling_made_elsewhere() -> None:
    """A sibling made by another step (e.g. a new cut-out) gets the old later steps."""
    session = Session(build_project(CIRCLE, pfm="stipple", settings={"seed": 7}))
    cut = _image_step(session, SPHERE)
    b = _step(session, {SEED: 4}).id
    session.checkout(session.root_id)
    new_cut = _image_step(session, GRADIENT)
    session.checkout(b)

    result = replay_onto(session, cut, new_cut)

    assert result.base.id == new_cut
    assert session.node(result.nodes[b].id).parent == new_cut
    assert session.node(result.nodes[b].id).draft().image.path == GRADIENT
    assert _get(session, result.nodes[b].id, SEED) == 4


def test_replay_onto_a_descendant_is_refused() -> None:
    """Replaying a branch into itself is refused."""
    session, (a, b, _c) = _chain()
    with pytest.raises(ReplayError, match="descendant"):
        replay_onto(session, a, b)
    with pytest.raises(ReplayError, match="itself"):
        replay_onto(session, a, a)


def test_replayed_nodes_survive_save_and_load(tmp_path: Path) -> None:
    """The replay record is plain JSON in the node's parameters."""
    from penpath.core.session import create_session, load_session, save_session

    folder = tmp_path / "s.penpath"
    session = create_session(folder, CIRCLE)
    a = _step(session, {SEED: 1}).id
    b = _step(session, {SEED: 2}).id
    result = edit_step(session, a, {SEED: 5})
    save_session(session, folder)

    again = load_session(folder).session
    assert replay_info(again.node(result.nodes[b].id)) == {"of": b, "overridden": [SEED]}
