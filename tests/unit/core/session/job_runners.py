"""Job functions for the job queue tests; a ``spawn`` worker imports them by name."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from penpath.core.cancel import Cancelled
from penpath.core.session.jobs import JobRequest


def _files(request: JobRequest) -> dict[str, str]:
    """Write a tiny SVG and preview into the work folder."""
    work = Path(request.work_dir)
    (work / "result.svg").write_text(f"<svg><!-- {request.node_id} --></svg>", encoding="utf-8")
    (work / "preview.png").write_bytes(b"png " + request.node_id.encode())
    return {"svg": str(work / "result.svg"), "preview": str(work / "preview.png")}


def quick(request: JobRequest, reporter: Any) -> dict[str, str]:
    """Report one stage, wait a moment, write fake results."""
    reporter.start("Drawing")
    time.sleep(float(request.project.pfm.model_dump().get("seed", 0)) / 1000)
    return _files(request)


def polite(request: JobRequest, reporter: Any) -> dict[str, str]:
    """Run until cancelled, polling the reporter (seed = seconds before finishing anyway)."""
    reporter.start("Drawing")
    end = time.monotonic() + float(request.project.pfm.model_dump().get("seed", 30))
    while time.monotonic() < end:
        if reporter.cancelled():
            raise Cancelled
        time.sleep(0.02)
    return _files(request)


def stuck(request: JobRequest, reporter: Any) -> dict[str, str]:
    """Ignore cancel (a model call that never checks), half-write a file first."""
    (Path(request.work_dir) / "result.svg").write_text("<svg", encoding="utf-8")
    reporter.start("Drawing")
    time.sleep(60)
    return _files(request)


def broken(request: JobRequest, reporter: Any) -> dict[str, str]:
    """Fail like a bad setting would."""
    raise ValueError(f"no good: {request.node_id}")
