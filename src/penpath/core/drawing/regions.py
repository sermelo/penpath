"""Split strokes by a subject mask, for drawing the background sparser (#255)."""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray
from shapely.geometry import LineString

_STEP_PX = 0.5
"""Sampling step along a stroke, in working-image pixels."""


def split_by_mask(
    lines: list[LineString], subject: NDArray[np.bool_], keep_subject: bool
) -> list[LineString]:
    """Keep the parts of ``lines`` inside (or outside) the subject.

    Each stroke is sampled every half pixel and cut where it crosses the mask
    edge, so a stroke running from the subject into the background becomes
    one piece per side.

    Parameters
    ----------
    lines : list[LineString]
        Strokes in working-image pixel coordinates.
    subject : numpy.ndarray
        Boolean mask, True on the subject, the working image's size.
    keep_subject : bool
        Keep the parts on the subject (True) or on the background (False).

    Returns
    -------
    list[LineString]
        The kept pieces, each at least two points long.
    """
    height, width = subject.shape
    kept: list[LineString] = []
    for line in lines:
        points = np.asarray(line.segmentize(_STEP_PX).coords, dtype=np.float64)
        cols = np.clip(np.rint(points[:, 0]).astype(np.intp), 0, width - 1)
        rows = np.clip(np.rint(points[:, 1]).astype(np.intp), 0, height - 1)
        inside = subject[rows, cols] == keep_subject
        if inside.all():
            kept.append(line)
            continue
        edges = np.flatnonzero(np.diff(inside.astype(np.int8))) + 1
        kept.extend(
            LineString(points[run])
            for run in np.split(np.arange(len(points)), edges)
            if inside[run[0]] and len(run) > 1
        )
    return kept


__all__ = ["split_by_mask"]
