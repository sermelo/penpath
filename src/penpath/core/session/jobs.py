"""Job queue: compute nodes in worker processes without blocking the caller (#341, for #237).

:class:`JobQueue` runs node results (drawing -> SVG -> preview PNG) in a pool of
``spawn`` worker processes (the only start method on Windows), so the caller,
the GUI's event loop, never waits:

- **Workers**: ``cores - 1`` by default. A new job starts only while enough
  memory is free (one job always may), and only one job at a time per big
  model (subject cut-out, depth, upscale). Every limit is a constructor option.
- **Priority**: the draft of the node being edited, then the node being
  viewed, then the full run of the edited node, then the members of the
  viewed node's variant group, then the rest; at each level drafts (low
  resolution) come before full runs. :meth:`JobQueue.set_focus`
  reorders what is still queued.
- **Progress**: the pipeline's :class:`~penpath.core.convert.Reporter` stages
  arrive as :class:`JobEvent` ``progress`` events.
- **Cancel**: cooperative first (the reporter's ``cancelled()``, #334); a worker
  that has not stopped ``kill_after`` seconds later is killed and replaced.
  Cancelling a node also cancels the jobs of the nodes below it.
- **Results** go through the session's :class:`~penpath.core.session.cache.StageCache`:
  a worker writes into a private work folder, the queue moves the files into
  the cache (rename, so never half a file) and only then reports ``ready``. A
  failed or cancelled job leaves its node in place with the reason
  (:func:`apply_event` records it), and nothing in the cache.

The queue never edits the :class:`~penpath.core.session.tree.Session` itself:
events arrive on the queue's thread (``listener``) or are collected for
:meth:`JobQueue.poll`, and the caller applies them on its own thread with
:func:`apply_event`.
"""

from __future__ import annotations

import contextlib
import heapq
import io
import itertools
import json
import multiprocessing
import os
import queue as queue_module
import shutil
import sys
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import asdict, dataclass
from multiprocessing.context import SpawnContext, SpawnProcess
from multiprocessing.synchronize import Event as EventType
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import numpy as np

from penpath.core.cancel import Cancelled
from penpath.core.models import Project
from penpath.core.session.cache import CacheError, StageCache, StageKeys, recolour, stage_keys
from penpath.core.session.tree import Node, Session, SessionError

if TYPE_CHECKING:
    from multiprocessing.queues import Queue

    from penpath.core.convert import Drawing

JobStatus = Literal["queued", "running", "progress", "ready", "failed", "cancelled"]
"""What a :class:`JobEvent` reports."""

DRAFT_RESOLUTION_PX = 384
"""Longest side of a draft's working image (a quick look while editing)."""

DEFAULT_MIN_FREE_BYTES = 1024**3
"""A new job waits while less memory than this (1 GiB) is free; one job always runs."""

DEFAULT_JOB_RESERVE_BYTES = 512 * 1024**2
"""Memory counted for a job that has just started and not yet allocated (512 MiB)."""

DEFAULT_KILL_AFTER = 5.0
"""Seconds a cancelled job gets to stop by itself before its worker is killed."""

PREVIEW_PX_PER_MM = 4.0
"""Preview resolution of a full run (as ``penpath preview``); drafts use half."""

_RESERVE_SECONDS = 3.0
_TICK = 0.05


# -- picking which models a project runs ------------------------------------------------


def big_models(project: Project) -> frozenset[str]:
    """Return the large local models a project's conversion loads.

    ``cutout`` (U²-Net / IS-Net: ``remove_background``, ``mask=people|any``,
    ``background_density`` with an automatic subject), ``depth``
    (``depth=auto``) and ``upscale``. The queue runs one job per model at a time.
    """
    models: set[str] = set()
    image = project.image
    if image.remove_background is not None:
        models.add("cutout")
    if image.upscale is not None:
        models.add("upscale")
    uses_subject = (
        image.background_density < 1 or image.background_pfm is not None or image.background_gap > 0
    )
    if uses_subject and image.background_subject in ("people", "any"):
        models.add("cutout")
    values: list[object] = []
    for pfm in (project.pfm, *(layer.pfm for layer in project.layers)):
        settings = pfm.model_dump() if pfm is not None else {}
        values += [settings.get("depth"), settings.get("mask")]
    values += [mask for layer in project.layers for mask in layer.masks]
    for step in image.filters.steps:
        if step.enabled:
            values += [step.kwargs.get("depth"), step.kwargs.get("mask")]
    if "auto" in values:
        models.add("depth")
    if "people" in values or "any" in values:
        models.add("cutout")
    return frozenset(models)


