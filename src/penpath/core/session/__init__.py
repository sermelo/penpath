"""Headless core of the GUI (#237): the session history tree, no Qt import.

:mod:`penpath.core.session.tree` holds the history; :mod:`penpath.core.session.store`
saves it as a session folder and reads and writes project YAML. Replay,
variants, the stage cache and the job queue come in later modules.
"""

from penpath.core.session.store import (
    LoadedSession,
    SessionLoadError,
    SnapshotProblem,
    convert_command,
    create_session,
    export_project,
    import_project,
    load_session,
    save_session,
)
from penpath.core.session.tree import (
    ABSENT,
    NODE_STATUSES,
    STEP_KINDS,
    Change,
    Group,
    Node,
    NodeStatus,
    Session,
    SessionError,
    SessionState,
    StepKind,
    diff_projects,
)

__all__ = [
    "ABSENT",
    "NODE_STATUSES",
    "STEP_KINDS",
    "Change",
    "Group",
    "LoadedSession",
    "Node",
    "NodeStatus",
    "Session",
    "SessionError",
    "SessionLoadError",
    "SessionState",
    "SnapshotProblem",
    "StepKind",
    "convert_command",
    "create_session",
    "diff_projects",
    "export_project",
    "import_project",
    "load_session",
    "save_session",
]
