"""Headless core of the GUI (#237): the session history tree, no Qt import.

:mod:`penpath.core.session.tree` holds the history; :mod:`penpath.core.session.store`
saves it as a session folder and reads and writes project YAML;
:mod:`penpath.core.session.variants` turns one step into a group of sibling
branches; :mod:`penpath.core.session.image_steps` (crop/rotate, cutout, erase,
upscale, denoise) stores new pictures as session assets;
:mod:`penpath.core.session.replay` edits a step in the middle or leaves one out
and rebuilds the later steps; :mod:`penpath.core.session.cache` keys each
stage of a result and keeps the results with a size limit;
:mod:`penpath.core.session.jobs` computes nodes in worker processes;
:mod:`penpath.core.session.recovery` marks open sessions, finds crashed ones and
repairs steps that no longer validate;
:mod:`penpath.core.session.export` writes a node's files and plot numbers.
"""

from penpath.core.session.cache import (
    CacheError,
    StageCache,
    StageKeys,
    protected_nodes,
    recolour,
    stage_keys,
)
from penpath.core.session.estimate import PlanCost, plan_cost
from penpath.core.session.export import (
    ExportError,
    ExportResult,
    PlotNumbers,
    export_node,
    plot_numbers,
)
from penpath.core.session.jobs import (
    JobEvent,
    JobOutput,
    JobQueue,
    apply_event,
    big_models,
    compute_now,
)
from penpath.core.session.recovery import (
    crashed,
    lock,
    new_recovery_folder,
    recoverable,
    repair_node,
    unfinished,
    unlock,
)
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
    copy_session,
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
    PFM_KEY,
    Step,
    Variant,
    VariantCapError,
    VariantError,
    VariantPlan,
    Vary,
    apply_chains,
    apply_variants,
    copy_steps,
    make_variations,
    plan_variants,
    step_kind,
    step_label,
    variant_count,
    vary_range,
    with_values,
)

__all__ = [
    "ABSENT",
    "DEFAULT_CAP",
    "NODE_STATUSES",
    "PFM_KEY",
    "STEP_KINDS",
    "CacheError",
    "Change",
    "ExportError",
    "ExportResult",
    "Group",
    "JobEvent",
    "JobOutput",
    "JobQueue",
    "LoadedSession",
    "Node",
    "NodeStatus",
    "PlanCost",
    "PlotNumbers",
    "ReplayError",
    "Replayed",
    "Session",
    "SessionError",
    "SessionLoadError",
    "SessionState",
    "SnapshotProblem",
    "StageCache",
    "StageKeys",
    "Step",
    "StepKind",
    "Variant",
    "VariantCapError",
    "VariantError",
    "VariantPlan",
    "Vary",
    "apply_chains",
    "apply_event",
    "apply_variants",
    "big_models",
    "compute_now",
    "convert_command",
    "copy_session",
    "copy_steps",
    "crashed",
    "create_session",
    "diff_projects",
    "disable_step",
    "edit_step",
    "export_node",
    "export_project",
    "import_project",
    "load_session",
    "lock",
    "make_variations",
    "new_recovery_folder",
    "plan_cost",
    "plan_variants",
    "plot_numbers",
    "protected_nodes",
    "recolour",
    "recoverable",
    "repair_node",
    "replay_info",
    "replay_onto",
    "save_session",
    "stage_keys",
    "step_kind",
    "step_label",
    "unfinished",
    "unlock",
    "variant_count",
    "vary_range",
    "with_values",
]