def available_memory() -> int | None:
    """Return the memory free for new work in bytes, or ``None`` if it cannot be read.

    Linux reads ``MemAvailable``, Windows asks ``GlobalMemoryStatusEx``, other
    systems use ``sysconf`` where it has the figure.
    """
    try:
        if sys.platform.startswith("linux"):
            for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
        if sys.platform == "win32":
            return _windows_available_memory()
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, AttributeError):
        return None


def _windows_available_memory() -> int | None:
    """Return ``ullAvailPhys`` from ``GlobalMemoryStatusEx``."""
    import ctypes

    class _MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = _MemoryStatus()
    status.dwLength = ctypes.sizeof(_MemoryStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
        return None
    return int(status.ullAvailPhys)


def default_workers() -> int:
    """Return ``cores - 1``, at least 1 (decided on #237)."""
    return max(1, (os.cpu_count() or 2) - 1)


# -- the drawing stage's file format ----------------------------------------------------


def drawing_bytes(drawing: Drawing) -> bytes:
    """Encode a drawing for the stage cache: numbers and JSON in an ``.npz``, no pickle.

    A session folder may come from another machine, so the cache holds no
    pickled objects (loading one could run code).
    """
    lines = [line for pen in drawing.strokes_by_pen for line in pen]
    text = [line for pen in drawing.text_strokes_by_pen for line in pen]
    coords = [np.asarray(line.coords, dtype=np.float64)[:, :2] for line in lines + text]
    meta = {
        "paper": drawing.paper.model_dump(mode="json"),
        "pens": [pen.model_dump(mode="json") for pen in drawing.pens],
        "image_placement": list(drawing.image_placement),
        "resolution": asdict(drawing.resolution),
        "fit_mode": drawing.fit_mode,
        "clip_rect": list(drawing.clip_rect) if drawing.clip_rect is not None else None,
        "source_size_px": list(drawing.source_size_px),
        "working_size_px": list(drawing.working_size_px),
        "per_pen": [len(pen) for pen in drawing.strokes_by_pen],
        "text_per_pen": [len(pen) for pen in drawing.text_strokes_by_pen],
    }
    buffer = io.BytesIO()
    np.savez(
        buffer,
        meta=np.frombuffer(json.dumps(meta).encode(), dtype=np.uint8),
        lengths=np.array([len(c) for c in coords], dtype=np.int64),
        coords=np.concatenate(coords) if coords else np.zeros((0, 2)),
    )
    return buffer.getvalue()


def drawing_from_bytes(data: bytes) -> Drawing:
    """Decode :func:`drawing_bytes`."""
    from shapely.geometry import LineString

    from penpath.core.convert import Drawing
    from penpath.core.image.resolution import WorkingResolution
    from penpath.core.models import Paper, Pen
    from penpath.core.output.svg import ImagePlacement

    with np.load(io.BytesIO(data), allow_pickle=False) as npz:
        meta = json.loads(npz["meta"].tobytes().decode())
        lengths = npz["lengths"].tolist()
        coords = npz["coords"]
    starts = itertools.accumulate([0, *lengths])
    lines = [LineString(coords[s : s + n]) for s, n in zip(starts, lengths, strict=False)]
    it = iter(lines)
    strokes = [[next(it) for _ in range(n)] for n in meta["per_pen"]]
    text = [[next(it) for _ in range(n)] for n in meta["text_per_pen"]]
    resolution = meta["resolution"]
    return Drawing(
        paper=Paper.model_validate(meta["paper"]),
        pens=[Pen.model_validate(pen) for pen in meta["pens"]],
        strokes_by_pen=strokes,
        image_placement=ImagePlacement(*meta["image_placement"]),
        resolution=WorkingResolution(
            **{
                **resolution,
                "source_size_px": tuple(resolution["source_size_px"]),
                "target_size_px": tuple(resolution["target_size_px"]),
            }
        ),
        fit_mode=meta["fit_mode"],
        clip_rect=ImagePlacement(*meta["clip_rect"]) if meta["clip_rect"] else None,
        source_size_px=tuple(meta["source_size_px"]),
        working_size_px=tuple(meta["working_size_px"]),
        text_strokes_by_pen=text,
    )


# -- what travels between the queue and a worker ---------------------------------------


@dataclass(frozen=True)
class JobRequest:
    """One job as a worker gets it (picklable)."""

    job_id: int
    node_id: str
    project: Project
    draft: bool
    keys: StageKeys
    work_dir: str
    use_vpype: bool
    cached_drawing: str | None
    """File of the cached drawing to start from (a new pen colour), if any."""


@dataclass(frozen=True)
class JobOutput:
    """Where a finished job's results are: the cache files."""

    svg: Path
    preview: Path
    drawing: Path | None


Runner = Callable[[JobRequest, Any], dict[str, str]]
"""A worker's job function: ``(request, reporter) -> {"svg": ..., "preview": ..., "drawing": ...}``
(files in ``request.work_dir``). Must be importable by name (``spawn``)."""


def render_job(request: JobRequest, reporter: Any) -> dict[str, str]:
    """Make a node's drawing, SVG and preview PNG in ``request.work_dir`` (the default runner).

    A cached drawing (same drawing key, another pen colour) is recoloured
    instead of drawn again.
    """
    from penpath.core.convert import draw_project
    from penpath.core.preview import preview

    work = Path(request.work_dir)
    files: dict[str, str] = {}
    if request.cached_drawing is not None:
        drawing = recolour(
            drawing_from_bytes(Path(request.cached_drawing).read_bytes()), request.project
        )
    else:
        drawing = draw_project(
            request.project,
            max_resolution_px=DRAFT_RESOLUTION_PX if request.draft else None,
            reporter=reporter,
        )
        (work / "drawing.npz").write_bytes(drawing_bytes(drawing))
        files["drawing"] = str(work / "drawing.npz")
    svg = drawing.to_svg(work / "result.svg", use_vpype=request.use_vpype, reporter=reporter)
    files["svg"] = str(svg)
    if reporter.cancelled():
        raise Cancelled
    px_per_mm = PREVIEW_PX_PER_MM / 2 if request.draft else PREVIEW_PX_PER_MM
    files["preview"] = str(preview(svg, work / "preview.png", px_per_mm=px_per_mm, force=True))
    return files


def compute_now(
    node: Node, cache: StageCache, *, use_vpype: bool = True, reporter: Any = None
) -> JobOutput:
    """Make a node's full result in this process and store it in the cache (no queue).

    For the CLI (``penpath session export``): the result lands under the same
    stage keys a :class:`JobQueue` with the same ``use_vpype`` uses, so the GUI
    finds it later. A result already cached is returned at once.

    Parameters
    ----------
    node : Node
        The node; its snapshot must be valid.
    cache : StageCache
        The session's stage cache. Don't run a queue on it at the same time.
    use_vpype : bool, optional
        Optimise the SVG with vpype (as the GUI's queue does by default).
    reporter : Any, optional
        Progress reporter (``start``/``finish``/``message``/``set_total_stages``).

    Raises
    ------
    SessionError
        If the node's snapshot did not validate.
    CacheError
        If the stage keys cannot be made (a missing photo).
    """
    from penpath.core.convert import _NullReporter

    project = node.draft()
    keys = stage_keys(project, max_resolution_px=None, draft=False, use_vpype=use_vpype)
    svg = cache.get(keys.svg, node=node.id)
    preview = cache.get(_preview_key(keys), node=node.id)
    if svg is not None and preview is not None:
        return JobOutput(svg, preview, cache.path(keys.drawing))
    drawing = cache.path(keys.drawing)
    single = len(project.palette) == 1 and not project.background_pen and not project.colour_pens
    work = cache.folder / ".work" / f"now-{os.getpid()}-{node.id}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        request = JobRequest(
            0,
            node.id,
            project,
            False,
            keys,
            str(work),
            use_vpype,
            str(drawing) if drawing is not None and single else None,
        )
        started = time.monotonic()
        files = render_job(request, _Cancellable(reporter or _NullReporter()))
        seconds = time.monotonic() - started
        return _store_files(cache, keys, node.id, False, files, seconds=seconds)
    finally:
        shutil.rmtree(work, ignore_errors=True)


