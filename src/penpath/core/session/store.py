"""Save and load a session folder; project YAML in and out (#336, for #237).

A session lives in a folder ``NAME.penpath/``::

    session.json   the tree: nodes (step, snapshot, label, note, pin, group, status)
    project.yaml   the active node's project, usable with ``penpath convert --project``
    source/        a copy of the photo, so the session survives moving the original
    assets/        images made by steps (cut-outs, crops), by content hash
    cache/         stage results (safe to delete)
    exports/       SVG, G-code and project files written from nodes

Paths inside the folder are stored relative to it (``{session}/source/owl.jpg``),
so the folder can be moved or copied to another machine. Every file is written
to a temporary name and renamed, so a crash never leaves half a file. A node
whose snapshot no longer validates (a setting removed in a newer penpath, a
missing file) loads with ``status="invalid"`` and the reason, instead of
failing the whole session.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import version as package_version
from pathlib import Path
from typing import cast

from pydantic import ValidationError

from penpath.core.models import ImageRef, Project
from penpath.core.project import load_yaml, save_yaml
from penpath.core.resolve import build_project
from penpath.core.session.tree import (
    Group,
    Node,
    NodeStatus,
    Session,
    SessionError,
    SessionState,
    StepKind,
)

SESSION_FORMAT_VERSION = 1
"""Version of ``session.json``; a newer file is refused rather than misread."""

SESSION_FILE = "session.json"
PROJECT_FILE = "project.yaml"
FOLDERS = ("source", "assets", "cache", "exports")
_PLACEHOLDER = "{session}/"


class SessionLoadError(SessionError):
    """The folder is not a session penpath can read (missing, corrupt, newer format)."""


@dataclass(frozen=True)
class SnapshotProblem:
    """A node whose saved project did not validate on load."""

    node_id: str
    keys: list[str]
    """Dotted keys that failed (``pfm.settings.old_setting``)."""
    message: str


@dataclass(frozen=True)
class LoadedSession:
    """A loaded session and the nodes that could not be restored as projects."""

    session: Session
    problems: list[SnapshotProblem]
    saved_with: str | None = None
    """penpath version that wrote ``session.json`` (``None`` if not recorded)."""


# -- files -------------------------------------------------------------------


@contextmanager
def _atomic_path(path: Path) -> Generator[Path]:
    """Yield a temporary path next to ``path``; rename it over ``path`` on success."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    os.close(fd)
    try:
        yield Path(tmp)
        Path(tmp).replace(path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """Write bytes through a temporary file next to ``path``, then rename it."""
    with _atomic_path(path) as tmp:
        tmp.write_bytes(data)


def _write_text_atomic(path: Path, text: str) -> None:
    """Write UTF-8 text with LF endings through a temporary file."""
    with _atomic_path(path) as tmp:
        tmp.write_text(text, encoding="utf-8", newline="\n")


def _save_project_atomic(project: Project, path: Path) -> None:
    """Write a project YAML through a temporary file."""
    with _atomic_path(path) as tmp:
        save_yaml(project, tmp)


def _map_strings(value: object, change: Callable[[str], str]) -> object:
    """Apply ``change`` to every string inside nested dicts and lists."""
    if isinstance(value, str):
        return change(value)
    if isinstance(value, dict):
        return {key: _map_strings(item, change) for key, item in value.items()}
    if isinstance(value, list):
        return [_map_strings(item, change) for item in value]
    return value


def _to_portable(folder: Path) -> Callable[[str], str]:
    """Turn absolute paths inside ``folder`` into ``{session}/...``."""
    root = folder.resolve()

    def change(text: str) -> str:
        if not text or not Path(text).is_absolute():
            return text
        try:
            relative = Path(text).resolve().relative_to(root)
        except ValueError:
            return text
        return _PLACEHOLDER + relative.as_posix()

    return change


def _from_portable(folder: Path) -> Callable[[str], str]:
    """Turn ``{session}/...`` back into absolute paths inside ``folder``."""
    root = folder.resolve()

    def change(text: str) -> str:
        if text.startswith(_PLACEHOLDER):
            return str(root / text[len(_PLACEHOLDER) :])
        return text

    return change


# -- session.json --------------------------------------------------------------


def _node_data(node: Node, portable: Callable[[str], str]) -> dict[str, object]:
    """One node as JSON-ready data with portable paths."""
    if node.project is not None:
        project: dict[str, object] | None = node.project.model_dump(mode="json")
        # ``palette_name`` is excluded from model dumps; keep it in the session.
        project["palette_name"] = node.project.palette_name  # type: ignore[index]
    else:
        project = node.raw
    return {
        "id": node.id,
        "parent": node.parent,
        "kind": node.kind,
        "params": _map_strings(node.params, portable),
        "label": node.label,
        "note": node.note,
        "pinned": node.pinned,
        "group": node.group,
        # An invalid node is re-checked on every load, so it may become valid again.
        "status": node.status if node.project is not None else "new",
        "created": node.created.isoformat(),
        "reason": node.reason,
        "project": _map_strings(project, portable),
    }


def session_json(session: Session, folder: Path) -> str:
    """Return the text of ``session.json`` for ``session`` saved in ``folder``.

    Raises
    ------
    SessionError
        If a step's parameters cannot be written as JSON.
    """
    state = session.state()
    portable = _to_portable(folder)
    data = {
        "format": "penpath-session",
        "version": SESSION_FORMAT_VERSION,
        "penpath": package_version("penpath"),
        "active": state.active_id,
        "next_node": state.next_node,
        "next_group": state.next_group,
        "last_child": state.last_child,
        "groups": [
            {"id": group.id, "name": group.name, "resolved": group.resolved}
            for group in state.groups
        ],
        "nodes": [_node_data(node, portable) for node in state.nodes],
    }
    try:
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    except TypeError as e:
        raise SessionError(f"step parameters must be JSON values: {e}") from e


def _pfm_errors(pfm: object) -> list[tuple[str, str]]:
    """Return a bad style's errors as ``pfm.settings.KEY`` (not one per PFM union member)."""
    from penpath.core.drawing.registry import get_pfm

    if not isinstance(pfm, dict):
        return [("pfm", "not a drawing style")]
    pfm_type = pfm.get("pfm_type")
    try:
        _, model = get_pfm(str(pfm_type))
    except KeyError:
        return [("pfm.pfm_type", f"unknown style {pfm_type!r} (removed or renamed)")]
    try:
        model.model_validate(pfm.get("settings") or {})
    except ValidationError as e:
        return [
            (".".join(["pfm", "settings", *(str(p) for p in error["loc"])]), str(error["msg"]))
            for error in e.errors()
        ]
    return [("pfm", "not a valid drawing style")]


def _errors(raw: dict[str, object], error: ValidationError) -> list[tuple[str, str]]:
    """Return ``(dotted key, message)`` per failure; style errors in the style's own keys."""
    out: list[tuple[str, str]] = []
    style_done = False
    for item in error.errors():
        loc = item["loc"]
        if loc and loc[0] == "pfm":
            if not style_done:
                out += _pfm_errors(raw.get("pfm"))
                style_done = True
            continue
        out.append((".".join(str(part) for part in loc), str(item["msg"])))
    return out


def _validate_node(data: dict[str, object]) -> tuple[Project | None, SnapshotProblem | None]:
    """Validate one saved snapshot; report the failing keys instead of raising."""
    raw = dict(cast("dict[str, object]", data.get("project") or {}))
    palette_name = raw.pop("palette_name", None)
    try:
        project = Project.model_validate(raw)
        project.palette_name = cast("str | None", palette_name)
        return project, None
    except ValidationError as e:
        errors = _errors(raw, e)
        keys = list(dict.fromkeys(key for key, _ in errors))
        messages = "; ".join(f"{key}: {message}" for key, message in errors)
        return None, SnapshotProblem(str(data["id"]), keys, messages)


def _node_from_data(data: dict[str, object]) -> tuple[Node, SnapshotProblem | None]:
    """Rebuild a node; an invalid snapshot keeps its raw data and the reason."""
    project, problem = _validate_node(data)
    raw = data.get("project")
    return Node(
        id=str(data["id"]),
        parent=cast("str | None", data["parent"]),
        kind=cast("StepKind", data["kind"]),
        params=cast("dict[str, object]", data.get("params") or {}),
        project=project,
        label=str(data.get("label", "")),
        note=str(data.get("note", "")),
        pinned=bool(data.get("pinned")),
        group=cast("str | None", data.get("group")),
        status=cast("NodeStatus", data.get("status", "new")) if problem is None else "invalid",
        created=datetime.fromisoformat(str(data["created"])),
        problem=problem.message if problem is not None else None,
        raw=cast("dict[str, object]", raw) if problem is not None else None,
        reason=cast("str | None", data.get("reason")),
    ), problem


def parse_session_json(text: str, folder: Path) -> LoadedSession:
    """Rebuild a session from ``session.json`` text saved in ``folder``.

    Raises
    ------
    SessionLoadError
        If the text is not a session file, is from a newer format, or its
        tree is broken.
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise SessionLoadError(f"{SESSION_FILE} is not valid JSON: {e}") from e
    if not isinstance(data, dict) or data.get("format") != "penpath-session":
        raise SessionLoadError(f"{SESSION_FILE} is not a penpath session")
    version = data.get("version")
    if not isinstance(version, int) or version > SESSION_FORMAT_VERSION:
        raise SessionLoadError(
            f"{SESSION_FILE} has format version {version}; this penpath reads up to "
            f"{SESSION_FORMAT_VERSION}: update penpath"
        )
    data = cast("dict[str, object]", _map_strings(data, _from_portable(folder)))
    try:
        built = [_node_from_data(node) for node in cast("list[dict[str, object]]", data["nodes"])]
        state = SessionState(
            nodes=[node for node, _ in built],
            groups=[
                Group(str(g["id"]), str(g["name"]), bool(g.get("resolved", False)))
                for g in cast("list[dict[str, object]]", data.get("groups", []))
            ],
            active_id=str(data["active"]),
            last_child=cast("dict[str, str]", data.get("last_child", {})),
            next_node=int(cast("int", data["next_node"])),
            next_group=int(cast("int", data.get("next_group", 1))),
        )
        session = Session.from_state(state)
    except (KeyError, TypeError, ValueError) as e:
        raise SessionLoadError(f"{SESSION_FILE} is damaged: {e}") from e
    saved_with = data.get("penpath")
    return LoadedSession(
        session,
        [problem for _, problem in built if problem is not None],
        str(saved_with) if saved_with else None,
    )


# -- folders -------------------------------------------------------------------


def create_session(
    folder: str | Path, photo: str | Path, project: Project | None = None
) -> Session:
    """Make a new session folder for a photo and save its root node.

    The photo is copied to ``source/``; the root's project points at the copy.

    Parameters
    ----------
    folder : str | Path
        The session folder to create (``owl.penpath``); must not exist or be empty.
    photo : str | Path
        The photo to open.
    project : Project | None, optional
        Starting settings; default ``penpath convert``'s defaults for the photo.

    Returns
    -------
    Session
        A session whose root is the opened photo.

    Raises
    ------
    SessionError
        If the folder already holds files.
    FileNotFoundError
        If the photo does not exist.
    """
    folder = Path(folder)
    photo = Path(photo)
    if folder.exists() and any(folder.iterdir()):
        raise SessionError(f"{folder} is not empty: choose a new session folder")
    if not photo.is_file():
        raise FileNotFoundError(f"photo not found: {photo}")
    for name in FOLDERS:
        (folder / name).mkdir(parents=True, exist_ok=True)
    copy = folder / "source" / photo.name
    shutil.copy2(photo, copy)
    copy = copy.resolve()
    if project is None:
        start = build_project(copy)
    else:
        start = project.model_copy(
            update={"image": ImageRef.model_validate({**project.image.model_dump(), "path": copy})},
            deep=True,
        )
    session = Session(start, params={"photo": photo.name}, label=photo.name)
    save_session(session, folder)
    return session


def save_session(session: Session, folder: str | Path) -> None:
    """Write ``session.json`` and the active node's ``project.yaml``, atomically.

    Raises
    ------
    SessionError
        If a step's parameters cannot be written as JSON.
    """
    folder = Path(folder)
    for name in FOLDERS:
        (folder / name).mkdir(parents=True, exist_ok=True)
    _write_text_atomic(folder / SESSION_FILE, session_json(session, folder))
    active = session.active.project
    if active is not None:
        _save_project_atomic(active, folder / PROJECT_FILE)


def copy_session(
    session: Session, folder: str | Path, *, from_folder: str | Path | None = None
) -> LoadedSession:
    """Save a whole session into a new folder ("Save as") and load it from there.

    The pictures it needs come along: ``source/`` and ``assets/`` of
    ``from_folder`` (the folder it was saved in, if any; the ``cache/`` is not
    copied, results are rebuilt), and the root photo when it lies outside that
    folder (an unsaved session), copied to ``source/`` with every reference to
    it changed to the copy.

    Raises
    ------
    SessionError
        If ``folder`` already holds files or the root's photo is missing.
    """
    folder = Path(folder)
    if folder.exists() and any(folder.iterdir()):
        raise SessionError(f"{folder} is not empty: choose a new session folder")
    root = session.root.project
    if root is None:
        raise SessionError("the session's photo is missing")
    old = Path(from_folder) if from_folder is not None else None
    for name in FOLDERS:
        (folder / name).mkdir(parents=True, exist_ok=True)
    if old is not None:
        for name in ("source", "assets"):
            if (old / name).is_dir():
                shutil.copytree(old / name, folder / name, dirs_exist_ok=True)
    photo = Path(root.image.path)
    renamed: dict[str, str] = {}
    inside = old is not None and photo.resolve().is_relative_to(old.resolve())
    if not inside:
        if not photo.is_file():
            raise SessionError(f"the session's photo is missing: {photo}")
        copy = (folder / "source" / photo.name).resolve()
        shutil.copy2(photo, copy)
        renamed = {str(photo): str(copy), str(photo.resolve()): str(copy)}
    data = json.loads(session_json(session, old if old is not None else folder))
    data = _map_strings(data, lambda text: renamed.get(text, text))
    _write_text_atomic(folder / SESSION_FILE, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    loaded = load_session(folder)
    save_session(loaded.session, folder)
    return loaded


def load_session(folder: str | Path) -> LoadedSession:
    """Load a session folder.

    Raises
    ------
    SessionLoadError
        If there is no readable ``session.json``.
    """
    folder = Path(folder)
    path = folder / SESSION_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise SessionLoadError(f"cannot read {path}: {e}") from e
    return parse_session_json(text, folder)


# -- project YAML ----------------------------------------------------------------


def convert_command(project_file: Path, svg: Path | None = None) -> str:
    """Return the ``penpath convert`` command that reproduces a project file.

    Quoted for the shell of this OS (``cmd.exe`` rules on Windows).
    """
    args = ["penpath", "convert", "--project", str(project_file)]
    if svg is not None:
        args += ["-o", str(svg)]
    return subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)


def export_project(
    session: Session, node_id: str, path: str | Path, *, svg: str | Path | None = None
) -> str:
    """Write a node's project as YAML; return the CLI command that reproduces it.

    Parameters
    ----------
    session : Session
        The session holding the node.
    node_id : str
        The node to export.
    path : str | Path
        Project YAML to write (atomically).
    svg : str | Path | None, optional
        Output SVG for the command line; default the project's own output path.

    Returns
    -------
    str
        A shell command, e.g. ``penpath convert --project owl.yaml -o owl.svg``.

    Raises
    ------
    SessionError
        If the node's snapshot did not validate.
    """
    path = Path(path)
    _save_project_atomic(session.node(node_id).draft(), path)
    return convert_command(path, Path(svg) if svg is not None else None)


_DRAW_FIELDS = (
    "paper",
    "pen",
    "pens",
    "background_pen",
    "colour_pens",
    "layers",
    "palette_name",
    "pfm",
    "style",
    "output_path",
)


def import_project(project_file: str | Path, folder: str | Path) -> Session:
    """Make a session from a project YAML, as a chain of nodes.

    The chain is: open the photo (``penpath convert``'s defaults), the image
    settings (filters, cut-out, tone...), the drawing (paper, pens, style),
    and the text and frame, each only when it changes something. The last node's
    project is the file's project, with the photo copied into the session.

    Raises
    ------
    penpath.core.project.ProjectLoadError
        If the YAML cannot be loaded.
    SessionError
        If the folder already holds files.
    """
    loaded = load_yaml(Path(project_file))
    session = create_session(folder, loaded.image.path)
    copy = session.root.draft().image.path
    image = ImageRef.model_validate({**loaded.image.model_dump(), "path": copy})
    steps: list[tuple[StepKind, str, dict[str, object]]] = [
        ("image", "image settings", {"image": image}),
        ("draw", "drawing", {name: getattr(loaded, name) for name in _DRAW_FIELDS}),
        (
            "finish",
            "text and frame" if loaded.frame else "text",
            {"text": loaded.text, "frame": loaded.frame},
        ),
    ]
    for kind, label, update in steps:
        draft = session.active.draft()
        after = draft.model_copy(update=update, deep=True)
        changed = after.model_dump(mode="json") != draft.model_dump(mode="json")
        if changed or after.palette_name != draft.palette_name:
            session.apply(kind, after, {"imported": Path(project_file).name}, label=label)
    save_session(session, folder)
    return session


__all__ = [
    "FOLDERS",
    "PROJECT_FILE",
    "SESSION_FILE",
    "SESSION_FORMAT_VERSION",
    "LoadedSession",
    "SessionLoadError",
    "SnapshotProblem",
    "convert_command",
    "create_session",
    "export_project",
    "import_project",
    "load_session",
    "parse_session_json",
    "save_session",
    "session_json",
    "write_bytes_atomic",
]
