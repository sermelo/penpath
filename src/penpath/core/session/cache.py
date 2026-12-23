"""Stage cache: work shared by branches is done once (#340, for #237).

A node's result is made in stages::

    image steps -> prepared image -> drawing (PFM) -> SVG/preview -> G-code

:func:`stage_keys` gives each stage a key: a hash of the previous stage's key,
the snapshot fields the stage reads, the run options and the penpath version.
So a style change keeps the prepared-image key, and with a single pen a new
pen colour keeps the drawing key (:func:`recolour` puts the new pen on the
cached drawing); pen **width**, paper and palette change the drawing, since the
PFMs read them. Files the project points at (the photo, depth maps, masks) are
keyed by their content, so a replaced file is never served from the cache.
Draft (low-resolution) results have their own keys and never replace full ones.

:class:`StageCache` keeps the results as files in the session's ``cache/``
folder with an index of size, last use and the nodes that use each entry.
:meth:`StageCache.clean` removes least-recently-used entries until the folder
fits its size limit, skipping entries used by protected nodes (the active
node, pinned nodes, members of unresolved groups; :func:`protected_nodes`).
What the files hold is up to the caller (the job queue, #341).

Measured before writing this (A4, 4 cores): the image stage that runs before
the PFM is 0-5 % of a ``convert`` for plain filters and palettes, and about
half of it with a slow filter (``kuwahara`` 10 s of 20 s), so it is keyed but
not split out of ``convert`` here.
"""

from __future__ import annotations

import functools
import hashlib
import json
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast, get_args

from penpath import __version__
from penpath.core.models import Project
from penpath.core.session.tree import Session, SessionError

if TYPE_CHECKING:
    from penpath.core.convert import Drawing

Stage = Literal["prepared", "drawing", "svg", "gcode"]
"""A cached stage, in pipeline order."""

STAGES: tuple[Stage, ...] = get_args(Stage)

INDEX_FILE = "index.json"
"""The cache index, inside the cache folder."""

DEFAULT_LIMIT_BYTES = 2 * 1024**3
"""Default size limit of a session's cache folder (2 GiB)."""

DRAWING_ONLY_IMAGE_FIELDS = frozenset(
    {
        "background_density",
        "background_gap",
        "background_pfm",
        "equalize_levels",
        "max_coverage",
        "skin_island",
        "skin_lines",
        "skin_ramp",
        "skin_share",
        "subject_outline",
        "tone_feedback",
    }
)
"""``image`` options only the drawing stage reads (they don't change the prepared image)."""

_PEN_LOOK = ("color", "name", "opacity")
"""Pen fields no PFM reads: the SVG shows them, the strokes don't depend on them."""


class CacheError(SessionError):
    """A cache operation that cannot be done: an unknown stage, a missing source file."""


# -- keys ------------------------------------------------------------------------------


@dataclass(frozen=True)
class StageKeys:
    """The key of each stage of one node's result; ``gcode`` only with a machine profile."""

    prepared: str
    drawing: str
    svg: str
    gcode: str | None = None

    def get(self, stage: Stage) -> str | None:
        """Return the key of a stage."""
        return {
            "prepared": self.prepared,
            "drawing": self.drawing,
            "svg": self.svg,
            "gcode": self.gcode,
        }[stage]


_file_hashes: dict[tuple[str, int, int], str] = {}


def _file_hash(path: Path) -> str:
    """SHA-256 of a file, remembered by path, size and modification time."""
    stat = path.stat()
    memo = (str(path.resolve()), stat.st_size, stat.st_mtime_ns)
    if memo not in _file_hashes:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        _file_hashes[memo] = digest.hexdigest()
    return _file_hashes[memo]