class _Cancellable:
    """Give a reporter without ``cancelled`` one that never cancels."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def cancelled(self) -> bool:
        check = getattr(self._inner, "cancelled", None)
        return bool(check()) if check is not None else False


class _WorkerReporter:
    """Reporter inside a worker: stages go to the queue, ``cancelled`` reads the shared flag."""

    def __init__(self, job_id: int, results: Queue[Any], cancel: EventType) -> None:
        self._job = job_id
        self._results = results
        self._cancel = cancel

    def start(self, name: str) -> None:
        """Send a stage start."""
        self._results.put(("progress", self._job, name))

    def finish(self) -> None:
        """Stage ends are not reported."""

    def message(self, text: str, *, markup: bool = True, style: str | None = None) -> None:
        """Messages are not reported."""

    def set_total_stages(self, total: int) -> None:
        """Stage counts are not reported."""

    def cancelled(self) -> bool:
        """Whether the queue asked this job to stop."""
        return self._cancel.is_set()


def _resolve(name: str) -> Runner:
    """Import a runner given as ``module:function``."""
    import importlib

    module, _, attr = name.partition(":")
    return getattr(importlib.import_module(module), attr)  # type: ignore[no-any-return]


def _worker_main(tasks: Queue[Any], results: Queue[Any], cancel: EventType, runner: str) -> None:
    """Worker process: run jobs from ``tasks`` until it gets ``None``."""
    run = _resolve(runner)
    while True:
        request: JobRequest | None = tasks.get()
        if request is None:
            return
        reporter = _WorkerReporter(request.job_id, results, cancel)
        try:
            files = run(request, reporter)
            if cancel.is_set():
                raise Cancelled
            results.put(("done", request.job_id, files))
        except Cancelled:
            results.put(("cancelled", request.job_id, "cancelled"))
        except Exception as e:  # ruff: ignore[catch-exception-or-base-exception] (any failure becomes the node's reason)
            reason = f"{type(e).__name__}: {e}"
            results.put(("failed", request.job_id, reason, traceback.format_exc()))


# -- the queue ---------------------------------------------------------------------------


@dataclass(frozen=True)
class JobEvent:
    """Something that happened to a job; ``status`` says what.

    ``progress`` carries the stage name in ``message``; ``failed`` and
    ``cancelled`` the reason; ``ready`` the result files in ``output``.
    """

    job_id: int
    node_id: str
    draft: bool
    status: JobStatus
    message: str = ""
    output: JobOutput | None = None


@dataclass
class _Job:
    """A job's state on the queue side."""

    id: int
    node_id: str
    project: Project
    draft: bool
    group: str | None
    keys: StageKeys
    models: frozenset[str]
    seq: int
    state: Literal["queued", "running", "done"] = "queued"
    worker: _Worker | None = None
    started: float = 0.0
    cancel_at: float | None = None
    reason: str = ""


