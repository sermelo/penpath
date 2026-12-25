"""The history tree of a GUI session: nodes, branches, groups (#335, for #237).

Every node holds the step that made it and the **full** :class:`Project` after
it, so checkout, undo and export only read a snapshot; the change against the
parent is computed for display (:meth:`Session.diff`). Nodes never change once
made, apart from their label, note, pin, group and status: undo, revert and
branching are all "select another node". Nothing here computes a drawing or
writes a file; that is the job queue and the session store (later tickets).
"""

from __future__ import annotations

import hashlib
import itertools
import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal, get_args

from penpath.core.models import PFMSettingsUnion, Project

StepKind = Literal["open", "image", "draw", "finish"]
"""What a step changes: the root photo, the working image, the drawing, or additions to it."""

NodeStatus = Literal["new", "queued", "running", "ready", "failed", "cancelled", "stale", "invalid"]
"""Where a node's result stands; the job queue moves it, the tree only stores it.

``invalid`` marks a node whose saved snapshot no longer validates (see
:attr:`Node.problem`).
"""

STEP_KINDS: tuple[StepKind, ...] = get_args(StepKind)
NODE_STATUSES: tuple[NodeStatus, ...] = get_args(NodeStatus)

SEED_RANGE = 100_000
"""Seeds fixed by :func:`fix_seed` are in ``0 .. SEED_RANGE - 1`` (as the Inspector's dice)."""


def fix_seed(project: Project) -> Project:
    """Return ``project`` with a fixed seed when its style has a ``seed`` left at ``None`` (#408).

    ``seed=None`` draws differently on every run, so a session step would change
    once its cached drawing is gone (cache cleared, new penpath version, the
    session opened on another computer). The seed is taken from a hash of the
    project's settings (not the photo's path), so the Inspector's draft preview
    and the step applied from it get the same one, and so do the same photo and
    settings in another session. Projects whose style has no ``seed``, or a seed already set,
    come back unchanged (the same object).

    Parameters
    ----------
    project : Project
        The project to check; not changed.

    Returns
    -------
    Project
        ``project`` itself, or a copy with ``pfm.settings.seed`` set (and the layers' own).
    """
    styles = [project.pfm, *(layer.pfm for layer in project.layers if layer.pfm is not None)]
    if not any(_seed_missing(style) for style in styles):
        return project
    keyed = json.loads(json.dumps(project.model_dump(mode="json")))
    keyed.get("image", {}).pop("path", None)  # same photo and settings, same seed in any session
    for layer in keyed.get("layers", ()):
        layer.pop("masks")  # files of this session, too
        layer.pop("pen")  # another pen keeps the drawing alike
    digest = hashlib.sha256(json.dumps(keyed, sort_keys=True).encode()).digest()
    seed = int.from_bytes(digest[:8], "big") % SEED_RANGE
    # A copy, not a re-validation: a snapshot whose photo has moved must still work.
    fixed = project.model_copy(deep=True)
    fixed.pfm = _with_seed(fixed.pfm, seed)
    for layer in fixed.layers:
        if layer.pfm is not None:
            layer.pfm = _with_seed(layer.pfm, seed)
    return fixed


def _seed_missing(style: PFMSettingsUnion) -> bool:
    """Whether a style has a ``seed`` setting that is left at ``None``."""
    settings = style.settings
    return "seed" in type(settings).model_fields and getattr(settings, "seed", None) is None


def _with_seed(style: PFMSettingsUnion, seed: int) -> PFMSettingsUnion:
    """Return a style with ``seed`` set, if it was left at ``None``."""
    if not _seed_missing(style):
        return style
    settings = style.settings.model_copy(update={"seed": seed})
    return style.model_copy(update={"settings": settings})


class SessionError(ValueError):
    """An operation the tree refuses: unknown node, deleting the root, a protected branch."""


