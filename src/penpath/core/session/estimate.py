"""What making a set of variants costs: how many are drawn already, and roughly how long (#348).

The job queue records how long each result took (``StageCache`` entries'
``seconds``). A variant whose full drawing is already in the cache (same
stage key) is reused, not drawn again. The time for the others is estimated
from the base step: its full run if it was timed, else its draft's time
scaled up by :data:`DRAFT_TO_FULL`; with no timing at all there is no estimate.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from penpath.core.models import Project
from penpath.core.session.cache import CacheError, StageCache
from penpath.core.session.export import format_duration
from penpath.core.session.jobs import queue_keys

DRAFT_TO_FULL = 8.0
"""A full run takes about this many times as long as its draft (384 px working image)."""


@dataclass(frozen=True)
class PlanCost:
    """The cost of a set of variants.

    Attributes
    ----------
    count : int
        Variants that would be made.
    reused : int
        Of those, how many have their full drawing in the cache already.
    seconds : float | None
        Estimated wall-clock time for the rest; ``None`` when nothing was timed yet.
    """

    count: int
    reused: int
    seconds: float | None

    @property
    def to_draw(self) -> int:
        """Variants that need drawing."""
        return self.count - self.reused

    def text(self) -> str:
        """One line: ``4 variants: 1 already drawn, 3 to draw, about 2 min``."""
        parts = [f"{self.count} variant{'s' if self.count != 1 else ''}"]
        details = []
        if self.reused:
            details.append(f"{self.reused} already drawn")
        details.append(f"{self.to_draw} to draw")
        if self.to_draw and self.seconds is not None:
            details.append(f"about {format_duration(self.seconds)}")
        elif self.to_draw:
            details.append("time unknown until a step is drawn")
        return f"{parts[0]}: {', '.join(details)}"


def job_seconds(project: Project, cache: StageCache, *, use_vpype: bool = True) -> float | None:
    """Return how long a full run of ``project`` takes, from the cache's timings.

    The full run's own time if it was recorded, else the draft's times
    :data:`DRAFT_TO_FULL`; ``None`` when neither was timed.
    """
    try:
        full = cache.seconds(queue_keys(project, draft=False, use_vpype=use_vpype).svg)
        if full is not None:
            return full
        draft = cache.seconds(queue_keys(project, draft=True).svg)
    except CacheError:
        return None
    return draft * DRAFT_TO_FULL if draft is not None else None


def is_drawn(project: Project, cache: StageCache, *, use_vpype: bool = True) -> bool:
    """Whether the full drawing of ``project`` is in the cache already."""
    try:
        return queue_keys(project, draft=False, use_vpype=use_vpype).svg in cache
    except CacheError:
        return False


def plan_cost(
    projects: Sequence[Project],
    base: Project,
    cache: StageCache,
    *,
    use_vpype: bool = True,
    workers: int = 1,
) -> PlanCost:
    """Count the variants already drawn and estimate the time of the others.

    Parameters
    ----------
    projects : Sequence[Project]
        The variants' projects (e.g. a :class:`~penpath.core.session.variants.VariantPlan`'s).
    base : Project
        The step they vary; its timing is the estimate per variant.
    cache : StageCache
        The session's cache.
    use_vpype : bool, optional
        As the job queue runs (it changes the stage keys).
    workers : int, optional
        Jobs that run at the same time.
    """
    reused = sum(is_drawn(project, cache, use_vpype=use_vpype) for project in projects)
    to_draw = len(projects) - reused
    each = job_seconds(base, cache, use_vpype=use_vpype)
    seconds = None
    if each is not None:
        seconds = each * math.ceil(to_draw / max(1, workers))
    return PlanCost(len(projects), reused, seconds)


__all__ = ["DRAFT_TO_FULL", "PlanCost", "is_drawn", "job_seconds", "plan_cost"]