@dataclass
class _Worker:
    """One worker process with its own task queue and cancel flag."""

    process: SpawnProcess
    tasks: Queue[Any]
    results: Queue[Any]
    """Its own result queue: killing a worker can break a queue it was writing to."""
    cancel: EventType
    job: _Job | None = None


@dataclass(frozen=True)
class Focus:
    """What the user is looking at, for priorities."""

    editing: str | None = None
    viewing: str | None = None
    group: str | None = None


class JobQueue:
    """Compute node results in worker processes, highest priority first.

    Parameters
    ----------
    cache : StageCache
        The session's stage cache; the queue is its only writer while it runs.
    workers : int | None, optional
        Worker processes; defaults to ``cores - 1``.
    min_free_bytes : int, optional
        Start a job only while this much memory is free (one job always may).
    job_reserve_bytes : int, optional
        Memory assumed taken by a job in its first seconds, before it allocates.
    model_slots : int, optional
        Jobs per big model at a time (see :func:`big_models`); 0 = no limit.
    kill_after : float, optional
        Seconds a cancelled job gets before its worker is killed.
    use_vpype : bool, optional
        Optimise full SVGs with vpype (drafts never are).
    listener : Callable[[JobEvent], None] | None, optional
        Called on the queue's thread for every event. Without one, events are
        collected for :meth:`poll`.
    memory : Callable[[], int | None] | None, optional
        Free-memory probe (tests pass a fake); defaults to :func:`available_memory`.
    runner : str, optional
        The workers' job function as ``module:function``; defaults to
        :func:`render_job`.

    Notes
    -----
    Use it as a context manager, or call :meth:`close`. While it runs, read
    results with :meth:`result`, not the cache directly.
    """

    def __init__(
        self,
        cache: StageCache,
        *,
        workers: int | None = None,
        min_free_bytes: int = DEFAULT_MIN_FREE_BYTES,
        job_reserve_bytes: int = DEFAULT_JOB_RESERVE_BYTES,
        model_slots: int = 1,
        kill_after: float = DEFAULT_KILL_AFTER,
        use_vpype: bool = True,
        listener: Callable[[JobEvent], None] | None = None,
        memory: Callable[[], int | None] | None = None,
        runner: str = "penpath.core.session.jobs:render_job",
    ) -> None:
        self.cache = cache
        self.max_workers = workers if workers is not None else default_workers()
        if self.max_workers < 1:
            raise ValueError("workers must be at least 1")
        self.min_free_bytes = min_free_bytes
        self.job_reserve_bytes = job_reserve_bytes
        self.model_slots = model_slots
        self.kill_after = kill_after
        self.use_vpype = use_vpype
        self._listener = listener
        self._memory = memory or available_memory
        self._runner = runner
        self._ctx: SpawnContext = multiprocessing.get_context("spawn")
        self._lock = threading.RLock()
        self._jobs: dict[int, _Job] = {}
        self._workers: list[_Worker] = []
        self._focus = Focus()
        self._events: queue_module.SimpleQueue[JobEvent] = queue_module.SimpleQueue()
        self._ids = itertools.count(1)
        self._seq = itertools.count()
        self._work_root = cache.folder / ".work"
        self._closed = False
        self._wake = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="penpath-jobs", daemon=True)
        self._thread.start()

    # -- caller side ---------------------------------------------------------------

    def __enter__(self) -> JobQueue:
        """Return the queue."""
        return self

    def __exit__(self, *exc: object) -> None:
        """Close the queue."""
        self.close()

    def submit(self, node: Node, *, draft: bool = False) -> int | None:
        """Queue a node's result; return the job id, or ``None`` if it was already there.

        A result already in the cache is reported ``ready`` at once (no job).
        Submitting a node that already has a queued or running job of the same
        kind returns that job.

        Parameters
        ----------
        node : Node
            The node to compute; its snapshot must be valid.
        draft : bool, optional
            A quick low-resolution result, keyed apart from the full one.

        Raises
        ------
        RuntimeError
            If the queue is closed.
        """
        if self._closed:
            raise RuntimeError("the job queue is closed")
        if node.project is None:
            self._emit(JobEvent(0, node.id, draft, "failed", f"invalid node: {node.problem}"))
            return None
        try:
            keys = self._keys(node.project, draft)
        except CacheError as e:
            self._emit(JobEvent(0, node.id, draft, "failed", str(e)))
            return None
        with self._lock:
            for job in self._jobs.values():
                if job.node_id == node.id and job.draft == draft and job.state != "done":
                    return job.id
            output = self._cached(keys, node.id)
            if output is not None:
                self._emit(JobEvent(0, node.id, draft, "ready", "cached", output))
                return None
            job = _Job(
                id=next(self._ids),
                node_id=node.id,
                project=node.project,
                draft=draft,
                group=node.group,
                keys=keys,
                models=big_models(node.project),
                seq=next(self._seq),
            )
            self._jobs[job.id] = job
        self._emit(JobEvent(job.id, node.id, draft, "queued"))
        self._wake.set()
        return job.id

    def submit_group(self, session: Session, group_id: str) -> list[int]:
        """Queue drafts of every member of a group, then their full runs."""
        members = session.members(group_id)
        ids = [self.submit(node, draft=True) for node in members if node.project is not None]
        ids += [self.submit(node) for node in members if node.project is not None]
        return [job for job in ids if job is not None]

    def set_focus(
        self, *, editing: str | None = None, viewing: str | None = None, group: str | None = None
    ) -> None:
        """Say which node is edited and viewed, and its group; queued jobs are reordered."""
        with self._lock:
            self._focus = Focus(editing, viewing, group)
        self._wake.set()

    def cancel(self, node_id: str, session: Session | None = None) -> list[int]:
        """Cancel a node's jobs, and with ``session`` those of every node below it.

        A queued job is dropped at once; a running one is asked to stop and its
        worker killed if it has not after ``kill_after`` seconds.

        Returns
        -------
        list[int]
            Ids of the jobs cancelled.
        """
        nodes = set(session.delete_plan(node_id)) if session is not None else {node_id}
        return self._cancel_where(lambda job: job.node_id in nodes)

    def cancel_all(self) -> list[int]:
        """Cancel every queued and running job."""
        return self._cancel_where(lambda _job: True)

    def result(self, node: Node, *, draft: bool = False) -> JobOutput | None:
        """Return a node's cached result files, or ``None`` if not computed yet.

        Parameters
        ----------
        node : Node
            The node; it is recorded as a user of the cache entries.
        draft : bool, optional
            The draft result instead of the full one.
        """
        if node.project is None:
            return None
        try:
            keys = self._keys(node.project, draft)
        except CacheError:
            return None
        with self._lock:
            return self._cached(keys, node.id)

    def older_result(self, node: Node) -> tuple[JobOutput, str] | None:
        """Return a node's result made by another penpath version and that version.

        For showing (marked "made with X") while :meth:`submit` makes the new
        one; ``None`` if the cache has none. The version is ``"an older penpath"``
        when the cache did not record it.
        """
        found = self.cache.older(node.id)
        if found is None:
            return None
        key, entry = found
        svg = self.cache.path(key)
        preview = self.cache.path(f"{key}-preview")
        if svg is None:
            return None
        return JobOutput(svg, preview or svg, None), entry.version or "an older penpath"

    def pending(self) -> list[tuple[int, str, bool, str]]:
        """Jobs not finished, highest priority first: ``(id, node, draft, state)``."""
        with self._lock:
            jobs = [job for job in self._jobs.values() if job.state != "done"]
            jobs.sort(key=lambda job: (job.state != "running", self._rank(job)))
            return [(job.id, job.node_id, job.draft, job.state) for job in jobs]

    def poll(self) -> list[JobEvent]:
        """Return the events collected since the last call (only without a ``listener``)."""
        out = []
        while True:
            try:
                out.append(self._events.get_nowait())
            except queue_module.Empty:
                return out

    def wait(self, timeout: float | None = None) -> bool:
        """Block until no job is queued or running; return False on timeout."""
        end = None if timeout is None else time.monotonic() + timeout
        while True:
            with self._lock:
                if all(job.state == "done" for job in self._jobs.values()):
                    return True
            if end is not None and time.monotonic() > end:
                return False
            time.sleep(_TICK)

    def close(self) -> None:
        """Cancel everything, stop the workers and the queue's thread."""
        if self._closed:
            return
        self.cancel_all()
        self._closed = True
        self._wake.set()
        self._thread.join(timeout=self.kill_after + 5)
        with self._lock:
            for worker in self._workers:
                with contextlib.suppress(OSError, ValueError):
                    worker.tasks.put(None)
            for worker in self._workers:
                worker.process.join(timeout=2)
                if worker.process.is_alive():
                    worker.process.kill()
                    worker.process.join()
            self._workers.clear()
        shutil.rmtree(self._work_root, ignore_errors=True)

    # -- priorities ----------------------------------------------------------------

    def _rank(self, job: _Job) -> tuple[int, int, int]:
        """Sort key: lower runs first."""
        focus = self._focus
        if job.draft and job.node_id == focus.editing:
            tier = 0
        elif job.node_id == focus.viewing:
            tier = 1
        elif job.node_id == focus.editing:
            tier = 2  # the full run of what is edited, once its draft is shown
        elif focus.group is not None and job.group == focus.group:
            tier = 3
        else:
            tier = 4
        return (tier, 0 if job.draft else 1, job.seq)

    # -- the queue's thread --------------------------------------------------------

    def _loop(self) -> None:
        """Dispatch, collect results, enforce kill deadlines, until closed."""
        while True:
            with self._lock:
                closing = self._closed and not any(
                    job.state == "running" for job in self._jobs.values()
                )
            if closing:
                return
            if not self._closed:
                self._dispatch()
            self._collect()
            self._enforce()
            self._wake.wait(_TICK)
            self._wake.clear()

    def _dispatch(self) -> None:
        """Start the best eligible queued jobs on idle workers."""
        while True:
            with self._lock:
                job = self._next_job()
                if job is None:
                    return
                output = self._cached(job.keys, job.node_id)
                if output is not None:
                    job.state = "done"
                    event = JobEvent(job.id, job.node_id, job.draft, "ready", "cached", output)
                else:
                    self._start(job)
                    event = JobEvent(job.id, job.node_id, job.draft, "running")
            self._emit(event)

    def _next_job(self) -> _Job | None:
        """Return the highest-priority queued job allowed to start now, or ``None``."""
        running = [job for job in self._jobs.values() if job.state == "running"]
        if len(running) >= self.max_workers:
            return None
        if running and not self._memory_ok(running):
            return None
        busy: dict[str, int] = {}
        for job in running:
            for model in job.models:
                busy[model] = busy.get(model, 0) + 1
        queued = [(self._rank(job), job) for job in self._jobs.values() if job.state == "queued"]
        heapq.heapify(queued)
        while queued:
            _, job = heapq.heappop(queued)
            if self.model_slots and any(busy.get(m, 0) >= self.model_slots for m in job.models):
                continue
            return job
        return None

    def _memory_ok(self, running: list[_Job]) -> bool:
        """Whether there is room for one more job (``running`` is not empty)."""
        free = self._memory()
        if free is None:
            return True
        now = time.monotonic()
        fresh = sum(1 for job in running if now - job.started < _RESERVE_SECONDS)
        return free - fresh * self.job_reserve_bytes >= self.min_free_bytes

    def _start(self, job: _Job) -> None:
        """Hand a job to an idle worker (starting one if needed)."""
        worker = next((w for w in self._workers if w.job is None), None)
        if worker is None:
            worker = self._spawn()
        work = self._work_root / f"job{job.id}"
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        drawing = self.cache.path(job.keys.drawing)
        project = job.project
        single = (
            len(project.palette) == 1 and not project.background_pen and not project.colour_pens
        )
        cached_drawing = str(drawing) if drawing is not None and single else None
        worker.cancel.clear()
        worker.job = job
        job.worker = worker
        job.state = "running"
        job.started = time.monotonic()
        worker.tasks.put(
            JobRequest(
                job.id,
                job.node_id,
                job.project,
                job.draft,
                job.keys,
                str(work),
                self.use_vpype and not job.draft,
                cached_drawing,
            )
        )

    def _spawn(self) -> _Worker:
        """Start a worker process."""
        tasks: Queue[Any] = self._ctx.Queue()
        results: Queue[Any] = self._ctx.Queue()
        cancel = self._ctx.Event()
        process = self._ctx.Process(
            target=_worker_main,
            args=(tasks, results, cancel, self._runner),
            name="penpath-worker",
            daemon=True,
        )
        process.start()
        worker = _Worker(process, tasks, results, cancel)
        self._workers.append(worker)
        return worker

    def _collect(self) -> None:
        """Handle every message the workers sent."""
        with self._lock:
            workers = list(self._workers)
        for worker in workers:
            while True:
                try:
                    message = worker.results.get_nowait()
                except (queue_module.Empty, OSError, ValueError, EOFError):
                    break
                self._handle(message)
        self._check_dead()

    def _handle(self, message: tuple[Any, ...]) -> None:
        """Turn one worker message into job state and an event."""
        kind, job_id = message[0], message[1]
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.state != "running":
                return
            if kind == "progress":
                event = JobEvent(job.id, job.node_id, job.draft, "progress", message[2])
            else:
                event = self._finish(job, kind, message)
        self._emit(event)

    def _finish(self, job: _Job, kind: str, message: tuple[Any, ...]) -> JobEvent:
        """Store a finished job's files (``done``) or record why it stopped."""
        self._release(job)
        work = self._work_root / f"job{job.id}"
        if kind == "done" and job.cancel_at is None:
            try:
                output = self._store(job, message[2])
            except (OSError, CacheError, KeyError) as e:
                status: JobStatus = "failed"
                reason = f"could not store the result: {e}"
                output = None
            else:
                status, reason = "ready", ""
        elif kind == "failed":
            status, reason, output = "failed", message[2], None
        else:
            status, reason, output = "cancelled", job.reason or "cancelled", None
        shutil.rmtree(work, ignore_errors=True)
        job.state = "done"
        return JobEvent(job.id, job.node_id, job.draft, status, reason, output)

    def _store(self, job: _Job, files: dict[str, str]) -> JobOutput:
        """Move a job's files into the cache (rename: never half a file)."""
        seconds = time.monotonic() - job.started if job.started else None
        return _store_files(self.cache, job.keys, job.node_id, job.draft, files, seconds=seconds)

    def _release(self, job: _Job) -> None:
        """Free the job's worker."""
        if job.worker is not None:
            job.worker.job = None
            job.worker = None

    def _check_dead(self) -> None:
        """Fail the job of a worker that died (killed, out of memory); a new one starts later."""
        with self._lock:
            dead = [w for w in self._workers if not w.process.is_alive()]
            events = []
            for worker in dead:
                self._workers.remove(worker)
                job = worker.job
                if job is not None and job.state == "running":
                    if job.cancel_at is not None:
                        message: tuple[Any, ...] = ("cancelled", job.id)
                    else:
                        code = worker.process.exitcode
                        message = ("failed", job.id, f"the worker stopped (exit code {code})")
                    events.append(self._finish(job, message[0], message))
        for event in events:
            self._emit(event)

    def _enforce(self) -> None:
        """Kill workers whose cancelled job did not stop in time."""
        now = time.monotonic()
        with self._lock:
            for job in self._jobs.values():
                if (
                    job.state == "running"
                    and job.cancel_at is not None
                    and now >= job.cancel_at
                    and job.worker is not None
                    and job.worker.process.is_alive()
                ):
                    job.reason = "cancelled (worker stopped)"
                    job.worker.process.kill()
                    job.cancel_at = now + 3600  # kill once; the dead check finishes it
        self._check_dead()

    def _cancel_where(self, match: Callable[[_Job], bool]) -> list[int]:
        """Cancel the jobs that match."""
        events = []
        cancelled = []
        with self._lock:
            for job in self._jobs.values():
                if job.state == "done" or not match(job):
                    continue
                cancelled.append(job.id)
                if job.state == "queued":
                    job.state = "done"
                    events.append(
                        JobEvent(job.id, job.node_id, job.draft, "cancelled", "cancelled")
                    )
                elif job.cancel_at is None and job.worker is not None:
                    job.worker.cancel.set()
                    job.cancel_at = time.monotonic() + self.kill_after
        for event in events:
            self._emit(event)
        self._wake.set()
        return cancelled

    # -- helpers -------------------------------------------------------------------

    def _keys(self, project: Project, draft: bool) -> StageKeys:
        """Stage keys of a project as this queue runs it."""
        return queue_keys(project, draft=draft, use_vpype=self.use_vpype)

    def _cached(self, keys: StageKeys, node_id: str) -> JobOutput | None:
        """Return the cached results, marked used by ``node_id``; ``None`` if any is missing."""
        if keys.svg not in self.cache or _preview_key(keys) not in self.cache:
            return None
        svg = self.cache.get(keys.svg, node=node_id)
        preview = self.cache.get(_preview_key(keys), node=node_id)
        if svg is None or preview is None:
            return None
        return JobOutput(svg, preview, self.cache.path(keys.drawing))

    def _emit(self, event: JobEvent) -> None:
        """Deliver an event to the listener, or keep it for :meth:`poll`."""
        if self._listener is not None:
            self._listener(event)
        else:
            self._events.put(event)


