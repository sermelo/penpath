"""Stop a running conversion cleanly.

A caller (the GUI's Cancel button, a job queue) asks for a stop through its
reporter's ``cancelled()`` method. The pipeline checks it at every stage
boundary, and the long loops inside (line generation, hatching, coverage
passes, tiled model runs, vpype) poll it through :func:`check_cancelled`, so
they need no reporter argument. A stop raises :class:`Cancelled`; no output
file is written after that.

The check function lives in a :class:`contextvars.ContextVar`, set by
:func:`cancel_scope` for the length of one conversion, so concurrent
conversions in different threads each see their own reporter.
"""

from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar

_CHECK: ContextVar[Callable[[], bool] | None] = ContextVar("penpath_cancel_check", default=None)


class Cancelled(Exception):  # ruff: ignore[exception-class-without-error-suffix]
    """The conversion was stopped because the reporter asked for it."""

    def __init__(self, message: str = "conversion cancelled") -> None:
        super().__init__(message)


def check_cancelled() -> None:
    """Raise :class:`Cancelled` if the current conversion has been cancelled.

    Cheap enough to call once per line or row in a long loop. Outside a
    :func:`cancel_scope` (a PFM called directly) it does nothing.

    Raises
    ------
    Cancelled
        The active reporter's ``cancelled()`` returned True.
    """
    check = _CHECK.get()
    if check is not None and check():
        raise Cancelled


def is_cancelled() -> bool:
    """Return whether the current conversion has been cancelled, without raising."""
    check = _CHECK.get()
    return check is not None and check()


def _reporter_check(reporter: object) -> Callable[[], bool] | None:
    """Return the reporter's ``cancelled`` method, or None if it has none.

    Reporters written before ``cancelled()`` was added to the protocol keep
    working: they simply can never cancel.
    """
    method = getattr(reporter, "cancelled", None)
    return method if callable(method) else None


@contextmanager
def cancel_scope(reporter: object) -> Generator[None]:
    """Make :func:`check_cancelled` poll ``reporter.cancelled()`` inside the block.

    A nested scope with a reporter that cannot cancel keeps the outer check.

    Parameters
    ----------
    reporter : object
        Reporter of the running conversion; ``None`` or one without
        ``cancelled()`` never cancels.
    """
    check = _reporter_check(reporter)
    if check is None:
        yield
        return
    token = _CHECK.set(check)
    try:
        yield
    finally:
        _CHECK.reset(token)


__all__ = ["Cancelled", "cancel_scope", "check_cancelled", "is_cancelled"]
