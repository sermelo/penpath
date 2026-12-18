"""Headless core of the GUI (#237): the session history tree, no Qt import.

:mod:`penpath.core.session.tree` holds the history; :mod:`penpath.core.session.store`
saves it as a session folder and reads and writes project YAML;
:mod:`penpath.core.session.variants` turns one step into a group of sibling
branches; :mod:`penpath.core.session.image_steps` (crop/rotate, cutout, erase,
upscale, denoise) stores new pictures as session assets;
:mod:`penpath.core.session.replay` edits a step in the middle or leaves one out
and rebuilds the later steps. The stage cache and the job queue come in later
modules.
"""

from penpath.core.session.replay import (
    Replayed,
    ReplayError,
    disable_step,
    edit_step,
    replay_info,
    replay_onto,
)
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
from penpath.core.session.variants import (
    DEFAULT_CAP,
    Step,
    Variant,
    VariantCapError,
    VariantError,
    VariantPlan,
    Vary,
    apply_chains,
    apply_variants,
    copy_steps,
    plan_variants,
    vary_range,
    with_values,
)

__all__ = [
    "ABSENT",
    "DEFAULT_CAP",
    "NODE_STATUSES",
    "STEP_KINDS",
    "Change",
    "Group",
    "LoadedSession",
    "Node",
    "NodeStatus",
    "ReplayError",
    "Replayed",
    "Session",
    "SessionError",
    "SessionLoadError",
    "SessionState",
    "SnapshotProblem",
    "Step",
    "StepKind",
    "Variant",
    "VariantCapError",
    "VariantError",
    "VariantPlan",
    "Vary",
    "apply_chains",
    "apply_variants",
    "convert_command",
    "copy_steps",
    "create_session",
    "diff_projects",
    "disable_step",
    "edit_step",
    "export_project",
    "import_project",
    "load_session",
    "plan_variants",
    "replay_info",
    "replay_onto",
    "save_session",
    "vary_range",
    "with_values",
]
