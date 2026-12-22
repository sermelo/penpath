"""Variants: one step turned into several sibling branches, as a group (#339, for #237).

A variation is a list of :class:`Vary` axes, each a dotted project key and the
values to try (``pfm.settings.seed`` = 1, 2, 3; ``image.palette_split`` =
mix, nearest). Several axes give their cross product. The special key
``pfm`` takes PFM ids (``stipple``, ``flow_hatch:soft``) and swaps the whole
style, keeping the current seed. :func:`plan_variants` builds and checks the
projects without touching the session; :func:`apply_variants` adds them as
sibling nodes in a new group, refusing more than :data:`DEFAULT_CAP` unless
the caller confirms. :func:`apply_chains` does the same with a short chain of
steps per variant, and :func:`copy_steps` replays steps onto other branches.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from pydantic import ValidationError

from penpath.core.models import Frame, Project
from penpath.core.session.tree import ABSENT, Group, Node, Session, SessionError, StepKind

DEFAULT_CAP = 12
"""Most variants made without the caller confirming (decided on #237)."""

PFM_KEY = "pfm"
FRAME_KEY = "frame"
"""Takes a frame style's name, ``None`` for no frame, or a whole frame."""
"""Axis key whose values are PFM ids (``NAME`` or ``NAME:PRESET``)."""


class VariantError(SessionError):
    """A variation that cannot be made: an unknown key or a value the project refuses."""


class VariantCapError(VariantError):
    """More variants than the cap; ask the user, then pass ``confirm=True``."""

    def __init__(self, count: int, cap: int) -> None:
        super().__init__(f"{count} variants is more than {cap}: confirm to make them all")
        self.count = count
        self.cap = cap


@dataclass(frozen=True)
class Vary:
    """One axis: a dotted project key and the values to try, in order."""

    key: str
    values: tuple[object, ...]

    def __init__(self, key: str, values: Sequence[object]) -> None:
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "values", tuple(values))
        if not self.values:
            raise VariantError(f"{key}: give at least one value")


def vary_range(key: str, start: float, stop: float, count: int) -> Vary:
    """Return an axis of ``count`` evenly spaced values from ``start`` to ``stop`` (both included).

    Whole-number ends give whole numbers when the steps are whole; other
    values are rounded to 6 decimals so 0.1 steps don't print as 0.30000000004.

    Raises
    ------
    VariantError
        If ``count`` is less than 1.
    """
    if count < 1:
        raise VariantError(f"{key}: count must be at least 1")
    if count == 1:
        return Vary(key, [start])
    step = (stop - start) / (count - 1)
    values = [start + index * step for index in range(count)]
    whole = all(float(v).is_integer() for v in (start, stop, step))
    if whole and isinstance(start, int) and isinstance(stop, int):
        return Vary(key, [round(v) for v in values])
    return Vary(key, [round(v, 6) for v in values])


@dataclass(frozen=True)
class Variant:
    """One planned variant: the values chosen per axis and the resulting project."""

    values: dict[str, object]
    project: Project

    @property
    def label(self) -> str:
        """Short name, e.g. ``seed=2, palette_split=mix``."""
        return _values_label(self.values)


@dataclass(frozen=True)
class VariantPlan:
    """Variants to make, after removing duplicates."""

    variants: list[Variant]
    duplicates: int = 0
    """How many combinations gave the same project as an earlier one and were dropped."""

    @property
    def count(self) -> int:
        """Number of variants that would be made."""
        return len(self.variants)


# -- setting dotted keys -----------------------------------------------------------


def _set_key(data: dict[str, Any], key: str, value: object) -> None:
    """Set an existing dotted key in a dumped project.

    The key must already exist: the project models ignore unknown keys, so a
    misspelt setting would otherwise vary nothing without a word.
    """
    *parents, last = key.split(".")
    here: Any = data
    for part in parents:
        if not isinstance(here, dict) or part not in here or not isinstance(here[part], dict):
            raise VariantError(f"unknown key {key!r}")
        here = here[part]
    if last not in here:
        raise VariantError(f"unknown key {key!r}")
    if value is ABSENT:
        here.pop(last, None)
    else:
        here[last] = value


def _with_pfm(data: dict[str, Any], spec: object) -> None:
    """Swap the PFM for ``spec``, keeping the current seed when the new one has one."""
    from penpath.core.resolve import ResolutionError, resolve_pfm

    try:
        pfm = resolve_pfm(str(spec), {})
    except ResolutionError as e:
        raise VariantError(f"pfm={spec}: {e}") from e
    new = pfm.model_dump(mode="json")
    seed = data.get("pfm", {}).get("settings", {}).get("seed")
    if seed is not None and "seed" in new.get("settings", {}):
        new["settings"]["seed"] = seed
    data["pfm"] = new
    data["style"] = None


