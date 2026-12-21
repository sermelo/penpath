"""The session history tree (#335): apply, checkout, undo/redo, delete, groups, diff."""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from pathlib import Path

import pytest

from penpath.core.drawing.pfm_sketch_lines import SketchLinesSettings
from penpath.core.drawing.pfm_stipple import StippleSettings
from penpath.core.image.pipeline import FilterPipeline
from penpath.core.models import ImageRef, Paper, Pen, Project, make_pfm_settings
from penpath.core.session import (
    ABSENT,
    Change,
    Group,
    Session,
    SessionError,
    SessionState,
    diff_projects,
    fix_seed,
)
from penpath.core.session.tree import SEED_RANGE

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
CIRCLE = FIXTURES / "images" / "reference" / "circle.png"
SESSION_SRC = Path(__file__).resolve().parents[4] / "src" / "penpath" / "core" / "session"
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


def _project(seed: int = 1) -> Project:
    filters = FilterPipeline()
    filters.add_step("grayscale", method="luminance")
    return Project(
        image=ImageRef(path=CIRCLE, filters=filters),
        paper=Paper(name="A4", width_mm=210, height_mm=297),
        pen=Pen(name="fine", width_mm=0.3, color="#000000"),
        pfm=make_pfm_settings("sketch_lines", SketchLinesSettings(seed=seed)),
        output_path=Path("out.svg"),
    )


def _session() -> Session:
    return Session(_project(), params={"path": str(CIRCLE)}, clock=lambda: NOW)


def _step(session: Session, seed: int, **kwargs: object) -> str:
    """Apply a draw step that changes the seed; return the new node's id."""
    return session.apply("draw", _project(seed), {"seed": seed}, **kwargs).id  # type: ignore[arg-type]


# -- root and reading -------------------------------------------------------


def test_new_session_has_an_active_open_root() -> None:
    """The opened photo is the root and the active node."""
    session = _session()

    root = session.root
    assert root.id == "n1"
    assert root.kind == "open"
    assert root.parent is None
    assert root.label == "circle.png"
    assert root.params == {"path": str(CIRCLE)}
    assert root.created == NOW
    assert root.status == "new"
    assert session.active is root
    assert len(session) == 1


def test_snapshots_are_copies() -> None:
    """Changing the project passed in, or a draft, never changes a stored node."""
    project = _project(5)
    session = Session(project)
    project.pfm = make_pfm_settings("sketch_lines", SketchLinesSettings(seed=99))
    draft = session.root.draft()
    draft.paper = Paper(name="A5", width_mm=148, height_mm=210)

    assert session.root.project.pfm.settings.seed == 5  # type: ignore[union-attr]
    assert session.root.project.paper.name == "A4"


def test_unknown_node_raises() -> None:
    """Looking up a missing node is a SessionError."""
    with pytest.raises(SessionError, match="no node"):
        _session().node("n9")


# -- apply, branches, checkout ----------------------------------------------


def test_apply_makes_an_active_child() -> None:
    """Apply adds a child of the active node and moves to it."""
    session = _session()
    child = session.apply("image", _project(), {"filter": "clahe"}, label="clahe")

    assert child.parent == "n1"
    assert child.kind == "image"
    assert child.label == "clahe"
    assert session.active is child
    assert [n.id for n in session.children("n1")] == [child.id]


def test_apply_on_a_node_with_children_starts_a_sibling_branch() -> None:
    """Going back and applying again keeps the old branch."""
    session = _session()
    first = _step(session, 2)
    session.checkout("n1")
    second = _step(session, 3)

    assert [n.id for n in session.children("n1")] == [first, second]
    assert session.node(first).project.pfm.settings.seed == 2  # type: ignore[union-attr]
    assert [n.id for n in session] == ["n1", first, second]


@pytest.mark.parametrize("kind", ["open", "output"])
def test_apply_refuses_open_and_unknown_kinds(kind: str) -> None:
    """Only image, draw and finish steps can be applied."""
    with pytest.raises(SessionError, match="cannot apply"):
        _session().apply(kind, _project())  # type: ignore[arg-type]


