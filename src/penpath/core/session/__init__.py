"""Headless core of the GUI (#237): the session history tree, no Qt import.

See :mod:`penpath.core.session.tree`. Persistence, replay, variants, the stage
cache and the job queue come in later modules.
"""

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
    StepKind,
    diff_projects,
)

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
    "StepKind",
    "diff_projects",
]