def queue_keys(project: Project, *, draft: bool, use_vpype: bool = True) -> StageKeys:
    """Stage keys of a project as a :class:`JobQueue` with ``use_vpype`` runs it (draft or full)."""
    return stage_keys(
        project,
        max_resolution_px=DRAFT_RESOLUTION_PX if draft else None,
        draft=draft,
        use_vpype=use_vpype and not draft,
    )


def _store_files(
    cache: StageCache,
    keys: StageKeys,
    node_id: str,
    draft: bool,
    files: dict[str, str],
    *,
    seconds: float | None = None,
) -> JobOutput:
    """Move a job's files into the cache (rename: never half a file); ``seconds`` = job time."""
    drawing = None
    if "drawing" in files:
        drawing = cache.put(
            "drawing",
            keys.drawing,
            Path(files["drawing"]),
            suffix=".npz",
            node=node_id,
            draft=draft,
        )
    svg = cache.put(
        "svg",
        keys.svg,
        Path(files["svg"]),
        suffix=".svg",
        node=node_id,
        draft=draft,
        seconds=seconds,
    )
    preview = cache.put(
        "svg", _preview_key(keys), Path(files["preview"]), suffix=".png", node=node_id, draft=draft
    )
    return JobOutput(svg, preview, drawing or cache.path(keys.drawing))