def test_path_runs_from_root() -> None:
    """path() gives the breadcrumb from the root down."""
    session = _session()
    a = _step(session, 2)
    b = _step(session, 3)

    assert [n.id for n in session.path(b)] == ["n1", a, b]


# -- undo / redo -------------------------------------------------------------


def test_undo_goes_to_the_parent_and_stops_at_the_root() -> None:
    """Undo selects the parent; at the root it does nothing."""
    session = _session()
    a = _step(session, 2)
    _step(session, 3)

    assert session.undo().id == a  # type: ignore[union-attr]
    assert session.undo().id == "n1"  # type: ignore[union-attr]
    assert session.undo() is None
    assert session.active_id == "n1"


def test_redo_follows_the_last_used_child() -> None:
    """Redo goes back down the branch you came from, not the newest one."""
    session = _session()
    a = _step(session, 2)
    a1 = _step(session, 3)
    session.checkout("n1")
    _step(session, 4)  # newer sibling branch
    session.checkout(a1)  # back on the first branch
    session.undo()
    session.undo()

    assert session.redo().id == a  # type: ignore[union-attr]
    assert session.redo().id == a1  # type: ignore[union-attr]
    assert session.redo() is None


def test_redo_without_history_takes_the_newest_child() -> None:
    """A node never descended from redoes into its newest child."""
    session = _session()
    a = _step(session, 2)
    session.checkout("n1")
    b = _step(session, 3)
    session.checkout(a)
    session._last_child.clear()  # as if loaded without history
    session.checkout("n1")

    assert session.redo().id == b  # type: ignore[union-attr]


# -- node details ------------------------------------------------------------


def test_label_note_pin_status() -> None:
    """The mutable details of a node."""
    session = _session()
    a = _step(session, 2)
    session.set_label(a, "seed 2")
    session.set_note(a, "nice")
    session.pin(a)
    session.set_status(a, "ready")

    node = session.node(a)
    assert (node.label, node.note, node.pinned, node.status) == ("seed 2", "nice", True, "ready")
    session.pin(a, False)
    assert not node.pinned
    with pytest.raises(SessionError, match="unknown status"):
        session.set_status(a, "done")  # type: ignore[arg-type]


# -- delete ------------------------------------------------------------------


def test_delete_removes_the_branch_and_moves_active_up() -> None:
    """Deleting a branch with the active node in it selects its parent."""
    session = _session()
    a = _step(session, 2)
    a1 = _step(session, 3)
    session.checkout("n1")
    b = _step(session, 4)
    session.checkout(a1)

    assert session.delete_plan(a) == [a, a1]
    assert session.delete(a) == [a, a1]
    assert session.active_id == "n1"
    assert [n.id for n in session] == ["n1", b]
    assert session.redo().id == b  # type: ignore[union-attr]


def test_delete_keeps_active_outside_the_branch() -> None:
    """Deleting another branch leaves the active node alone."""
    session = _session()
    a = _step(session, 2)
    session.checkout("n1")
    b = _step(session, 3)
    session.delete(a)

    assert session.active_id == b


def test_delete_refuses_the_root() -> None:
    """The root can't be deleted, even with force."""
    with pytest.raises(SessionError, match="root"):
        _session().delete("n1", force=True)


def test_delete_refuses_pinned_unless_forced() -> None:
    """A pinned node anywhere in the branch protects it."""
    session = _session()
    a = _step(session, 2)
    a1 = _step(session, 3)
    session.pin(a1)

    with pytest.raises(SessionError, match="pinned"):
        session.delete(a)
    assert len(session) == 3
    assert session.delete(a, force=True) == [a, a1]


def test_ids_are_never_reused() -> None:
    """A node made after a delete gets a fresh id."""
    session = _session()
    a = _step(session, 2)
    session.delete(a)

    assert _step(session, 3) != a


# -- groups ------------------------------------------------------------------


def _density_group(session: Session) -> tuple[str, list[str]]:
    """Three sibling variants under a new draw node."""
    base = _step(session, 2)
    group = session.new_group("seed sweep")
    members = []
    for seed in (10, 11, 12):
        session.checkout(base)
        members.append(_step(session, seed, group=group.id))
    return group.id, members


