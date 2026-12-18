"""Job queue: parallel = serial, priorities, limits, cancel and kill, cache hand-off (#341)."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from penpath.core.convert import draw_project
from penpath.core.drawing.pfm_stipple import StippleSettings
from penpath.core.models import Project, make_pfm_settings
from penpath.core.resolve import build_project
from penpath.core.session import (
    JobEvent,
    JobQueue,
    Session,
    StageCache,
    apply_event,
    big_models,
    create_session,
    load_session,
    save_session,
    with_values,
)
from penpath.core.session.jobs import drawing_bytes, drawing_from_bytes, queue_keys

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "images" / "reference"
CIRCLE = FIXTURES / "circle.png"
RUNNERS = "job_runners"


def _project(seed: int = 7) -> Project:
    return build_project(CIRCLE, pfm="stipple", settings={"seed": seed})


def _session(seeds: list[int]) -> tuple[Session, list[str]]:
    """A root and one draw node per seed, siblings."""
    session = Session(_project())
    ids = []
    for seed in seeds:
        session.checkout(session.root_id)
        project = session.active.draft()
        project.pfm = make_pfm_settings("stipple", StippleSettings(seed=seed))
        ids.append(session.apply("draw", project, {"seed": seed}).id)
    return session, ids


class Recorder:
    """Collect events from the queue's thread."""

    def __init__(self) -> None:
        self.events: list[JobEvent] = []
        self._lock = threading.Lock()

    def __call__(self, event: JobEvent) -> None:
        with self._lock:
            self.events.append(event)

    def of(self, status: str) -> list[JobEvent]:
        with self._lock:
            return [e for e in self.events if e.status == status]

    def until(self, status: str, count: int = 1, timeout: float = 60) -> list[JobEvent]:
        end = time.monotonic() + timeout
        while len(self.of(status)) < count:
            if time.monotonic() > end:
                raise AssertionError(f"waited for {count} {status}: {self.events}")
            time.sleep(0.02)
        return self.of(status)


@pytest.fixture
def cache(tmp_path: Path) -> StageCache:
    return StageCache(tmp_path / "cache")


@pytest.fixture
def recorder() -> Recorder:
    return Recorder()


def _queue(cache: StageCache, recorder: Recorder, runner: str = "quick", **kw: object) -> JobQueue:
    options: dict[str, object] = {"workers": 2, "use_vpype": False, "listener": recorder}
    options.update(kw)
    return JobQueue(cache, runner=f"{RUNNERS}:{runner}", **options)  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def _no_leftover_threads() -> Iterator[None]:
    yield
    assert not [t for t in threading.enumerate() if t.name == "penpath-jobs" and t.is_alive()]


# -- real conversions -----------------------------------------------------------------


def test_parallel_results_equal_serial_ones(tmp_path: Path, cache: StageCache) -> None:
    session, ids = _session([1, 2, 3])
    with JobQueue(cache, workers=2, use_vpype=False) as queue:
        for node_id in ids:
            queue.submit(session.node(node_id))
        assert queue.wait(timeout=180)
        events = queue.poll()
        outputs = {node_id: queue.result(session.node(node_id)) for node_id in ids}
    assert sorted(e.node_id for e in events if e.status == "ready") == sorted(ids)
    for node_id in ids:
        output = outputs[node_id]
        assert output is not None
        assert output.preview.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        serial = draw_project(session.node(node_id).draft()).to_svg(
            tmp_path / f"{node_id}.svg", use_vpype=False
        )
        assert output.svg.read_bytes() == serial.read_bytes()
    assert not (cache.folder / ".work").exists()


def test_a_cached_result_needs_no_job_and_a_new_pen_colour_reuses_the_drawing(
    tmp_path: Path, cache: StageCache
) -> None:
    session, (node_id,) = _session([4])
    with JobQueue(cache, workers=1, use_vpype=False) as queue:
        assert queue.submit(session.node(node_id)) is not None
        assert queue.wait(timeout=120)
        assert queue.submit(session.node(node_id)) is None
        cached = [e for e in queue.poll() if e.message == "cached"]
        assert len(cached) == 1
        assert cached[0].status == "ready"

        session.checkout(node_id)
        project = with_values(session.active.draft(), {"pen.color": "#cc0000", "pen.name": "red"})
        red = session.apply("finish", project, {"pen": "red"})
        assert queue.submit(red) is not None
        assert queue.wait(timeout=120)
        events = queue.poll()
        # Only the SVG stage ran: the strokes came from the cache.
        assert [e.message for e in events if e.status == "progress"] == ["Exporting SVG"]
        output = queue.result(red)
    assert output is not None
    fresh = draw_project(red.draft()).to_svg(tmp_path / "red.svg", use_vpype=False)
    assert output.svg.read_bytes() == fresh.read_bytes()


