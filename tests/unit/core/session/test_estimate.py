"""Variant cost: results already drawn, time estimate from recorded job times (#348)."""

from __future__ import annotations

from pathlib import Path

import pytest

from penpath.core.models import Project
from penpath.core.resolve import build_project
from penpath.core.session import (
    PlanCost,
    StageCache,
    Vary,
    plan_cost,
    plan_variants,
    with_values,
)
from penpath.core.session.estimate import DRAFT_TO_FULL, is_drawn, job_seconds
from penpath.core.session.jobs import queue_keys

CIRCLE = Path(__file__).resolve().parents[3] / "fixtures" / "images" / "reference" / "circle.png"
SEED = "pfm.settings.seed"


@pytest.fixture
def base() -> Project:
    return build_project(CIRCLE, pfm="stipple", settings={"seed": 7})


@pytest.fixture
def cache(tmp_path: Path) -> StageCache:
    return StageCache(tmp_path / "cache")


def _store(
    cache: StageCache, project: Project, tmp_path: Path, *, draft: bool, seconds: float
) -> None:
    """Put a fake SVG result for a project, as the queue would."""
    source = tmp_path / f"r{len(cache)}.svg"
    source.write_text("<svg/>", encoding="utf-8")
    key = queue_keys(project, draft=draft, use_vpype=False).svg
    cache.put("svg", key, source, suffix=".svg", node="n", draft=draft, seconds=seconds)


def test_seconds_are_kept_with_the_result(base: Project, cache: StageCache, tmp_path: Path) -> None:
    _store(cache, base, tmp_path, draft=False, seconds=12.5)
    key = queue_keys(base, draft=False, use_vpype=False).svg
    assert cache.seconds(key) == 12.5
    assert StageCache(cache.folder).seconds(key) == 12.5  # survives the index round trip
    assert cache.seconds("missing") is None


def test_job_seconds_prefers_the_full_run(base: Project, cache: StageCache, tmp_path: Path) -> None:
    assert job_seconds(base, cache, use_vpype=False) is None
    _store(cache, base, tmp_path, draft=True, seconds=2.0)
    assert job_seconds(base, cache, use_vpype=False) == 2.0 * DRAFT_TO_FULL
    _store(cache, base, tmp_path, draft=False, seconds=30.0)
    assert job_seconds(base, cache, use_vpype=False) == 30.0


def test_plan_cost_counts_reuse_and_splits_over_workers(
    base: Project, cache: StageCache, tmp_path: Path
) -> None:
    plan = plan_variants(base, [Vary(SEED, [7, 8, 9, 10, 11])])
    projects = [variant.project for variant in plan.variants]
    cost = plan_cost(projects, base, cache, use_vpype=False)
    assert cost == PlanCost(5, 0, None)
    assert cost.text() == "5 variants: 5 to draw, time unknown until a step is drawn"
    _store(cache, base, tmp_path, draft=False, seconds=60.0)  # seed 7 = the base itself
    assert is_drawn(projects[0], cache, use_vpype=False)
    cost = plan_cost(projects, base, cache, use_vpype=False, workers=2)
    assert (cost.count, cost.reused, cost.to_draw) == (5, 1, 4)
    assert cost.seconds == 120.0  # 4 jobs, 2 at a time, 60 s each
    assert cost.text() == "5 variants: 1 already drawn, 4 to draw, about 2 min"


def test_everything_drawn_has_no_time(base: Project, cache: StageCache, tmp_path: Path) -> None:
    other = with_values(base, {SEED: 8})
    for project in (base, other):
        _store(cache, project, tmp_path, draft=False, seconds=10.0)
    cost = plan_cost([base, other], base, cache, use_vpype=False)
    assert cost.to_draw == 0 and cost.seconds == 0
    assert cost.text() == "2 variants: 2 already drawn, 0 to draw"