def _with_frame(data: dict[str, Any], value: object) -> None:
    """Set the frame: a style name keeps the current frame's other settings.

    ``size_mm`` goes back to the new style's default, because it means
    something else in each style (corner size, band width, overshoot).
    """
    if isinstance(value, str):
        kept = {k: v for k, v in (data.get(FRAME_KEY) or {}).items() if k != "size_mm"}
        value = {**Frame().model_dump(mode="json"), **kept, "style": value}
    _set_key(data, FRAME_KEY, value)


def with_values(project: Project, values: Mapping[str, object]) -> Project:
    """Return a copy of ``project`` with dotted keys set (``pfm`` and ``frame`` first).

    Parameters
    ----------
    project : Project
        The starting project; not changed.
    values : Mapping[str, object]
        Dotted keys from the project dump and their new values. ``pfm``
        takes a PFM id and ``frame`` a frame style (``None``: no frame, and
        the values of ``frame.*`` keys are ignored);
        :data:`~penpath.core.session.tree.ABSENT` removes a key.

    Returns
    -------
    Project
        The validated new project.

    Raises
    ------
    VariantError
        For an unknown key or a value that does not validate.
    """
    data = project.model_dump(mode="json")
    ordered = sorted(values.items(), key=lambda item: item[0] not in (PFM_KEY, FRAME_KEY))
    no_frame = FRAME_KEY in values and values[FRAME_KEY] is None
    for key, value in ordered:
        if key == PFM_KEY:
            _with_pfm(data, value)
        elif key == FRAME_KEY:
            _with_frame(data, value)
        elif no_frame and key.startswith(f"{FRAME_KEY}."):
            continue  # e.g. varying "no frame, oval" together with the line count
        else:
            _set_key(data, key, value)
    try:
        result = Project.model_validate(data)
    except ValidationError as e:
        shown = ", ".join(f"{k}={v}" for k, v in ordered)
        raise VariantError(f"{shown}: {e.errors()[0]['msg']}") from e
    result.palette_name = project.palette_name
    return result


def plan_variants(base: Project, axes: Sequence[Vary]) -> VariantPlan:
    """Build every combination of the axes on ``base`` and drop duplicates.

    Raises
    ------
    VariantError
        For no axes, the same key twice, or a combination that does not validate.
    """
    if not axes:
        raise VariantError("give at least one setting to vary")
    keys = [axis.key for axis in axes]
    if len(set(keys)) != len(keys):
        raise VariantError("each setting can be varied only once")
    seen: set[str] = set()
    variants: list[Variant] = []
    duplicates = 0
    for combo in itertools.product(*(axis.values for axis in axes)):
        values = dict(zip(keys, combo, strict=True))
        project = with_values(base, values)
        fingerprint = project.model_dump_json()
        if fingerprint in seen:
            duplicates += 1
            continue
        seen.add(fingerprint)
        variants.append(Variant(values, project))
    return VariantPlan(variants, duplicates)


def variant_count(axes: Sequence[Vary]) -> int:
    """Return the number of combinations before duplicates are removed (for a quick estimate)."""
    return math.prod(len(axis.values) for axis in axes)


def _check_cap(count: int, cap: int, confirm: bool) -> None:
    if count > cap and not confirm:
        raise VariantCapError(count, cap)


# -- making nodes ------------------------------------------------------------------


def apply_variants(
    session: Session,
    kind: StepKind,
    axes: Sequence[Vary],
    *,
    name: str = "",
    cap: int = DEFAULT_CAP,
    confirm: bool = False,
) -> tuple[Group, list[Node]]:
    """Add one sibling node per variant under the active node, as a new group.

    The active node stays where it was: the variants are options to look at,
    not a move.

    Parameters
    ----------
    session : Session
        The session; the active node is the base of every variant.
    kind : StepKind
        The step kind of the variants (``image``, ``draw`` or ``finish``).
    axes : Sequence[Vary]
        Settings to vary; several give their cross product.
    name : str, optional
        Group name; default lists the varied keys.
    cap : int, optional
        Most variants made without ``confirm``. Defaults to 12.
    confirm : bool, optional
        Make them even above the cap.

    Returns
    -------
    tuple[Group, list[Node]]
        The new group and its nodes, in combination order.

    Raises
    ------
    VariantCapError
        Above the cap without ``confirm`` (nothing is made).
    VariantError
        For a combination that does not validate (nothing is made).
    """
    base = session.active
    plan = plan_variants(base.draft(), axes)
    _check_cap(plan.count, cap, confirm)
    group = session.new_group(name or "vary " + ", ".join(a.key for a in axes))
    nodes = []
    for variant in plan.variants:
        session.checkout(base.id)
        nodes.append(
            session.apply(
                kind,
                variant.project,
                {"vary": dict(variant.values)},
                label=variant.label,
                group=group.id,
            )
        )
    session.checkout(base.id)
    return group, nodes


