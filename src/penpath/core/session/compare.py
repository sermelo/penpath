"""Comparing results (#349): plot numbers and likeness cached with each drawing; batch export.

The compare view shows, under each finished drawing, what plotting it takes
(:class:`PlotNumbers`) and how much it looks like the photo (``evaluate``'s
likeness). Both are slow enough to run off the GUI thread and are kept in
the session's :class:`StageCache` next to the drawing (small JSON files keyed
by the drawing's SVG key), so each is worked out once per drawing.
"""

from __future__ import annotations

import contextlib
import json
import tempfile
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from penpath.core.session.cache import CacheError, StageCache
from penpath.core.session.export import (
    ExportError,
    ExportFormat,
    ExportResult,
    PlotNumbers,
    export_node,
    export_paths,
    file_stem,
    plot_numbers,
)
from penpath.core.session.tree import Node, Session

_SVG_ONLY: tuple[ExportFormat, ...] = ("svg",)
NAME_PATTERN = "{n:02d}_{label}"
"""Default file name pattern of "export selected"."""
PATTERN_FIELDS = ("n", "label", "id", "group", "pfm")
"""Fields of a name pattern: number in the selection (from 1), label, step id, group, style."""


def _key(svg_key: str, what: str) -> str:
    return f"{svg_key}-{what}"


def _numbers_key(svg_key: str, profile: str | None) -> str:
    return _key(svg_key, f"numbers-{profile or 'none'}")


def _read_json(cache: StageCache, key: str) -> object:
    path = cache.get(key)
    if path is None:
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_json(cache: StageCache, key: str, data: object, node: str | None) -> None:
    cache.folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", suffix=".json", delete=False, encoding="utf-8", dir=cache.folder
    ) as handle:
        json.dump(data, handle)
        temp = Path(handle.name)
    try:
        cache.put("svg", key, temp, suffix=".json", node=node)
    finally:
        temp.unlink(missing_ok=True)


def cached_numbers(cache: StageCache, svg_key: str, profile: str | None) -> PlotNumbers | None:
    """Return a drawing's plot numbers if they were worked out before (for ``profile``)."""
    data = _read_json(cache, _numbers_key(svg_key, profile))
    if not isinstance(data, dict):
        return None
    try:
        data["pens"] = tuple(data["pens"])
        data["warnings"] = tuple(data.get("warnings", ()))
        return PlotNumbers(**data)
    except (KeyError, TypeError):
        return None


def numbers_of(
    cache: StageCache,
    svg_key: str,
    svg: str | Path,
    *,
    profile: str | None = None,
    profiles_path: str | Path | None = None,
    node: str | None = None,
) -> PlotNumbers:
    """Return a drawing's plot numbers (with ``profile``: its time), worked out once and cached.

    Raises
    ------
    ExportError
        If the SVG cannot be read or the profile is unknown.
    """
    found = cached_numbers(cache, svg_key, profile)
    if found is not None:
        return found
    numbers = plot_numbers(svg, profile=profile, profiles_path=profiles_path)
    with contextlib.suppress(OSError, CacheError):  # not cached: worked out again next time
        _write_json(cache, _numbers_key(svg_key, profile), asdict(numbers), node)
    return numbers


def cached_likeness(cache: StageCache, svg_key: str) -> float | None:
    """Return a drawing's likeness to its photo if it was worked out before."""
    data = _read_json(cache, _key(svg_key, "likeness"))
    return float(data) if isinstance(data, int | float) else None


def likeness_of(
    cache: StageCache, svg_key: str, svg: str | Path, photo: str | Path, *, node: str | None = None
) -> float:
    """Return how much a drawing looks like its photo (``evaluate``'s likeness, 0-1), cached.

    Slow (it simulates the plot): call it off the GUI thread.

    Raises
    ------
    ExportError
        If the drawing or the photo cannot be read.
    """
    found = cached_likeness(cache, svg_key)
    if found is not None:
        return found
    from penpath.core.evaluate import evaluate

    try:
        score = float(evaluate(photo, svg).likeness)
    except (OSError, ValueError) as error:
        raise ExportError(f"cannot score {Path(svg).name}: {error}") from error
    with contextlib.suppress(OSError, CacheError):
        _write_json(cache, _key(svg_key, "likeness"), score, node)
    return score


def export_name(pattern: str, fields: Mapping[str, object]) -> str:
    """Return a file name (no suffix) from a pattern such as ``{n:02d}_{label}``.

    Fields: see :data:`PATTERN_FIELDS`. The result is made safe for every OS.

    Raises
    ------
    ExportError
        For a pattern that names another field or does not format.
    """
    try:
        name = pattern.format_map(dict(fields))
    except KeyError as error:
        known = ", ".join(PATTERN_FIELDS)
        raise ExportError(f"unknown name field {error} (use {known})") from error
    except (ValueError, IndexError) as error:
        raise ExportError(f"bad name pattern {pattern!r}: {error}") from error
    return file_stem(name)


@dataclass(frozen=True)
class Selected:
    """One drawing to export: its node and finished SVG."""

    node_id: str
    svg: Path


def _fields(session: Session, node: Node, index: int) -> dict[str, object]:
    group = ""
    if node.group is not None:
        group = next((g.name for g in session.groups if g.id == node.group), node.group)
    pfm = node.project.pfm.pfm_type if node.project is not None else ""
    return {
        "n": index,
        "label": node.label or node.id,
        "id": node.id,
        "group": group,
        "pfm": pfm,
    }


def export_names(
    session: Session, node_ids: Sequence[str], pattern: str = NAME_PATTERN
) -> list[str]:
    """Return the file name of each node's export; repeated names get ``-2``, ``-3``...

    Raises
    ------
    ExportError
        For a bad pattern.
    """
    names: list[str] = []
    for index, node_id in enumerate(node_ids, start=1):
        name = export_name(pattern, _fields(session, session.node(node_id), index))
        unique, count = name, 1
        while unique in names:
            count += 1
            unique = f"{name}-{count}"
        names.append(unique)
    return names


def export_selected(
    session: Session,
    selected: Sequence[Selected],
    folder: str | Path,
    *,
    pattern: str = NAME_PATTERN,
    formats: Collection[ExportFormat] = _SVG_ONLY,
    profile: str | None = None,
    profiles_path: str | Path | None = None,
    overwrite: bool = False,
) -> list[ExportResult]:
    """Export several drawings into one folder, named by a pattern.

    Every file name is checked before anything is written: without
    ``overwrite`` an existing file stops the whole export.

    Raises
    ------
    ExportError
        A bad pattern, a file in the way, or an export that fails (the ones
        before it stay written).
    """
    names = export_names(session, [item.node_id for item in selected], pattern)
    if not overwrite:
        for name in names:
            for path in export_paths(folder, name, formats):
                if path.exists():
                    raise ExportError(f"{path} exists (choose Overwrite or another name)")
    return [
        export_node(
            session,
            item.node_id,
            item.svg,
            folder,
            name=name,
            formats=formats,
            profile=profile,
            profiles_path=profiles_path,
            overwrite=overwrite,
        )
        for item, name in zip(selected, names, strict=True)
    ]


__all__ = [
    "NAME_PATTERN",
    "PATTERN_FIELDS",
    "Selected",
    "cached_likeness",
    "cached_numbers",
    "export_name",
    "export_names",
    "export_selected",
    "likeness_of",
    "numbers_of",
]
