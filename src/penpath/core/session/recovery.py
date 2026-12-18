"""Never lose a session: open-locks, crash detection, recovery folders, repairs (#346).

- A window that has a session folder open writes ``open.lock`` in it (process
  id, host, time) and removes it when it closes cleanly. A lock left by a
  process that no longer runs on this machine means penpath stopped without
  closing: :func:`crashed`.
- An unsaved session (a photo opened, no ``Save as`` yet) is still saved,
  into a *recovery folder* under the user's data folder
  (:func:`recovery_root`), so it survives a crash too.
- After a crash, :func:`unfinished` lists the nodes whose jobs were queued or
  running; the GUI queues them again.
- A node whose saved snapshot no longer validates (a setting removed by an
  upgrade) is never migrated silently: :func:`repair_node` makes a fixed
  sibling from its saved data with the failing keys dropped or set, when the
  user asks.

No Qt here.
"""

from __future__ import annotations

import copy
import json
import os
import socket
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import platformdirs
from pydantic import ValidationError

from penpath import __version__
from penpath.core.models import Project
from penpath.core.paths import APP_NAME
from penpath.core.session.store import FOLDERS, save_session
from penpath.core.session.tree import Node, Session, SessionError

LOCK_FILE = "open.lock"
UNFINISHED = ("queued", "running")


@dataclass(frozen=True)
class LockInfo:
    """Who has a session folder open."""

    pid: int
    host: str
    since: str
    version: str


# -- where unsaved sessions live ----------------------------------------------------------


def recovery_root() -> Path:
    r"""Folder of the recovery folders of unsaved sessions.

    ``$PENPATH_RECOVERY_DIR`` when set (tests), else ``recovery`` in the
    platform's user data folder (``~/.local/share/penpath/recovery`` on Linux,
    ``~/Library/Application Support/penpath/recovery`` on macOS,
    ``%LOCALAPPDATA%\penpath\recovery`` on Windows).
    """
    explicit = os.environ.get("PENPATH_RECOVERY_DIR")
    if explicit:
        return Path(explicit)
    return Path(platformdirs.user_data_dir(APP_NAME, appauthor=False)) / "recovery"


def is_recovery_folder(folder: str | Path) -> bool:
    """Whether a folder is a recovery folder (an unsaved session), not one the user chose."""
    try:
        return Path(folder).resolve().parent == recovery_root().resolve()
    except OSError:
        return False


def new_recovery_folder(session: Session) -> Path:
    """Make a recovery folder for an unsaved session, save the session there, return it."""
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
    stem = Path(session.root.label or "session").stem or "session"
    folder = recovery_root() / f"{stem}-{stamp}.penpath"
    for name in FOLDERS:
        (folder / name).mkdir(parents=True, exist_ok=True)
    save_session(session, folder)
    return folder


# -- locks -----------------------------------------------------------------------------


def lock(folder: str | Path) -> None:
    """Mark a session folder as open by this process."""
    info = {
        "pid": os.getpid(),
        "host": socket.gethostname(),
        "since": datetime.now(UTC).isoformat(timespec="seconds"),
        "version": __version__,
    }
    path = Path(folder) / LOCK_FILE
    path.write_text(json.dumps(info) + "\n", encoding="utf-8")


def unlock(folder: str | Path) -> None:
    """Remove this process's open-mark (another process's is left alone)."""
    info = lock_info(folder)
    if info is not None and (info.pid != os.getpid() or info.host != socket.gethostname()):
        return
    (Path(folder) / LOCK_FILE).unlink(missing_ok=True)