def test_drawing_round_trips_through_the_cache_format(tmp_path: Path) -> None:
    drawing = draw_project(_project())
    again = drawing_from_bytes(drawing_bytes(drawing))
    first = drawing.to_svg(tmp_path / "a.svg", use_vpype=False)
    second = again.to_svg(tmp_path / "b.svg", use_vpype=False)
    assert first.read_bytes() == second.read_bytes()


def test_drafts_are_kept_apart_from_full_results(cache: StageCache, recorder: Recorder) -> None:
    session, (node_id,) = _session([5])
    with _queue(cache, recorder) as queue:
        queue.submit(session.node(node_id), draft=True)
        assert queue.wait(timeout=60)
        assert queue.result(session.node(node_id), draft=True) is not None
        assert queue.result(session.node(node_id)) is None


# -- scheduling -----------------------------------------------------------------------


def test_priorities_editing_draft_then_viewed_then_group_then_rest(
    cache: StageCache, recorder: Recorder
) -> None:
    session, ids = _session([30, 11, 12, 13, 14])
    blocker, rest, viewed, edited, member = (session.node(i) for i in ids)
    group = session.new_group("sweep")
    session.add_to_group(member.id, group.id)
    member = session.node(member.id)
    with _queue(cache, recorder, runner="polite", workers=1) as queue:
        queue.submit(blocker)
        recorder.until("running")
        queue.submit(rest)
        queue.submit(rest, draft=True)
        queue.submit(member)
        queue.submit(viewed)
        queue.submit(edited, draft=True)
        queue.submit(edited)
        queue.set_focus(editing=edited.id, viewing=viewed.id, group=group.id)
        order = [(node, draft) for _, node, draft, state in queue.pending() if state == "queued"]
        assert order == [
            (edited.id, True),
            (viewed.id, False),
            (edited.id, False),
            (member.id, False),
            (rest.id, True),
            (rest.id, False),
        ]
        queue.set_focus(viewing=rest.id)
        order = [(node, draft) for _, node, draft, state in queue.pending() if state == "queued"]
        assert order[:2] == [(rest.id, True), (rest.id, False)]
        queue.cancel_all()


def test_submitting_twice_returns_the_same_job(cache: StageCache, recorder: Recorder) -> None:
    session, (node_id,) = _session([30])
    with _queue(cache, recorder, runner="polite", workers=1) as queue:
        first = queue.submit(session.node(node_id))
        assert queue.submit(session.node(node_id)) == first
        assert queue.submit(session.node(node_id), draft=True) != first


def test_low_memory_runs_one_job_at_a_time(cache: StageCache, recorder: Recorder) -> None:
    session, ids = _session([300, 301, 302])
    with _queue(cache, recorder, workers=3, memory=lambda: 0) as queue:
        for node_id in ids:
            queue.submit(session.node(node_id))
        assert queue.wait(timeout=60)
    _assert_never_parallel(recorder.events)


def test_one_job_per_big_model(cache: StageCache, recorder: Recorder) -> None:
    session, ids = _session([300, 301])
    nodes = []
    for node_id in ids:
        session.checkout(node_id)
        project = session.active.draft()
        project.image.remove_background = "people"
        nodes.append(session.apply("image", project, {"step": "cutout"}))
    with _queue(cache, recorder, workers=2) as queue:
        for node in nodes:
            queue.submit(node)
        assert queue.wait(timeout=60)
    _assert_never_parallel(recorder.events)
    assert len(recorder.of("ready")) == 2


def _assert_never_parallel(events: list[JobEvent]) -> None:
    running = 0
    for event in events:
        if event.status == "running":
            running += 1
            assert running == 1, events
        elif event.status in ("ready", "failed", "cancelled"):
            running -= 1


def test_big_models() -> None:
    project = _project()
    assert big_models(project) == frozenset()
    project.image.remove_background = "any"
    project.image.upscale = "auto"
    assert big_models(project) == {"cutout", "upscale"}
    project = _project()
    project.image.filters.add_step("shade", depth="auto")
    assert big_models(project) == {"depth"}


# -- progress, failures, cancel ---------------------------------------------------------