def test_group_members_and_lookup() -> None:
    """Variants applied with a group are its members."""
    session = _session()
    gid, members = _density_group(session)

    assert session.group(gid).name == "seed sweep"
    assert [n.id for n in session.members(gid)] == members
    assert [g.id for g in session.groups] == [gid]
    with pytest.raises(SessionError, match="no group"):
        session.group("g9")


def test_unresolved_group_protects_its_members() -> None:
    """Deleting a member of an unresolved group needs force."""
    session = _session()
    gid, members = _density_group(session)

    with pytest.raises(SessionError, match="unresolved groups g1"):
        session.delete(members[0])
    session.delete(members[0], force=True)
    assert [n.id for n in session.members(gid)] == members[1:]


def test_resolve_keeps_pinned_members() -> None:
    """Resolve deletes the unpinned members and marks the group resolved."""
    session = _session()
    gid, members = _density_group(session)
    session.pin(members[1])

    assert session.resolve_group(gid) == [members[0], members[2]]
    assert session.group(gid).resolved
    assert [n.id for n in session.members(gid)] == [members[1]]
    session.delete(members[1], force=True)  # pinned still needs force
    assert session.group(gid).resolved  # resolved groups stay as history


def test_resolve_keeps_a_member_with_a_pinned_descendant() -> None:
    """Work continued from a variant and pinned is never lost."""
    session = _session()
    gid, members = _density_group(session)
    session.checkout(members[2])
    later = _step(session, 20)
    session.pin(later)

    assert session.resolve_group(gid) == members[:2]
    assert later in {n.id for n in session}


def test_resolve_refuses_and_changes_nothing_over_another_unresolved_group() -> None:
    """A member's branch holding another unresolved group stops the resolve."""
    session = _session()
    gid, members = _density_group(session)
    session.checkout(members[0])
    inner = session.new_group("inner")
    _step(session, 30, group=inner.id)

    with pytest.raises(SessionError, match="g2"):
        session.resolve_group(gid)
    assert not session.group(gid).resolved
    assert len(session) == 6


def test_resolved_group_takes_no_new_members() -> None:
    """After resolving, applying into the group is refused."""
    session = _session()
    gid, _members = _density_group(session)
    session.resolve_group(gid)

    with pytest.raises(SessionError, match="resolved"):
        _step(session, 40, group=gid)
    with pytest.raises(SessionError, match="resolved"):
        session.add_to_group("n1", gid)


def test_add_to_group_and_out_again() -> None:
    """A node can join a group later and leave it."""
    session = _session()
    a = _step(session, 2)
    group = session.new_group("picked")
    session.add_to_group(a, group.id)
    assert [n.id for n in session.members(group.id)] == [a]
    session.add_to_group(a, None)
    assert session.members(group.id) == []


def test_group_emptied_by_delete_is_dropped_but_new_empty_groups_stay() -> None:
    """Deleting the last members drops an unresolved group; others are untouched."""
    session = _session()
    gid, members = _density_group(session)
    fresh = session.new_group("not used yet")
    session.delete(session.node(members[0]).parent, force=True)  # type: ignore[arg-type]

    assert [g.id for g in session.groups] == [fresh.id]
    assert gid not in {g.id for g in session.groups}


# -- diff --------------------------------------------------------------------


def test_diff_shows_what_the_step_changed() -> None:
    """The diff against the parent lists dotted keys with both values."""
    session = _session()
    a = _step(session, 2)

    assert session.diff("n1") == []
    assert session.diff(a) == [Change("pfm.settings.seed", 1, 2)]


def test_diff_marks_keys_only_on_one_side() -> None:
    """Switching the PFM shows settings that appear and disappear."""
    before = _project()
    after = _project()
    after.pfm = make_pfm_settings("stipple", StippleSettings())
    changes = {c.key: c for c in diff_projects(before, after)}

    assert changes["pfm.pfm_type"] == Change("pfm.pfm_type", "sketch_lines", "stipple")
    assert changes["pfm.settings.line_density"].after is ABSENT
    assert any(c.before is ABSENT for c in changes.values())