def lock_info(folder: str | Path) -> LockInfo | None:
    """Return who marked a folder open, or ``None`` (no mark or an unreadable one)."""
    try:
        data = json.loads((Path(folder) / LOCK_FILE).read_text(encoding="utf-8"))
        return LockInfo(
            int(data["pid"]), str(data["host"]), str(data["since"]), str(data["version"])
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def pid_alive(pid: int) -> bool:
    """Whether a process with this id runs on this machine."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return _windows_pid_alive(pid)
    try:
        os.kill(pid, 0)  # signal 0: only checks (never sent on POSIX)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # runs, as another user
    return True


def _windows_pid_alive(pid: int) -> bool:
    """``OpenProcess`` + ``GetExitCodeProcess`` (``os.kill`` would end the process)."""
    import ctypes

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def crashed(folder: str | Path) -> bool:
    """Whether a session was left open by a penpath that stopped without closing.

    Only a mark from this machine can be checked; one from another machine
    (a shared folder) counts as still open.
    """
    info = lock_info(folder)
    if info is None or info.host != socket.gethostname():
        return False
    return info.pid != os.getpid() and not pid_alive(info.pid)


def open_elsewhere(folder: str | Path) -> LockInfo | None:
    """Return the mark of another live process (or machine) that has the folder open."""
    info = lock_info(folder)
    if info is None or (info.pid == os.getpid() and info.host == socket.gethostname()):
        return None
    if info.host == socket.gethostname() and not pid_alive(info.pid):
        return None
    return info


def recoverable(extra: list[Path] | None = None) -> list[Path]:
    """Session folders left open by a crash, newest first.

    Looks in the recovery root and in ``extra`` (e.g. the session folder the
    app had open last).
    """
    candidates = list(extra or [])
    root = recovery_root()
    if root.is_dir():
        candidates += sorted(root.glob("*.penpath"))
    seen: set[Path] = set()
    out = []
    for folder in candidates:
        key = folder.resolve()
        if key in seen or not folder.is_dir():
            continue
        seen.add(key)
        if crashed(folder):
            out.append(folder)
    return sorted(out, key=lambda f: (f / LOCK_FILE).stat().st_mtime, reverse=True)


# -- after a crash ---------------------------------------------------------------------


def unfinished(session: Session) -> list[Node]:
    """Nodes whose job was queued or running when the session was last saved."""
    return [n for n in session if n.status in UNFINISHED and n.project is not None]


# -- after an upgrade ------------------------------------------------------------------


def _drop(data: dict[str, object], key: str) -> None:
    """Remove a dotted key (``pfm.settings.old``) from nested dicts; missing is fine."""
    parts = key.split(".")
    node: object = data
    for part in parts[:-1]:
        if not isinstance(node, dict) or part not in node:
            return
        node = node[part]
    if isinstance(node, dict):
        node.pop(parts[-1], None)


def _set(data: dict[str, object], key: str, value: object) -> None:
    """Set a dotted key in nested dicts, making the dicts on the way."""
    parts = key.split(".")
    node = data
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = {}
            node[part] = child
        node = cast("dict[str, object]", child)
    node[parts[-1]] = value


def raw_value(node: Node, key: str) -> object:
    """Return the saved value of a dotted key in an invalid node's snapshot (``None`` if absent)."""
    value: object = node.raw or {}
    for part in key.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def repair_node(
    session: Session,
    node_id: str,
    *,
    drop: list[str] | None = None,
    values: dict[str, object] | None = None,
) -> Node:
    """Make a valid sibling of a node whose snapshot no longer validates.

    Starts from the node's saved data, removes the ``drop`` keys, sets
    ``values`` (dotted keys), validates, and adds the result as a new step
    under the same parent (the broken node stays, so nothing is lost); the
    new node becomes active.

    Raises
    ------
    SessionError
        If the node is not invalid, is the root, or the fixed snapshot still
        does not validate (the message names the keys).
    """
    node = session.node(node_id)
    if node.project is not None or node.raw is None:
        raise SessionError(f"{node.label or node.id} loads fine: nothing to repair")
    if node.parent is None:
        raise SessionError("the root step cannot be repaired: open the photo again")
    data = copy.deepcopy(node.raw)
    for key in drop or []:
        _drop(data, key)
    for key, value in (values or {}).items():
        _set(data, key, value)
    palette_name = data.pop("palette_name", None)
    try:
        project = Project.model_validate(data)
    except ValidationError as e:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in error['loc'])}: {error['msg']}" for error in e.errors()
        )
        raise SessionError(f"still not valid: {problems}") from e
    project.palette_name = cast("str | None", palette_name)
    session.checkout(node.parent)
    params: dict[str, object] = {"repaired": node.id, "dropped": list(drop or [])}
    if values:
        params["set"] = dict(values)
    return session.apply(node.kind, project, params, label=f"{node.label or node.id} (repaired)")


def last_valid(session: Session, node_id: str) -> Node:
    """Return the nearest step at or above a node whose snapshot loads ("revert")."""
    for node in reversed(session.path(node_id)):
        if node.project is not None:
            return node
    return session.root


__all__ = [
    "LOCK_FILE",
    "LockInfo",
    "crashed",
    "is_recovery_folder",
    "last_valid",
    "lock",
    "lock_info",
    "new_recovery_folder",
    "open_elsewhere",
    "pid_alive",
    "raw_value",
    "recoverable",
    "recovery_root",
    "repair_node",
    "unfinished",
    "unlock",
]
