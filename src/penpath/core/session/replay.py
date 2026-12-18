"""Replay: edit a step in the middle, or turn one off, and rebuild what came after (#338, for #237).

:func:`edit_step` makes a sibling of a node with new values and replays the
node's later steps onto it; :func:`disable_step` replays them onto the node's
parent, so the step is left out; :func:`replay_onto` is the shared part, for a
sibling made some other way (a new cut-out from
:mod:`~penpath.core.session.image_steps`). The old chain is never touched, so
old and new can be compared step by step.

A replayed step sets the values its original changed against its parent
(:meth:`Session.diff`), so where it set a key the edit (or the left-out step)
also changed, **the later value wins**; the replayed node lists those keys
under ``replay.overridden`` in its parameters. Keys that no longer exist on
the new chain (a setting of a PFM the edit swapped out) are listed under
``replay.dropped``.

Nothing is computed: replayed nodes are created with status ``new`` and the
job queue computes the one being looked at first. An ``image`` step whose input
picture changed cannot be copied (its asset was made from the old picture): it
is marked ``stale`` with ``replay.rerun`` set, keeping the old asset as a
placeholder until the step is run again from its parameters.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from penpath.core.models import Project
from penpath.core.session.tree import ABSENT, Group, Node, Session, SessionError, _flatten
from penpath.core.session.variants import VariantError, _apply_changes, _values_label, with_values

REPLAY_KEY = "replay"
"""Parameter key under which a replayed node records where it came from."""


class ReplayError(SessionError):
    """A replay that cannot be made: the root, an unknown node, or a step that no longer fits."""


@dataclass(frozen=True)
class Replayed:
    """What a replay made.

    Attributes
    ----------
    base : Node
        The node the later steps were replayed onto: the edited sibling, or
        the disabled step's parent.
    nodes : dict[str, Node]
        Old node id -> its replayed copy, in tree order.
    groups : dict[str, Group]
        Old unresolved group id -> the new group of the replayed members.
    """

    base: Node
    nodes: dict[str, Node]
    groups: dict[str, Group]


@dataclass(frozen=True)
class _Planned:
    """One node to make: its original, new parent (old id or ``None`` = the base) and project."""

    old: Node
    parent: str | None
    project: Project
    overridden: list[str]
    dropped: list[str]
    rerun: bool


def _image_input(project: Project | None) -> tuple[str, bool] | None:
    """Return what an image step reads from its parent: the picture and its orientation."""
    if project is None:
        return None
    return str(project.image.path), project.image.auto_orient


def _chain(session: Session, top: str, through: str | None) -> list[str]:
    """Descendants of ``top`` to replay, parent first: all of them, or the path to ``through``."""
    if through is None:
        return session.delete_plan(top)[1:]
    path = [node.id for node in session.path(through)]
    if top not in path or through == top:
        raise ReplayError(f"{through!r} is not below {top!r}")
    return path[path.index(top) + 1 :]


def _plan(session: Session, top: str, base: Project, through: str | None) -> list[_Planned]:
    """Build every replayed project before any node is made."""
    projects: dict[str, Project] = {top: base}
    rerun: dict[str, bool] = {top: False}
    planned = []
    for node_id in _chain(session, top, through):
        old = session.node(node_id)
        old_parent = session.node(old.parent)  # type: ignore[arg-type]
        if old.project is None or old_parent.project is None:
            raise ReplayError(f"node {node_id} has no valid project to replay: {old.problem}")
        new_parent = projects[old_parent.id]
        changes = {change.key: change.after for change in session.diff(node_id)}
        try:
            project = _apply_changes(new_parent, changes)
        except VariantError as e:
            raise ReplayError(f"{old.label or old.id}: {e}") from e
        before = _flatten(old_parent.project.model_dump(mode="json"), "", {})
        now = _flatten(new_parent.model_dump(mode="json"), "", {})
        after = _flatten(project.model_dump(mode="json"), "", {})
        overridden = [
            key
            for key, value in changes.items()
            if now.get(key, ABSENT) != before.get(key, ABSENT) and now.get(key, ABSENT) != value
        ]
        dropped = [key for key, value in changes.items() if after.get(key, ABSENT) != value]
        upstream = rerun[old_parent.id]
        changed_input = _image_input(new_parent) != _image_input(old_parent.project)
        needs = old.kind == "image" and (upstream or changed_input)
        rerun[node_id] = upstream or needs
        projects[node_id] = project
        parent = None if old_parent.id == top else old_parent.id
        planned.append(_Planned(old, parent, project, overridden, dropped, needs))
    return planned


def _make(session: Session, base: Node, planned: list[_Planned], active_before: str) -> Replayed:
    """Create the planned nodes under ``base`` and move to the copy of the old active node."""
    made: dict[str, Node] = {}
    groups: dict[str, Group] = {}
    for item in planned:
        old = item.old
        group = None
        if old.group is not None and not session.group(old.group).resolved:
            if old.group not in groups:
                name = session.group(old.group).name
                groups[old.group] = session.new_group(f"{name} (replay)")
            group = groups[old.group].id
        info: dict[str, object] = {"of": old.id}
        if item.overridden:
            info["overridden"] = item.overridden
        if item.dropped:
            info["dropped"] = item.dropped
        if item.rerun:
            info["rerun"] = True
        params = {**old.params, REPLAY_KEY: info}
        session.checkout(base.id if item.parent is None else made[item.parent].id)
        node = session.apply(old.kind, item.project, params, label=old.label, group=group)
        if item.rerun:
            session.set_status(node.id, "stale")
        made[old.id] = node
    session.checkout(made[active_before].id if active_before in made else base.id)
    return Replayed(base, made, groups)


def replay_onto(
    session: Session, source_id: str, base_id: str, *, through: str | None = None
) -> Replayed:
    """Replay the steps below ``source_id`` onto ``base_id``, with the same parameters.

    Parameters
    ----------
    session : Session
        The session.
    source_id : str
        The node whose later steps to replay (its own step is not replayed).
    base_id : str
        The node to rebuild them under, e.g. a sibling of ``source_id``.
    through : str | None, optional
        Replay only the path from ``source_id`` down to this node; default
        the whole branch, keeping its shape (and variant groups, as new groups).

    Returns
    -------
    Replayed
        The replayed nodes. The active node moves to the copy of the old
        active node if that was replayed, else to ``base_id``.

    Raises
    ------
    ReplayError
        For a ``through`` not below ``source_id``, a base inside the replayed
        branch, or a step that no longer validates (nothing is made then).
    """
    session.node(source_id)
    base = session.node(base_id)
    chain = _chain(session, source_id, through)
    if base_id == source_id or base_id in chain:
        raise ReplayError(f"cannot replay {source_id!r}'s steps onto itself or its own descendant")
    planned = _plan(session, source_id, base.draft(), through)
    return _make(session, base, planned, session.active_id)


def edit_step(
    session: Session,
    node_id: str,
    values: Mapping[str, object],
    *,
    label: str = "",
    through: str | None = None,
) -> Replayed:
    """Edit a step as a new branch: a sibling with ``values`` set, then the later steps replayed.

    Parameters
    ----------
    session : Session
        The session.
    node_id : str
        The step to edit; never the root.
    values : Mapping[str, object]
        Dotted project keys and their new values, set on the node's snapshot
        (as :func:`~penpath.core.session.variants.with_values`; ``pfm`` takes a
        PFM id).
    label : str, optional
        Name of the new sibling; default the node's label plus the values.
    through : str | None, optional
        Replay only the path down to this node; default the whole branch.

    Returns
    -------
    Replayed
        ``base`` is the new sibling.

    Raises
    ------
    ReplayError
        For the root, no values, or a value or later step that does not
        validate (nothing is made then).
    """
    node = session.node(node_id)
    if node.parent is None:
        raise ReplayError("the root cannot be edited: open the new photo in a new session")
    if not values:
        raise ReplayError("give at least one value to change")
    try:
        project = with_values(node.draft(), values)
    except VariantError as e:
        raise ReplayError(str(e)) from e
    planned = _plan(session, node_id, project, through)
    active = session.active_id
    session.checkout(node.parent)
    name = label or ", ".join(p for p in (node.label, _values_label(values)) if p)
    sibling = session.apply(
        node.kind, project, {**node.params, "set": dict(values), "edited_from": node.id}, label=name
    )
    return _make(session, sibling, planned, active)


def disable_step(session: Session, node_id: str, *, through: str | None = None) -> Replayed:
    """Leave a step out: replay its later steps onto its parent.

    A step with nothing below it has nothing to replay; the active node then
    moves to its parent.

    Parameters
    ----------
    session : Session
        The session.
    node_id : str
        The step to leave out; never the root.
    through : str | None, optional
        Replay only the path down to this node; default the whole branch.

    Returns
    -------
    Replayed
        ``base`` is the step's parent.

    Raises
    ------
    ReplayError
        For the root, or a later step that no longer fits (nothing is made then).
    """
    node = session.node(node_id)
    if node.parent is None:
        raise ReplayError("the root cannot be disabled")
    parent = session.node(node.parent)
    planned = _plan(session, node_id, parent.draft(), through)
    return _make(session, parent, planned, session.active_id)


def replay_info(node: Node) -> dict[str, object]:
    """Return a replayed node's record (``of``, ``overridden``, ``dropped``, ``rerun``).

    Empty for a node that was not made by a replay.
    """
    info = node.params.get(REPLAY_KEY)
    return dict(info) if isinstance(info, Mapping) else {}


__all__ = [
    "REPLAY_KEY",
    "ReplayError",
    "Replayed",
    "disable_step",
    "edit_step",
    "replay_info",
    "replay_onto",
]