def _by_content(value: object) -> object:
    """Return ``value`` with every string naming an existing file replaced by its content hash.

    Keys then follow what a file holds, not where it is: a photo or mask copied
    into a session folder (Save as) keeps its cached results.
    """
    if isinstance(value, Mapping):
        return {key: _by_content(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_by_content(item) for item in value]
    if isinstance(value, str) and value and len(value) < 4096:
        path = Path(value)
        try:
            if path.is_file():
                return f"file:{_file_hash(path)}"
        except OSError:
            pass
    return value


def _hash(stage: str, fields: Mapping[str, Any]) -> str:
    """Key of a stage: SHA-256 of its canonical JSON fields (first 32 hex digits)."""
    text = json.dumps({"stage": stage, **fields}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def _pen_shape(pen: Mapping[str, Any]) -> dict[str, Any]:
    """Return a dumped pen without the fields no PFM reads."""
    return {key: value for key, value in pen.items() if key not in _PEN_LOOK}


def stage_keys(
    project: Project,
    *,
    max_resolution_px: int | None = None,
    no_downscale: bool = False,
    draft: bool = False,
    use_vpype: bool = True,
    profile: Mapping[str, object] | None = None,
    version: str = __version__,
) -> StageKeys:
    """Return the cache key of each stage of a node's result.

    Parameters
    ----------
    project : Project
        The node's snapshot.
    max_resolution_px : int | None, optional
        Working-image size passed to ``draw_project`` (drafts pass a small one).
    no_downscale : bool, optional
        As for ``draw_project``.
    draft : bool, optional
        A low-resolution result: keyed apart, so it never replaces a full one.
    use_vpype : bool, optional
        Whether the SVG is optimised with vpype.
    profile : Mapping[str, object] | None, optional
        The machine profile's values, for the G-code key; ``None`` gives no G-code key.
    version : str, optional
        penpath version; a new version gives new keys. Defaults to the installed one.

    Returns
    -------
    StageKeys
        One key per stage; each includes the key of the stage before it.

    Raises
    ------
    CacheError
        If the photo is missing (its content is part of the key).
    """
    data = project.model_dump(mode="json")
    image = data["image"]
    if not Path(image["path"]).is_file():
        raise CacheError(f"photo not found: {image['path']}")
    pens = [pen.model_dump(mode="json") for pen in project.palette]
    palette = len(pens) > 1
    prep_image = {k: v for k, v in image.items() if k not in DRAWING_ONLY_IMAGE_FIELDS}
    prepared = _hash(
        "prepared",
        {
            "version": version,
            "image": _by_content(prep_image),
            "paper": data["paper"],
            # A frame makes the photo smaller; its pen matters to the drawing only.
            "frame": data["frame"] and {k: v for k, v in data["frame"].items() if k != "pen"},
            # One pen: only its width sizes the working image; a palette splits by colour.
            "pens": pens if palette else [_pen_shape(pen) for pen in pens],
            "run": {"max_resolution_px": max_resolution_px, "no_downscale": no_downscale},
            "draft": draft,
        },
    )
    single = not palette and data["background_pen"] is None and not data["colour_pens"]
    draw_fields = {
        "pfm": data["pfm"],
        "style": data["style"],
        "image": {k: v for k, v in image.items() if k in DRAWING_ONLY_IMAGE_FIELDS},
        "background_pen": data["background_pen"],
        "colour_pens": data["colour_pens"],
        "layers": data["layers"],
        "text": data["text"],
        "frame": data["frame"],
    }
    drawing = _hash(
        "drawing",
        {
            "prepared": prepared,
            "fields": _by_content(draw_fields),
            # Several drawing pens are ordered (and colour pens matched) by colour.
            "pens": [_pen_shape(pen) for pen in pens] if single else pens,
        },
    )
    svg = _hash(
        "svg",
        {"drawing": drawing, "pens": pens, "use_vpype": use_vpype, "version": version},
    )
    gcode = None
    if profile is not None:
        gcode = _hash("gcode", {"svg": svg, "profile": dict(profile), "version": version})
    return StageKeys(prepared, drawing, svg, gcode)


def recolour(drawing: Drawing, project: Project) -> Drawing:
    """Return a cached single-pen drawing with the project's pen (colour, name, opacity).

    Only valid when :func:`stage_keys` gave the same drawing key, i.e. one
    drawing pen; an appended key-edge pen is left as it is.

    Raises
    ------
    CacheError
        If the project draws with more than one pen.
    """
    if len(project.palette) != 1 or project.background_pen or project.colour_pens:
        raise CacheError("only a single-pen drawing can take another pen colour")
    from penpath.core.convert import Drawing

    pens = [project.palette[0], *drawing.pens[1:]]
    return Drawing(
        paper=drawing.paper,
        pens=pens,
        strokes_by_pen=drawing.strokes_by_pen,
        image_placement=drawing.image_placement,
        resolution=drawing.resolution,
        fit_mode=drawing.fit_mode,
        clip_rect=drawing.clip_rect,
        source_size_px=drawing.source_size_px,
        working_size_px=drawing.working_size_px,
        text_strokes_by_pen=drawing.text_strokes_by_pen,
    )


# -- the store -------------------------------------------------------------------------


@dataclass
class Entry:
    """One cached result: its file, size, last use and the nodes using it."""

    stage: Stage
    file: str
    size: int
    used: float
    nodes: list[str]
    version: str | None = None
    """penpath version that made it (``None`` in indexes written before it was recorded)."""
    draft: bool = False
    seconds: float | None = None
    """How long the job that made it took (wall clock), for time estimates; ``None`` if unknown."""


def protected_nodes(session: Session) -> set[str]:
    """Nodes whose results clean-up keeps: the active node, pinned nodes, unresolved groups."""
    open_groups = {group.id for group in session.groups if not group.resolved}
    return {
        node.id
        for node in session
        if node.id == session.active_id or node.pinned or node.group in open_groups
    }


_UNITS = {"": 1, "B": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}


def parse_size(text: str) -> int:
    """Read a size such as ``2G``, ``500M``, ``1.5GiB`` or ``0`` as bytes (binary units).

    Raises
    ------
    CacheError
        If the text is not a size.
    """
    raw = text.strip().upper().removesuffix("IB").removesuffix("B")
    unit = raw[-1:] if raw[-1:] in _UNITS else ""
    number = raw[: len(raw) - len(unit)].strip()
    try:
        value = float(number)
    except ValueError:
        raise CacheError(f"not a size: {text!r} (examples: 2G, 500M, 0)") from None
    if value < 0 or value != value:
        raise CacheError(f"not a size: {text!r} (must be 0 or more)")
    return int(value * _UNITS[unit])


def format_size(size: int) -> str:
    """Show a byte count for people: ``1.8 GB``, ``340 MB``, ``12 kB`` (decimal units)."""
    for unit, step in (("GB", 1e9), ("MB", 1e6), ("kB", 1e3)):
        if size >= step:
            value = size / step
            return f"{value:.1f} {unit}" if value < 10 else f"{value:.0f} {unit}"
    return f"{size} bytes"


_F = TypeVar("_F", bound=Callable[..., Any])


def _locked(method: _F) -> _F:
    """Run a method holding the cache's lock (the job queue and the GUI both write to it)."""

    @functools.wraps(method)
    def wrapper(self: StageCache, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            return method(self, *args, **kwargs)

    return cast(_F, wrapper)


class StageCache:
    """The stage results of one session, as files with a size limit.

    Parameters
    ----------
    folder : str | Path
        The cache folder (``NAME.penpath/cache``); created when needed.
    limit_bytes : int, optional
        Size :meth:`clean` brings the folder down to. Defaults to 2 GiB.
    clock : Callable[[], float] | None, optional
        Source of "last used" times (tests pass a counter).

    Notes
    -----
    One writer per session (the GUI process); workers hand results back to it.
    The index is rewritten atomically after every change.
    """

    def __init__(
        self,
        folder: str | Path,
        *,
        limit_bytes: int = DEFAULT_LIMIT_BYTES,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.folder = Path(folder)
        self.limit_bytes = limit_bytes
        self._clock = clock or time.time
        self._lock = threading.RLock()
        self._entries: dict[str, Entry] = self._load()

    # -- reading -------------------------------------------------------------------

    def __contains__(self, key: object) -> bool:
        """Whether a key has a result whose file is still there."""
        return isinstance(key, str) and self.path(key) is not None

    def __len__(self) -> int:
        """Return the number of entries."""
        return len(self._entries)

    def entry(self, key: str) -> Entry | None:
        """Return an entry's record, or ``None``."""
        return self._entries.get(key)

    def path(self, key: str) -> Path | None:
        """Return the file of a cached result without marking it used; ``None`` if absent."""
        entry = self._entries.get(key)
        if entry is None:
            return None
        path = self.folder / entry.file
        return path if path.is_file() else None

    def older(self, node_id: str, *, suffix: str = ".svg") -> tuple[str, Entry] | None:
        """Return a node's full result made by another penpath version (key, entry).

        After an upgrade every stage key changes, so a node's old results are
        not found by key; this finds the most recently used one (``stage``
        ``svg``, file ending in ``suffix``) to show, marked, while the new one
        is made. ``None`` if there is none.
        """
        found = [
            (key, entry)
            for key, entry in self._entries.items()
            if entry.stage == "svg"
            and node_id in entry.nodes
            and entry.file.endswith(suffix)
            and not entry.draft
            and entry.version != __version__
            and (self.folder / entry.file).is_file()
        ]
        return max(found, key=lambda item: item[1].used) if found else None

    def seconds(self, key: str) -> float | None:
        """Return how long the result under ``key`` took to make; ``None`` if unknown or absent."""
        entry = self._entries.get(key)
        return entry.seconds if entry is not None else None

    @_locked
    def get(self, key: str, *, node: str | None = None) -> Path | None:
        """Return a cached result's file and mark it used (by ``node``, if given).

        An entry whose file was deleted from outside is dropped and ``None`` returned.
        """
        path = self.path(key)
        if path is None:
            if key in self._entries:
                del self._entries[key]
                self._save()
            return None
        entry = self._entries[key]
        entry.used = self._clock()
        if node is not None and node not in entry.nodes:
            entry.nodes.append(node)
        self._save()
        return path

    @property
    def total_bytes(self) -> int:
        """Size of every cached file."""
        return sum(entry.size for entry in self._entries.values())

    def rebuildable_bytes(self, protected: Iterable[str] = ()) -> int:
        """Bytes :meth:`clear` would free: entries no protected node uses ("can be rebuilt")."""
        keep = set(protected)
        return sum(e.size for e in self._entries.values() if not keep.intersection(e.nodes))

    # -- writing -------------------------------------------------------------------

    @_locked
    def put(
        self,
        stage: Stage,
        key: str,
        data: bytes | str | Path,
        *,
        suffix: str = "",
        node: str | None = None,
        draft: bool = False,
        seconds: float | None = None,
    ) -> Path:
        """Store a result and return its path in the cache.

        Parameters
        ----------
        stage : Stage
            The stage the result belongs to (its subfolder).
        key : str
            The stage key from :func:`stage_keys`.
        data : bytes | str | Path
            The result's bytes, or a file to move into the cache (``str``/``Path``).
        suffix : str, optional
            File extension, e.g. ``.svg``.
        node : str | None, optional
            The node the result was made for.
        draft : bool, optional
            A low-resolution draft result.
        seconds : float | None, optional
            How long making it took, for :meth:`seconds` (time estimates).

        Raises
        ------
        CacheError
            For an unknown stage or a missing source file.
        """
        if stage not in STAGES:
            raise CacheError(f"unknown stage {stage!r}")
        name = f"{stage}/{key}{suffix}"
        target = self.folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        old = self._entries.get(key)
        if old is not None and old.file != name:
            (self.folder / old.file).unlink(missing_ok=True)
        if isinstance(data, bytes):
            temp = target.with_name(f".{target.name}.tmp")
            temp.write_bytes(data)
            Path(temp).replace(target)
        else:
            source = Path(data)
            if not source.is_file():
                raise CacheError(f"no file to cache: {source}")
            Path(source).replace(target)
        nodes = list(old.nodes) if old is not None else []
        if node is not None and node not in nodes:
            nodes.append(node)
        self._entries[key] = Entry(
            stage, name, target.stat().st_size, self._clock(), nodes, __version__, draft, seconds
        )
        self._save()
        return target

    @_locked
    def forget_nodes(self, node_ids: Iterable[str]) -> int:
        """Drop deleted nodes from the index; entries no node uses any more are removed.

        Returns
        -------
        int
            Bytes freed.
        """
        gone = set(node_ids)
        freed = 0
        for key, entry in list(self._entries.items()):
            if not gone.intersection(entry.nodes):
                continue
            entry.nodes = [n for n in entry.nodes if n not in gone]
            if not entry.nodes:
                freed += self._remove(key)
        self._save()
        return freed

    @_locked
    def clean(self, protected: Iterable[str] = (), *, limit_bytes: int | None = None) -> list[str]:
        """Remove least-recently-used entries until the cache fits its limit.

        Entries used by a protected node are never removed, so the cache can
        stay above the limit when they alone exceed it.

        Parameters
        ----------
        protected : Iterable[str]
            Node ids to keep results for (see :func:`protected_nodes`).
        limit_bytes : int | None, optional
            Size to reach; defaults to the cache's limit.

        Returns
        -------
        list[str]
            Keys removed, oldest first.
        """
        limit = self.limit_bytes if limit_bytes is None else limit_bytes
        keep = set(protected)
        total = self.total_bytes
        removed = []
        for key, entry in sorted(self._entries.items(), key=lambda item: item[1].used):
            if total <= limit:
                break
            if keep.intersection(entry.nodes):
                continue
            total -= self._remove(key)
            removed.append(key)
        self._save()
        return removed

    @_locked
    def clear(self, protected: Iterable[str] = ()) -> list[str]:
        """Remove every entry no protected node uses ("Clear cache")."""
        return self.clean(protected, limit_bytes=0)

    # -- internals -----------------------------------------------------------------

    def _remove(self, key: str) -> int:
        """Delete an entry and its file; return its size."""
        entry = self._entries.pop(key)
        (self.folder / entry.file).unlink(missing_ok=True)
        return entry.size

    def _load(self) -> dict[str, Entry]:
        """Read the index; a missing or unreadable one starts empty (results are rebuilt)."""
        try:
            raw = json.loads((self.folder / INDEX_FILE).read_text(encoding="utf-8"))
            return {
                key: Entry(
                    stage=item["stage"],
                    file=item["file"],
                    size=int(item["size"]),
                    used=float(item["used"]),
                    nodes=[str(n) for n in item["nodes"]],
                    version=item.get("version"),
                    draft=bool(item.get("draft", False)),
                    seconds=float(item["seconds"]) if item.get("seconds") is not None else None,
                )
                for key, item in raw["entries"].items()
                if item["stage"] in STAGES
            }
        except (OSError, ValueError, KeyError, TypeError):
            return {}

    def _save(self) -> None:
        """Write the index atomically."""
        self.folder.mkdir(parents=True, exist_ok=True)
        data = {
            "format": "penpath-cache",
            "version": 1,
            "entries": {
                key: {
                    "stage": e.stage,
                    "file": e.file,
                    "size": e.size,
                    "used": e.used,
                    "nodes": e.nodes,
                    "version": e.version,
                    "draft": e.draft,
                    "seconds": e.seconds,
                }
                for key, e in self._entries.items()
            },
        }
        temp = self.folder / f".{INDEX_FILE}.tmp"
        temp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        Path(temp).replace(self.folder / INDEX_FILE)


__all__ = [
    "DEFAULT_LIMIT_BYTES",
    "DRAWING_ONLY_IMAGE_FIELDS",
    "STAGES",
    "CacheError",
    "Entry",
    "Stage",
    "StageCache",
    "StageKeys",
    "format_size",
    "parse_size",
    "protected_nodes",
    "recolour",
    "stage_keys",
]
