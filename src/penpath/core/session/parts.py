"""Group the parts of a photo and draw each group its own way, as a session step (#469).

:func:`~penpath.core.image.parts.suggest_parts` numbers the parts; a
:class:`PartGroup` holds some of those numbers and says how they are drawn.
:func:`store_groups` writes one mask per group to the session's ``assets/``
and adds a drawing step whose project has a layer for every group that does
not simply follow the main style. The other groups are kept in the step's
parameters (``parts``), so :func:`load_groups` shows them all again.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

import numpy as np
from numpy.typing import NDArray

from penpath.core.image.cutout import load_mask
from penpath.core.image.parts import part_mask
from penpath.core.layers import layer_areas
from penpath.core.models import Pen, PFMSettingsUnion, Project, StyleLayer
from penpath.core.resolve import resolve_pfm
from penpath.core.session.image_steps import add_asset
from penpath.core.session.tree import Node, Session, SessionError

PARTS_KEY = "parts"
"""Step parameter that keeps the groups drawn in the main style: their names and masks."""


@dataclass(frozen=True)
class PartGroup:
    """Parts of the photo that are drawn together.

    Attributes
    ----------
    name : str
        What it is, e.g. ``sky``.
    numbers : frozenset[int]
        The part numbers in it.
    blank : bool
        Leave it as paper.
    style : str | PFMSettingsUnion | None
        A style or preset name (``flow_hatch:single``), or a style with its
        settings; ``None`` is the project's main style.
    density : float
        Share of the usual lines, in ``[0.2, 1]``.
    pen : Pen | None
        Its own pen; ``None`` is the project's.
    own : bool
        Made or corrected by hand (:func:`add_region`, :func:`erase_region`),
        so a new suggestion keeps it (:func:`keep_own`).
    """

    name: str
    numbers: frozenset[int]
    blank: bool = False
    style: str | PFMSettingsUnion | None = None
    density: float = 1.0
    pen: Pen | None = None
    own: bool = False

    @property
    def plain(self) -> bool:
        """Whether it is drawn like the rest of the photo, so it needs no layer."""
        return self == PartGroup(self.name, self.numbers, own=self.own)


def groups_of_parts(parts: NDArray[np.int32], name: str = "part {number}") -> list[PartGroup]:
    """One group per part, in number order."""
    return [
        PartGroup(name.format(number=number), frozenset({int(number)}))
        for number in np.unique(parts)
    ]


def merge_groups(groups: Sequence[PartGroup], chosen: Sequence[int]) -> list[PartGroup]:
    """Join the groups at ``chosen`` positions into the first of them, which keeps its style."""
    first, *others = sorted(set(chosen))
    numbers = frozenset().union(*(groups[index].numbers for index in (first, *others)))
    joined = replace(groups[first], numbers=numbers)
    return [
        joined if index == first else group
        for index, group in enumerate(groups)
        if index not in others
    ]


def split_groups(
    groups: Sequence[PartGroup], chosen: Sequence[int], name: str = "part {number}"
) -> list[PartGroup]:
    """Take the groups at ``chosen`` positions apart again; the parts keep their style."""
    result: list[PartGroup] = []
    for index, group in enumerate(groups):
        if index in chosen and len(group.numbers) > 1:
            result += [
                replace(group, name=name.format(number=number), numbers=frozenset({number}))
                for number in sorted(group.numbers)
            ]
        else:
            result.append(group)
    return result


def _tidy(parts: NDArray[np.int32], groups: Sequence[PartGroup]) -> list[PartGroup]:
    """Drop the numbers no pixel has any more, and groups left with none."""
    there = frozenset(np.flatnonzero(np.bincount(parts.ravel())).tolist())
    left = [replace(group, numbers=group.numbers & there) for group in groups]
    return [group for group in left if group.numbers]


def add_region(
    parts: NDArray[np.int32],
    groups: Sequence[PartGroup],
    region: NDArray[np.bool_],
    into: int | None = None,
    name: str = "region {number}",
) -> tuple[NDArray[np.int32], list[PartGroup], int]:
    """Make ``region`` a part of its own, or add it to a group; others give up those pixels.

    Parameters
    ----------
    parts : numpy.ndarray
        Part numbers; not changed.
    groups : Sequence[PartGroup]
        The groups.
    region : numpy.ndarray
        Boolean, the shape of ``parts``.
    into : int | None, optional
        Position of the group that gets the region; ``None`` makes a new one, on top.
    name : str, optional
        Name of a new group; ``{number}`` is its part number.

    Returns
    -------
    tuple
        The new part numbers, the groups (those left empty are gone), and the
        position of the group that has the region.

    Raises
    ------
    ValueError
        If the region is empty.
    """
    if not region.any():
        raise ValueError("the region is empty")
    result = parts.copy()
    if into is None:
        number = int(parts.max()) + 1
        made = PartGroup(name.format(number=number), frozenset({number}), own=True)
        groups, into = [made, *groups], 0
    else:
        number = min(groups[into].numbers)
        groups = [replace(g, own=True) if i == into else g for i, g in enumerate(groups)]
    result[region & ~np.isin(parts, list(groups[into].numbers))] = number
    left = _tidy(result, groups)
    return result, left, next(i for i, group in enumerate(left) if number in group.numbers)


def erase_region(
    parts: NDArray[np.int32],
    groups: Sequence[PartGroup],
    region: NDArray[np.bool_],
    position: int,
    rest: str = "the rest",
) -> tuple[NDArray[np.int32], list[PartGroup]]:
    """Take ``region`` away from the group at ``position``; the nearest other part gets it.

    When there is no other part, it becomes a new one called ``rest``.
    """
    from scipy import ndimage  # type: ignore[import-untyped]

    mine = np.isin(parts, list(groups[position].numbers))
    lost = mine & region
    result = parts.copy()
    changed = [replace(g, own=True) if i == position else g for i, g in enumerate(groups)]
    if mine.all():
        number = int(parts.max()) + 1
        result[lost] = number
        changed.append(PartGroup(rest, frozenset({number})))
    elif lost.any():
        # Every few pixels is enough to tell which part is nearest on a large photo.
        step = max(1, max(parts.shape) // 1000)
        if mine[::step, ::step].all():
            step = 1
        coarse = mine[::step, ::step]
        nearest = ndimage.distance_transform_edt(
            coarse, return_distances=False, return_indices=True
        )
        neighbours = parts[::step, ::step][tuple(nearest)]
        rows, columns = np.nonzero(lost)
        result[rows, columns] = neighbours[rows // step, columns // step]
    return result, _tidy(result, changed)


def keep_own(
    groups: Sequence[PartGroup], suggested: NDArray[np.int32], name: str
) -> list[PartGroup]:
    """Return the groups of a suggestion that was given the masks of the ``own`` ones.

    :func:`~penpath.core.image.parts.suggest_parts` numbers those first, in order.
    """
    own = [
        replace(group, numbers=frozenset({number}))
        for number, group in enumerate((g for g in groups if g.own), 1)
    ]
    return [*own, *groups_of_parts(suggested, name)[len(own) :]]


def check_can_layer(project: Project) -> None:
    """Raise :class:`SessionError` if the project has a setting that layers do not work with."""
    trial = project.model_copy(update={"layers": [StyleLayer(name="part", masks=["any"])]})
    try:
        trial.check_layers()
    except ValueError as error:
        raise SessionError(str(error)) from error


def _layer(group: PartGroup, mask: Path) -> StyleLayer:
    style = resolve_pfm(group.style, {}) if isinstance(group.style, str) else group.style
    return StyleLayer(
        name=group.name,
        masks=[str(mask)],
        blank=group.blank,
        pfm=style,
        density=group.density,
        pen=group.pen,
    )


def _label(groups: Sequence[PartGroup]) -> str:
    """Name the step after its layers: ``parts: sky blank, tree flow_hatch``."""
    words = []
    for group in groups:
        style = group.style if group.style is None or isinstance(group.style, str) else None
        how = style or (group.style.pfm_type if group.style is not None else "")  # type: ignore[union-attr]
        if not how and group.density < 1.0:
            how = f"{group.density:.0%}"
        if group.pen is not None:
            how = f"{how} {group.pen.name}".strip()
        words.append(f"{group.name} {'blank' if group.blank else how}")
    more = f" +{len(words) - 3}" if len(words) > 3 else ""
    return f"parts: {', '.join(words[:3]) or 'none'}{more}"


def store_groups(
    session: Session, folder: str | Path, parts: NDArray[np.int32], groups: Sequence[PartGroup]
) -> Node:
    """Draw the groups their own way: a new drawing step on the active node.

    Parameters
    ----------
    session : Session
        The session.
    folder : str | Path
        The session folder; the masks go to its ``assets/``.
    parts : numpy.ndarray
        Part numbers, at the active picture's size.
    groups : Sequence[PartGroup]
        The groups. Replaces every layer the project had.

    Raises
    ------
    SessionError
        If the project has a setting that layers do not work with.
    """
    project = session.active.draft()
    check_can_layer(project)
    masks = [add_asset(folder, part_mask(parts, *group.numbers)) for group in groups]
    project.layers = [
        _layer(group, mask) for group, mask in zip(groups, masks, strict=True) if not group.plain
    ]
    plain = [
        {"name": group.name, "mask": str(mask)}
        for group, mask in zip(groups, masks, strict=True)
        if group.plain
    ]
    label = _label([group for group in groups if not group.plain])
    return session.apply("draw", project, {PARTS_KEY: plain}, label=label)


def _saved_plain(session: Session, node: Node) -> list[Mapping[str, str]]:
    """Return the plain groups saved with the layers and picture the node has now."""
    now = node.draft()
    for step in reversed(session.path(node.id)):
        if step.project is None or step.project.layers != now.layers:
            break
        if step.project.image.path != now.image.path:
            break
        if PARTS_KEY in step.params:
            return cast("list[Mapping[str, str]]", step.params[PARTS_KEY])
    return []


def load_groups(
    session: Session, node: Node, size: tuple[int, int], *, rest: str = "the rest"
) -> tuple[NDArray[np.int32], list[PartGroup]] | None:
    """Return the part numbers and groups of a step, to edit them.

    Parameters
    ----------
    session : Session
        The session.
    node : Node
        The step.
    size : tuple[int, int]
        ``(width, height)`` of its picture.
    rest : str, optional
        Name for what no saved group covers.

    Returns
    -------
    tuple | None
        ``None`` when the step has no parts yet.

    Raises
    ------
    ValueError
        If a mask cannot be shown: a missing file, another crop, or
        ``people`` / ``any``, which only drawing finds.
    """
    layers = node.draft().layers
    plain = _saved_plain(session, node)
    if not layers and not plain:
        return None
    areas, left = layer_areas(layers, size)
    groups: list[PartGroup] = []
    parts = np.zeros((size[1], size[0]), dtype=np.int32)
    for layer, area in zip(layers, areas, strict=True):
        if area.any():
            groups.append(
                PartGroup(
                    layer.name,
                    frozenset({len(groups) + 1}),
                    layer.blank,
                    layer.pfm,
                    layer.density,
                    layer.pen,
                )
            )
            parts[area] = len(groups)
    for saved in plain:
        area = left & (load_mask(saved["mask"], size) >= 0.5)
        if area.any():
            groups.append(PartGroup(saved["name"], frozenset({len(groups) + 1})))
            parts[area] = len(groups)
            left &= ~area
    if left.any():
        groups.append(PartGroup(rest, frozenset({len(groups) + 1})))
        parts[left] = len(groups)
    return parts, groups


__all__ = [
    "PartGroup",
    "add_region",
    "check_can_layer",
    "erase_region",
    "groups_of_parts",
    "keep_own",
    "load_groups",
    "merge_groups",
    "split_groups",
    "store_groups",
]