def test_diff_compares_lists_whole() -> None:
    """A filter chain change is one entry with the whole list."""
    after = _project()
    after.image.filters.add_step("clahe")
    changes = diff_projects(_project(), after)

    assert [c.key for c in changes] == ["image.filters.steps"]
    assert len(changes[0].after) == 2  # type: ignore[arg-type]


def test_session_package_imports_no_qt() -> None:
    """The session core stays headless."""
    for source in SESSION_SRC.glob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else []
            )
            assert not any(name.split(".")[0] in {"PySide6", "PyQt6", "qtpy"} for name in names)


# -- state -------------------------------------------------------------------


def test_state_round_trip() -> None:
    """from_state(state()) rebuilds the same tree, active node and redo path."""
    session = _session()
    gid, members = _density_group(session)
    session.checkout(members[1])
    session.checkout("n1")

    copy = Session.from_state(session.state())

    assert [n.id for n in copy] == [n.id for n in session]
    assert copy.active_id == "n1"
    assert [n.id for n in copy.members(gid)] == members
    copy.redo()
    assert copy.redo().id == members[1]  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("change", "match"),
    [
        (lambda s: s.nodes.reverse(), "before its parent|root"),
        (lambda s: s.nodes.append(s.nodes[1]), "twice"),
        (lambda s: setattr(s, "active_id", "n99"), "active node"),
        (lambda s: setattr(s, "groups", []), "unknown group"),
        (lambda s: setattr(s, "nodes", []), "root node"),
    ],
)
def test_from_state_refuses_broken_trees(change: object, match: str) -> None:
    """A state that is not one tree in parent-first order is refused."""
    session = _session()
    _density_group(session)
    state = session.state()
    change(state)  # type: ignore[operator]

    with pytest.raises(SessionError, match=match):
        Session.from_state(state)


def test_from_state_drops_stale_redo_entries() -> None:
    """A last-child entry that is no longer a child is ignored."""
    session = _session()
    _step(session, 2)
    state = session.state()
    state.last_child = {"n1": "n42"}
    state.active_id = "n1"

    assert Session.from_state(state).redo().id == "n2"  # type: ignore[union-attr]
    assert isinstance(state, SessionState)
    assert all(isinstance(g, Group) for g in state.groups)


# -- fixed seeds (#408) -------------------------------------------------------


def _seedless(path: Path = CIRCLE) -> Project:
    project = _project()
    project.image.path = path
    project.pfm = make_pfm_settings("stipple", StippleSettings(seed=None))
    return project


def test_fix_seed_sets_a_seed_from_the_settings() -> None:
    project = _seedless()
    project.palette_name = "stabilo_88"
    fixed = fix_seed(project)
    seed = fixed.pfm.settings.seed  # type: ignore[union-attr]
    assert isinstance(seed, int) and 0 <= seed < SEED_RANGE
    assert project.pfm.settings.seed is None  # type: ignore[union-attr]  # not changed
    assert fixed.palette_name == "stabilo_88"
    # Same settings, same seed, whatever the photo's path (another session's copy).
    assert fix_seed(_seedless(Path("elsewhere") / "circle.png")).pfm.settings.seed == seed  # type: ignore[union-attr]
    other = _seedless()
    other.pfm.settings.dot_density = 2.0  # type: ignore[union-attr]
    assert fix_seed(other).pfm.settings.seed != seed  # type: ignore[union-attr]


def test_fix_seed_keeps_a_set_seed() -> None:
    project = _project(seed=7)
    assert fix_seed(project) is project


def test_session_steps_store_a_fixed_seed() -> None:
    session = Session(_seedless(), clock=lambda: NOW)
    assert session.root.project.pfm.settings.seed is not None  # type: ignore[union-attr]
    node = session.apply("draw", _seedless(), {"pfm": "stipple"})
    assert node.project.pfm.settings.seed == fix_seed(_seedless()).pfm.settings.seed  # type: ignore[union-attr]
    kept = session.apply("draw", _project(seed=3))
    assert kept.project.pfm.settings.seed == 3  # type: ignore[union-attr]