@dataclass
class Node:
    """One step in the history and the project after it.

    Attributes
    ----------
    id : str
        Unique in its session (``n1``, ``n2``, ...); never reused.
    parent : str | None
        The node this step was applied to; ``None`` for the root.
    kind : StepKind
        ``open`` for the root, else ``image``, ``draw`` or ``finish``.
    params : dict[str, object]
        The step's own parameters (what the user chose), for display and replay.
    project : Project | None
        Full snapshot after the step. Treat it as read-only; edit a
        :meth:`draft` instead. ``None`` only for a loaded node whose snapshot
        no longer validates; :attr:`problem` then says why.
    label : str
        Short name shown in the tree.
    note : str
        Free text the user attached.
    pinned : bool
        Kept as an option; protected from deletes.
    group : str | None
        Id of the variant group the node belongs to, if any.
    status : NodeStatus
        Result state, set by the job queue.
    created : datetime
        When the node was made (UTC).
    problem : str | None
        Why a loaded snapshot did not validate (the keys and messages).
    raw : dict[str, object] | None
        The snapshot as saved, kept when it did not validate so nothing is lost.
    reason : str | None
        Why the node's last job failed or was cancelled (set by the job queue).
    """

    id: str
    parent: str | None
    kind: StepKind
    params: dict[str, object]
    project: Project | None
    label: str = ""
    note: str = ""
    pinned: bool = False
    group: str | None = None
    status: NodeStatus = "new"
    created: datetime = field(default_factory=lambda: datetime.now(UTC))
    problem: str | None = None
    raw: dict[str, object] | None = None
    reason: str | None = None

    def draft(self) -> Project:
        """Return an editable deep copy of the snapshot, for the next step.

        Raises
        ------
        SessionError
            If the node's snapshot did not validate when loaded.
        """
        if self.project is None:
            raise SessionError(f"node {self.id} has no valid project: {self.problem}")
        return self.project.model_copy(deep=True)


@dataclass
class Group:
    """A named set of sibling variants (``density sweep``).

    Until it is resolved, deleting any of its members needs ``force``.
    """

    id: str
    name: str
    resolved: bool = False


class _Absent:
    """Marks a key that one side of a diff does not have."""

    def __repr__(self) -> str:
        return "ABSENT"


ABSENT = _Absent()
"""Stands for a missing key in :class:`Change` (e.g. a setting of another PFM)."""


@dataclass(frozen=True)
class Change:
    """One project value that differs between a node and its parent."""

    key: str
    """Dotted path in the project dump, e.g. ``pfm.settings.seed``."""
    before: object
    """Parent's value, or :data:`ABSENT`."""
    after: object
    """Node's value, or :data:`ABSENT`."""


def _flatten(value: object, prefix: str, out: dict[str, object]) -> dict[str, object]:
    """Flatten nested dicts to dotted keys; lists stay whole values."""
    if isinstance(value, Mapping) and value:
        for key, item in value.items():
            _flatten(item, f"{prefix}.{key}" if prefix else str(key), out)
    else:
        out[prefix] = value
    return out


def diff_projects(before: Project | None, after: Project | None) -> list[Change]:
    """List the values that differ between two projects, in key order.

    Parameters
    ----------
    before : Project | None
        The earlier project; ``None`` gives no changes (a root has nothing to
        differ from, an invalid snapshot cannot be compared).
    after : Project | None
        The later project; ``None`` gives no changes.

    Returns
    -------
    list[Change]
        One entry per differing dotted key. Lists (filter steps, pens) are
        compared as whole values.
    """
    if before is None or after is None:
        return []
    old = _flatten(before.model_dump(mode="json"), "", {})
    new = _flatten(after.model_dump(mode="json"), "", {})
    return [
        Change(key, old.get(key, ABSENT), new.get(key, ABSENT))
        for key in sorted(old.keys() | new.keys())
        if old.get(key, ABSENT) != new.get(key, ABSENT)
    ]


@dataclass
class SessionState:
    """Everything a :class:`Session` holds, for saving and loading.

    ``nodes`` are in tree order (a parent before its children, siblings in
    creation order), which is how the children's order is kept.
    """

    nodes: list[Node]
    groups: list[Group]
    active_id: str
    last_child: dict[str, str]
    next_node: int
    next_group: int