def _preview_key(keys: StageKeys) -> str:
    """Cache key of the preview PNG of an SVG."""
    return f"{keys.svg}-preview"


def apply_event(session: Session, event: JobEvent) -> None:
    """Record a job event on its node: status and reason (call on the session's thread).

    Full runs set the node's status (``queued``, ``running``, ``ready``,
    ``failed``, ``cancelled``) and reason; drafts and progress leave the node
    as it is. Events of deleted nodes are ignored.
    """
    if event.draft or event.status == "progress":
        return
    try:
        node = session.node(event.node_id)
    except SessionError:
        return
    if node.project is None:
        return
    session.set_status(node.id, event.status)
    node.reason = event.message if event.status in ("failed", "cancelled") else None


__all__ = [
    "DEFAULT_JOB_RESERVE_BYTES",
    "DEFAULT_KILL_AFTER",
    "DEFAULT_MIN_FREE_BYTES",
    "DRAFT_RESOLUTION_PX",
    "PREVIEW_PX_PER_MM",
    "Focus",
    "JobEvent",
    "JobOutput",
    "JobQueue",
    "JobRequest",
    "JobStatus",
    "Runner",
    "apply_event",
    "available_memory",
    "big_models",
    "compute_now",
    "default_workers",
    "drawing_bytes",
    "drawing_from_bytes",
    "queue_keys",
    "render_job",
]