@dataclass(frozen=True)
class Step:
    """One step of a sub-chain: its kind, the dotted values it sets and a label."""

    kind: StepKind
    values: dict[str, object] = field(default_factory=dict)
    label: str = ""


def apply_chains(
    session: Session,
    chains: Sequence[Sequence[Step]],
    *,
    name: str = "",
    cap: int = DEFAULT_CAP,
    confirm: bool = False,
) -> tuple[Group, list[Node]]:
    """Add one branch of steps per variant under the active node.

    E.g. ``[[cutout off, sketch_lines], [cutout on, pen_and_ink]]``. The last
    node of each chain joins the new group (it is the result to compare);
    chains whose result equals an earlier chain's are dropped.

    Returns
    -------
    tuple[Group, list[Node]]
        The new group and the last node of each chain made.

    Raises
    ------
    VariantCapError
        Above the cap without ``confirm`` (nothing is made).
    VariantError
        For an empty chain or a step that does not validate (nothing is made).
    """
    base = session.active
    planned: list[tuple[Sequence[Step], list[Project]]] = []
    seen: set[str] = set()
    for chain in chains:
        if not chain:
            raise VariantError("a chain needs at least one step")
        projects = _chain_projects(base, chain)
        fingerprint = projects[-1].model_dump_json()
        if fingerprint not in seen:
            seen.add(fingerprint)
            planned.append((chain, projects))
    _check_cap(len(planned), cap, confirm)
    group = session.new_group(name or f"{len(planned)} chains")
    ends = []
    for chain, projects in planned:
        session.checkout(base.id)
        for index, (step, project) in enumerate(zip(chain, projects, strict=True)):
            session.apply(
                step.kind,
                project,
                {"set": dict(step.values)},
                label=step.label or _values_label(step.values),
                group=group.id if index == len(chain) - 1 else None,
            )
        ends.append(session.active)
    session.checkout(base.id)
    return group, ends


_KIND_ORDER: tuple[StepKind, ...] = ("image", "draw", "finish")


def make_variations(
    session: Session,
    axes: Sequence[Vary],
    *,
    base: str | None = None,
    name: str = "",
    cap: int = DEFAULT_CAP,
    confirm: bool = False,
) -> tuple[Group, list[Node]]:
    """Make a variant group from axes of any step kinds; the active node does not move.

    Axes of one kind give one sibling step per variant (:func:`apply_variants`).
    Axes of several kinds give a sub-chain per variant, one step per kind in
    the order image, draw, finish (:func:`apply_chains`): e.g. varying
    ``image.contrast`` and ``pfm.settings.spacing`` makes an image step then a
    drawing step for each combination, and the drawing steps form the group.

    Parameters
    ----------
    session : Session
        The session.
    axes : Sequence[Vary]
        Settings to vary (cross product).
    base : str | None, optional
        Node to vary; default the active node.
    name : str, optional
        Group name; default lists the varied keys.
    cap, confirm
        As :func:`apply_variants`.

    Raises
    ------
    VariantCapError
        Above the cap without ``confirm`` (nothing is made).
    VariantError
        For no axes, a key twice or a combination that does not validate.
    """
    active = session.active_id
    if base is not None:
        session.checkout(base)
    try:
        name = name or "vary " + ", ".join(axis.key for axis in axes)
        kinds = {axis.key: step_kind([axis.key]) for axis in axes}
        if len(set(kinds.values())) <= 1:
            kind: StepKind = next(iter(kinds.values()), "draw")
            return apply_variants(session, kind, axes, name=name, cap=cap, confirm=confirm)
        plan = plan_variants(session.active.draft(), axes)
        chains = [
            [
                Step(kind, values, _values_label(values))
                for kind in _KIND_ORDER
                if (values := {k: v for k, v in variant.values.items() if kinds[k] == kind})
            ]
            for variant in plan.variants
        ]
        return apply_chains(session, chains, name=name, cap=cap, confirm=confirm)
    finally:
        session.checkout(active)