def test_progress_and_a_failed_job_leaves_its_node_with_the_reason(
    tmp_path: Path, cache: StageCache, recorder: Recorder
) -> None:
    session, (node_id,) = _session([1])
    with _queue(cache, recorder, runner="broken") as queue:
        queue.submit(session.node(node_id))
        (failed,) = recorder.until("failed")
    assert failed.message == f"ValueError: no good: {node_id}"
    for event in recorder.events:
        apply_event(session, event)
    node = session.node(node_id)
    assert (node.status, node.reason) == ("failed", f"ValueError: no good: {node_id}")
    assert len(cache) == 0

    folder = tmp_path / "s.penpath"
    create_session(folder, CIRCLE)
    save_session(session, folder)
    assert load_session(folder).session.node(node_id).reason == node.reason


def test_ready_events_report_progress_and_set_the_node_status(
    cache: StageCache, recorder: Recorder
) -> None:
    session, (node_id,) = _session([1])
    with _queue(cache, recorder) as queue:
        queue.submit(session.node(node_id))
        assert queue.wait(timeout=60)
    assert [e.status for e in recorder.events] == ["queued", "running", "progress", "ready"]
    assert recorder.of("progress")[0].message == "Drawing"
    for event in recorder.events:
        apply_event(session, event)
    assert session.node(node_id).status == "ready"
    assert session.node(node_id).reason is None
    project = session.node(node_id).draft()
    seconds = cache.seconds(queue_keys(project, draft=False, use_vpype=False).svg)
    assert seconds is not None and seconds > 0  # kept for time estimates (#348)


def test_draft_events_leave_the_node_status_alone(cache: StageCache, recorder: Recorder) -> None:
    session, (node_id,) = _session([1])
    with _queue(cache, recorder) as queue:
        queue.submit(session.node(node_id), draft=True)
        assert queue.wait(timeout=60)
    for event in recorder.events:
        apply_event(session, event)
    assert session.node(node_id).status == "new"


def test_cooperative_cancel_writes_nothing(cache: StageCache, recorder: Recorder) -> None:
    session, (node_id,) = _session([30])
    with _queue(cache, recorder, runner="polite") as queue:
        queue.submit(session.node(node_id))
        recorder.until("progress")
        assert queue.cancel(node_id) != []
        (event,) = recorder.until("cancelled", timeout=10)
        assert event.message == "cancelled"
    assert len(cache) == 0
    assert not (cache.folder / ".work").exists()


def test_a_stuck_worker_is_killed_and_the_queue_goes_on(
    cache: StageCache, recorder: Recorder
) -> None:
    session, (stuck_id, next_id) = _session([1, 2])
    with _queue(cache, recorder, runner="stuck", workers=1, kill_after=0.5) as queue:
        queue.submit(session.node(stuck_id))
        recorder.until("progress")
        queue.cancel(stuck_id)
        (event,) = recorder.until("cancelled", timeout=20)
        assert event.message == "cancelled (worker stopped)"
        assert len(cache) == 0
        # The half-written file never reaches the cache; a new worker takes the next job.
        queue.submit(session.node(next_id))
        queue.cancel(next_id)
    assert not (cache.folder / ".work").exists()


def test_cancelling_a_node_cancels_the_jobs_below_it(cache: StageCache, recorder: Recorder) -> None:
    session, (parent_id, other_id) = _session([30, 31])
    session.checkout(parent_id)
    child = session.apply("finish", session.active.draft(), {"x": 1})
    with _queue(cache, recorder, runner="polite", workers=1) as queue:
        queue.submit(session.node(parent_id))
        recorder.until("running")
        queue.submit(child)
        queue.submit(session.node(other_id))
        cancelled = queue.cancel(parent_id, session)
        assert len(cancelled) == 2
        recorder.until("cancelled", 2, timeout=10)
        assert {e.node_id for e in recorder.of("cancelled")} == {parent_id, child.id}
        assert [node for _, node, _, _ in queue.pending()] == [other_id]
        queue.cancel_all()


def test_an_invalid_node_fails_without_a_job(cache: StageCache, recorder: Recorder) -> None:
    session, (node_id,) = _session([1])
    node = session.node(node_id)
    node.project, node.problem = None, "pfm: removed"
    with _queue(cache, recorder) as queue:
        assert queue.submit(node) is None
    assert [(e.status, e.message) for e in recorder.events] == [
        ("failed", "invalid node: pfm: removed")
    ]


def test_a_closed_queue_refuses_jobs(cache: StageCache, recorder: Recorder) -> None:
    session, (node_id,) = _session([1])
    queue = _queue(cache, recorder)
    queue.close()
    with pytest.raises(RuntimeError, match="closed"):
        queue.submit(session.node(node_id))