class Session:
    """A tree of steps over one photo, with an active node.

    The root is the opened photo. :meth:`apply` always makes a new child of
    the active node (a second child is a new branch), :meth:`undo` and
    :meth:`redo` move to the parent and back down the last-used child, and
    :meth:`delete` removes a branch unless it holds pinned nodes or members of
    an unresolved group.

    Parameters
    ----------
    project : Project
        The project of the opened photo (the root's snapshot; a seedless
        style gets a fixed seed, see :func:`fix_seed`).
    params : Mapping[str, object] | None, optional
        The open step's parameters (e.g. the photo path chosen).
    label : str, optional
        The root's label; defaults to the photo's file name.
    clock : Callable[[], datetime] | None, optional
        Source of creation times (tests pass a fixed one).
    """

    def __init__(
        self,
        project: Project,
        *,
        params: Mapping[str, object] | None = None,
        label: str | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._nodes: dict[str, Node] = {}
        self._children: dict[str, list[str]] = {}
        self._last_child: dict[str, str] = {}
        self._groups: dict[str, Group] = {}
        self._next_node = 1
        self._next_group = 1
        root = self._add(None, "open", fix_seed(project), params, label or project.image.path.name)
        self.root_id = root.id
        self.active_id = root.id

    def state(self) -> SessionState:
        """Return the session's contents (the same node objects) for saving."""
        return SessionState(
            nodes=list(self),
            groups=self.groups,
            active_id=self.active_id,
            last_child=dict(self._last_child),
            next_node=self._next_node,
            next_group=self._next_group,
        )

    @classmethod
    def from_state(
        cls, state: SessionState, *, clock: Callable[[], datetime] | None = None
    ) -> Session:
        """Rebuild a session from :meth:`state` output.

        Raises
        ------
        SessionError
            If the nodes are not one tree in parent-first order, a node names
            an unknown group, or the active node is missing.
        """
        session = cls.__new__(cls)
        session._clock = clock or (lambda: datetime.now(UTC))
        session._nodes = {}
        session._children = {}
        session._groups = {group.id: group for group in state.groups}
        for node in state.nodes:
            if node.id in session._nodes:
                raise SessionError(f"node {node.id!r} appears twice")
            if (node.parent is None) != (not session._nodes):
                raise SessionError(f"node {node.id!r}: only the first node is the root")
            if node.parent is not None and node.parent not in session._nodes:
                raise SessionError(f"node {node.id!r} comes before its parent {node.parent!r}")
            if node.group is not None and node.group not in session._groups:
                raise SessionError(f"node {node.id!r} names unknown group {node.group!r}")
            session._nodes[node.id] = node
            session._children[node.id] = []
            if node.parent is not None:
                session._children[node.parent].append(node.id)
        if not state.nodes:
            raise SessionError("a session needs at least its root node")
        if state.active_id not in session._nodes:
            raise SessionError(f"active node {state.active_id!r} is missing")
        session.root_id = state.nodes[0].id
        session.active_id = state.active_id
        session._last_child = {
            parent: child
            for parent, child in state.last_child.items()
            if child in session._children.get(parent, [])
        }
        session._next_node = state.next_node
        session._next_group = state.next_group
        return session

    # -- reading ---------------------------------------------------------

    @property
    def root(self) -> Node:
        """The opened photo."""
        return self._nodes[self.root_id]

    @property
    def active(self) -> Node:
        """The node being looked at; the next :meth:`apply` goes under it."""
        return self._nodes[self.active_id]

    def node(self, node_id: str) -> Node:
        """Return a node by id.

        Raises
        ------
        SessionError
            If there is no such node.
        """
        try:
            return self._nodes[node_id]
        except KeyError:
            raise SessionError(f"no node {node_id!r}") from None

    def __len__(self) -> int:
        """Return the number of nodes."""
        return len(self._nodes)

    def __iter__(self) -> Iterator[Node]:
        """Nodes depth-first from the root, children in creation order."""
        return (self._nodes[node_id] for node_id in self._subtree(self.root_id))

    def children(self, node_id: str) -> list[Node]:
        """Children of a node in creation order."""
        return [self._nodes[child] for child in self._children[self.node(node_id).id]]

    def path(self, node_id: str) -> list[Node]:
        """Nodes from the root down to ``node_id`` (both included), for a breadcrumb."""
        chain = [self.node(node_id)]
        while chain[-1].parent is not None:
            chain.append(self._nodes[chain[-1].parent])
        return chain[::-1]

    def diff(self, node_id: str) -> list[Change]:
        """Return what the node's step changed in the project, against its parent."""
        node = self.node(node_id)
        parent = self._nodes[node.parent].project if node.parent is not None else None
        return diff_projects(parent, node.project)

    # -- moving ----------------------------------------------------------

    def apply(
        self,
        kind: StepKind,
        project: Project,
        params: Mapping[str, object] | None = None,
        *,
        label: str = "",
        group: str | None = None,
    ) -> Node:
        """Record a step on the active node as a new child and make it active.

        The active node is never changed: on a node that already has children
        the new node starts a sibling branch.

        Parameters
        ----------
        kind : StepKind
            ``image``, ``draw`` or ``finish`` (``open`` is only the root).
        project : Project
            The project after the step; a deep copy is stored, with a fixed
            seed when its style's ``seed`` is ``None`` (:func:`fix_seed`).
        params : Mapping[str, object] | None, optional
            The step's parameters.
        label : str, optional
            Name in the tree.
        group : str | None, optional
            Variant group to put the node in.

        Returns
        -------
        Node
            The new, active node.

        Raises
        ------
        SessionError
            For ``open`` or an unknown kind, or an unknown or resolved group.
        """
        if kind not in STEP_KINDS or kind == "open":
            raise SessionError(f"cannot apply a {kind!r} step: use image, draw or finish")
        if group is not None:
            self._open_group(group)
        node = self._add(self.active_id, kind, fix_seed(project), params, label)
        node.group = group
        self.checkout(node.id)
        return node

    def checkout(self, node_id: str) -> Node:
        """Make a node active; its ancestors remember the way down for :meth:`redo`."""
        chain = self.path(node_id)
        for parent, child in itertools.pairwise(chain):
            self._last_child[parent.id] = child.id
        self.active_id = node_id
        return self._nodes[node_id]

    def undo(self) -> Node | None:
        """Go to the parent; ``None`` (and no move) at the root."""
        parent = self.active.parent
        if parent is None:
            return None
        self.active_id = parent
        return self.active

    def redo(self) -> Node | None:
        """Go down the last-used child (else the newest); ``None`` at a leaf."""
        children = self._children[self.active_id]
        if not children:
            return None
        self.active_id = self._last_child.get(self.active_id, children[-1])
        return self.active

    # -- node details ----------------------------------------------------

    def set_label(self, node_id: str, label: str) -> None:
        """Rename a node."""
        self.node(node_id).label = label

    def set_note(self, node_id: str, note: str) -> None:
        """Attach a note to a node."""
        self.node(node_id).note = note

    def pin(self, node_id: str, pinned: bool = True) -> None:
        """Pin (or unpin) a node as a kept option."""
        self.node(node_id).pinned = pinned

    def set_status(self, node_id: str, status: NodeStatus) -> None:
        """Record a node's result state (used by the job queue).

        Raises
        ------
        SessionError
            For an unknown status.
        """
        if status not in NODE_STATUSES:
            raise SessionError(f"unknown status {status!r}")
        self.node(node_id).status = status

    # -- groups ----------------------------------------------------------

    def new_group(self, name: str) -> Group:
        """Create an empty, unresolved variant group."""
        group = Group(f"g{self._next_group}", name)
        self._next_group += 1
        self._groups[group.id] = group
        return group

    def group(self, group_id: str) -> Group:
        """Return a group by id.

        Raises
        ------
        SessionError
            If there is no such group.
        """
        try:
            return self._groups[group_id]
        except KeyError:
            raise SessionError(f"no group {group_id!r}") from None

    @property
    def groups(self) -> list[Group]:
        """All groups in creation order."""
        return list(self._groups.values())

    def members(self, group_id: str) -> list[Node]:
        """Nodes in a group, in tree order."""
        self.group(group_id)
        return [node for node in self if node.group == group_id]

    def add_to_group(self, node_id: str, group_id: str | None) -> None:
        """Put a node in a group, or take it out with ``None``."""
        if group_id is not None:
            self._open_group(group_id)
        self.node(node_id).group = group_id

    def resolve_group(self, group_id: str) -> list[str]:
        """Keep the pinned members, delete the others, mark the group resolved.

        A member whose branch holds a pinned node is kept too, so nothing
        pinned is lost. Nothing changes if a branch to delete holds members of
        another unresolved group.

        Returns
        -------
        list[str]
            Ids of the deleted nodes.

        Raises
        ------
        SessionError
            If a branch to delete holds members of another unresolved group.
        """
        group = self.group(group_id)
        tops = [m.id for m in self.members(group_id) if not self._has_pinned(m.id)]
        # A member inside another member's branch goes with it.
        tops = [t for t in tops if not any(a.id in tops for a in self.path(t)[:-1])]
        group.resolved = True
        try:
            self._check_unprotected([n for top in tops for n in self._subtree(top)])
        except SessionError:
            group.resolved = False
            raise
        deleted: list[str] = []
        for top in tops:
            deleted += self.delete(top, force=True)
        return deleted

    # -- deleting --------------------------------------------------------

    def delete_plan(self, node_id: str) -> list[str]:
        """Ids :meth:`delete` would remove (the node and its branch), for a confirm prompt."""
        return self._subtree(self.node(node_id).id)

    def delete(self, node_id: str, *, force: bool = False) -> list[str]:
        """Delete a node and everything under it.

        The active node moves to the deleted node's parent if it was inside
        the branch. Unresolved groups whose last members go are dropped.

        Parameters
        ----------
        node_id : str
            Top of the branch to delete; never the root.
        force : bool, optional
            Also delete pinned nodes and members of unresolved groups.

        Returns
        -------
        list[str]
            Ids of the deleted nodes.

        Raises
        ------
        SessionError
            For the root, or a protected branch without ``force``.
        """
        node = self.node(node_id)
        if node.parent is None:
            raise SessionError("cannot delete the root: start a new session instead")
        doomed = self._subtree(node_id)
        if not force:
            self._check_unprotected(doomed)
        emptied = {g for n in doomed if (g := self._nodes[n].group) is not None}
        if self.active_id in doomed:
            self.active_id = node.parent
        self._children[node.parent].remove(node_id)
        if self._last_child.get(node.parent) == node_id:
            del self._last_child[node.parent]
        for gone in doomed:
            del self._nodes[gone]
            del self._children[gone]
            self._last_child.pop(gone, None)
        emptied -= {n.group for n in self._nodes.values()}
        for gid in emptied:
            if not self._groups[gid].resolved:
                del self._groups[gid]
        return doomed

    # -- internals -------------------------------------------------------

    def _add(
        self,
        parent: str | None,
        kind: StepKind,
        project: Project,
        params: Mapping[str, object] | None,
        label: str,
    ) -> Node:
        """Create and register a node with a fresh id."""
        node = Node(
            id=f"n{self._next_node}",
            parent=parent,
            kind=kind,
            params=dict(params or {}),
            project=project.model_copy(deep=True),
            label=label,
            created=self._clock(),
        )
        self._next_node += 1
        self._nodes[node.id] = node
        self._children[node.id] = []
        if parent is not None:
            self._children[parent].append(node.id)
        return node

    def _subtree(self, node_id: str) -> list[str]:
        """Return the node and its descendants, depth-first."""
        out = [node_id]
        for child in self._children[node_id]:
            out += self._subtree(child)
        return out

    def _has_pinned(self, node_id: str) -> bool:
        """Whether the branch from ``node_id`` holds a pinned node."""
        return any(self._nodes[n].pinned for n in self._subtree(node_id))

    def _check_unprotected(self, doomed: list[str]) -> None:
        """Refuse deleting pinned nodes or members of an unresolved group."""
        pinned = [n for n in doomed if self._nodes[n].pinned]
        if pinned:
            raise SessionError(f"branch holds pinned nodes {', '.join(pinned)}: unpin or force")
        grouped = sorted(
            {
                group
                for n in doomed
                if (group := self._nodes[n].group) is not None and not self._groups[group].resolved
            }
        )
        if grouped:
            raise SessionError(
                f"branch holds members of unresolved groups {', '.join(grouped)}: "
                "resolve them or force"
            )

    def _open_group(self, group_id: str) -> Group:
        """Return a group that still takes members."""
        group = self.group(group_id)
        if group.resolved:
            raise SessionError(f"group {group_id!r} is resolved and takes no new members")
        return group


__all__ = [
    "ABSENT",
    "NODE_STATUSES",
    "STEP_KINDS",
    "Change",
    "Group",
    "Node",
    "NodeStatus",
    "Session",
    "SessionError",
    "SessionState",
    "StepKind",
    "diff_projects",
]