def _chain_projects(base: Node, chain: Sequence[Step]) -> list[Project]:
    """Return the project after each step of a chain started on ``base``."""
    project = base.draft()
    projects = []
    for step in chain:
        project = with_values(project, step.values)
        projects.append(project)
    return projects


def _values_label(values: Mapping[str, object]) -> str:
    """Label for a step from its values."""
    return ", ".join(f"{key.rsplit('.', 1)[-1]}={value}" for key, value in values.items())


def copy_steps(session: Session, step_ids: Sequence[str], targets: Sequence[str]) -> list[Node]:
    """Replay steps onto other branch ends ("apply to other branches").

    Each step's change against its parent (:meth:`Session.diff`) is set on
    the target's project, in order, as new nodes under the target. The
    active node does not move.

    Parameters
    ----------
    session : Session
        The session.
    step_ids : Sequence[str]
        Nodes whose steps to copy, in the order to apply them.
    targets : Sequence[str]
        Nodes to add the steps under.

    Returns
    -------
    list[Node]
        The last new node under each target.

    Raises
    ------
    VariantError
        If a copied change does not validate on a target (nothing is made).
    """
    steps = [session.node(step_id) for step_id in step_ids]
    for step in steps:
        if step.parent is None:
            raise VariantError("the root is not a step that can be copied")
    changes = [{change.key: change.after for change in session.diff(step.id)} for step in steps]
    planned: list[tuple[str, list[Project]]] = []
    for target in targets:
        project = session.node(target).draft()
        projects = []
        for values in changes:
            project = _apply_changes(project, values)
            projects.append(project)
        planned.append((target, projects))
    active = session.active_id
    ends = []
    for target, projects in planned:
        session.checkout(target)
        for step, project in zip(steps, projects, strict=True):
            session.apply(
                step.kind,
                project,
                {**step.params, "copied_from": step.id},
                label=step.label,
            )
        ends.append(session.active)
    session.checkout(active)
    return ends


def _apply_changes(project: Project, values: Mapping[str, object]) -> Project:
    """Set a diff's after-values on a project; whole-PFM switches are copied whole."""
    data = project.model_dump(mode="json")
    for key, value in values.items():
        try:
            _set_key(data, key, value)
        except VariantError:
            # A key under a parent the target lacks: create the parents.
            *parents, last = key.split(".")
            here = data
            for part in parents:
                here = cast("dict[str, Any]", here.setdefault(part, {}))
            if value is not ABSENT:
                here[last] = value
    try:
        result = Project.model_validate(data)
    except ValidationError as e:
        raise VariantError(f"copied step does not fit: {e.errors()[0]['msg']}") from e
    result.palette_name = project.palette_name
    return result


# -- labels ------------------------------------------------------------------------


def step_kind(keys: Iterable[str]) -> StepKind:
    """Return the kind of step an edit makes: ``image``, ``finish`` (text, frame) or ``draw``."""
    keys = list(keys)
    if keys and all(k.split(".", 1)[0] == "image" for k in keys):
        return "image"
    if keys and all(k.split(".", 1)[0] in ("text", "frame") for k in keys):
        return "finish"
    return "draw"


def short_value(value: object) -> str:
    """Return a value as it reads in a step label (lists counted, floats trimmed)."""
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, Mapping) and "steps" in value:
        steps = value["steps"]
        names = [str(s.get("name")) for s in steps if s.get("enabled", True)]
        return "+".join(names) or "no filters"
    if isinstance(value, (list, tuple)):
        return f"{len(value)} item{'s' if len(value) != 1 else ''}"
    return str(value)


def step_label(values: Mapping[str, object], *, limit: int = 2) -> str:
    """Label a step by what it sets: ``spacing=0.8, angle=30 +2``."""
    parts = []
    for key, value in list(values.items())[:limit]:
        name = "filters" if key == "image.filters" else key.rsplit(".", 1)[-1]
        parts.append(f"{name}={short_value(value)}" if key != "pfm" else str(value))
    more = len(values) - limit
    return ", ".join(parts) + (f" +{more}" if more > 0 else "")


__all__ = [
    "DEFAULT_CAP",
    "FRAME_KEY",
    "PFM_KEY",
    "Step",
    "Variant",
    "VariantCapError",
    "VariantError",
    "VariantPlan",
    "Vary",
    "apply_chains",
    "apply_variants",
    "copy_steps",
    "make_variations",
    "plan_variants",
    "short_value",
    "step_kind",
    "step_label",
    "variant_count",
    "vary_range",
    "with_values",
]
