"""Export a node's results as files, and the plot numbers shown for a drawing (#345).

Export is an action, not a step: it reads a node's finished drawing (the
SVG the job queue made) and writes any of

- ``NAME.svg``: that drawing,
- ``NAME.gcode``: G-code for a machine profile chosen at export time,
- ``NAME.yaml``: the node's project, with the ``penpath convert`` command that
  reproduces it.

:func:`plot_numbers` gives what the GUI shows under a drawing: ink length,
pen lifts, pens and, with a machine profile, the estimated plot time and
whether the drawing had to be moved or shrunk to fit the bed. No Qt here.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, cast

from penpath.core.gcode_api import GcodeResult, gcode
from penpath.core.output.gcode import GcodeError
from penpath.core.profiles import ProfileError
from penpath.core.session.store import export_project
from penpath.core.session.tree import Session, SessionError
from penpath.core.simulation import LayerMetrics, compute_machine_cost, insert_pen_up_moves
from penpath.core.svg_parse import parse_svg_layers, parse_svg_strokes

ExportFormat = Literal["svg", "gcode", "project"]
EXPORT_FORMATS: tuple[ExportFormat, ...] = ("svg", "gcode", "project")
SUFFIXES: dict[ExportFormat, str] = {"svg": ".svg", "gcode": ".gcode", "project": ".yaml"}
_SVG_ONLY: tuple[ExportFormat, ...] = ("svg",)
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


class ExportError(SessionError):
    """An export that cannot be done (no drawing, a file in the way, a bad profile)."""


@dataclass(frozen=True)
class PlotNumbers:
    """What plotting a drawing takes.

    Attributes
    ----------
    ink_mm : float
        Drawn (pen-down) length.
    travel_mm : float
        Pen-up travel between strokes.
    lifts : int
        Pen lifts.
    strokes : int
        Pen-down strokes.
    pens : tuple[str, ...]
        Pen layers that draw something, in plot order.
    seconds : float | None
        Estimated plot time with ``profile``; ``None`` without one.
    profile : str | None
        Machine profile the time and warnings are for.
    warnings : tuple[str, ...]
        The page moved onto the bed, or the drawing shrunk to fit it.
    """

    ink_mm: float
    travel_mm: float
    lifts: int
    strokes: int
    pens: tuple[str, ...]
    seconds: float | None = None
    profile: str | None = None
    warnings: tuple[str, ...] = ()

    def text(self) -> str:
        """One line for a status bar: ``ink 12.3 m · 1 h 05 min · 230 lifts · 2 pens``."""
        parts = [f"ink {format_length(self.ink_mm)}"]
        if self.seconds is not None:
            parts.append(f"{format_duration(self.seconds)} on {self.profile}")
        lifts = f"{self.lifts} lift{'s' if self.lifts != 1 else ''}"
        pens = f"{len(self.pens)} pen{'s' if len(self.pens) != 1 else ''}"
        parts.extend((lifts, pens))
        return " · ".join(parts)


@dataclass
class ExportResult:
    """What an export wrote.

    Attributes
    ----------
    files : list[Path]
        Written files, in the order of :data:`EXPORT_FORMATS`.
    command : str | None
        ``penpath convert`` command that reproduces the project file, if one was written.
    numbers : PlotNumbers | None
        Numbers of the G-code, if one was written.
    """

    files: list[Path] = field(default_factory=list)
    command: str | None = None
    numbers: PlotNumbers | None = None


def format_length(mm: float) -> str:
    """``850 mm``, ``12.3 m``."""
    return f"{mm / 1000:.1f} m" if mm >= 1000 else f"{mm:.0f} mm"


def format_duration(seconds: float) -> str:
    """``45 s``, ``12 min``, ``1 h 05 min``."""
    if seconds < 60:
        return f"{seconds:.0f} s"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60:02d} min"


def file_stem(label: str, fallback: str = "drawing") -> str:
    """Return a file name (no suffix) from a node label: safe on Windows, macOS and Linux."""
    stem = _UNSAFE.sub("_", label).strip(" ._")
    return stem[:80] or fallback


def fit_warnings(result: GcodeResult) -> tuple[str, ...]:
    """Say whether the page was moved onto the bed or the drawing shrunk to fit it."""
    out = []
    if result.shifted:
        x, y = result.placement.origin_mm
        out.append(
            f"the page was outside the {result.profile_name} bed: moved to {x:.1f}, {y:.1f} mm"
        )
    fit = result.fit_result
    if fit is not None and fit.changed:
        past = max(fit.overshoot_mm)
        if fit.scale < 1:
            out.append(
                f"the drawing is {past:.1f} mm past the {result.profile_name} bed: "
                f"shrunk to {fit.scale * 100:.0f} %"
            )
        else:
            out.append(f"the drawing is {past:.1f} mm past the {result.profile_name} bed: moved")
    return tuple(out)


def _pens(svg: Path) -> tuple[str, ...]:
    return tuple(
        layer.pen for layer in parse_svg_layers(svg) if any(len(p) >= 2 for p in layer.polylines)
    )


def _gcode(svg: Path, profile: str, profiles_path: Path | None, output: Path | None) -> GcodeResult:
    try:
        return gcode(svg, profile=profile, output=output, profiles_path=profiles_path)
    except (GcodeError, ProfileError) as e:
        raise ExportError(str(e)) from e


def _numbers_of(result: GcodeResult, pens: tuple[str, ...]) -> PlotNumbers:
    total = result.machine_cost
    return PlotNumbers(
        ink_mm=float(total["drawing_length_mm"]),
        travel_mm=float(total["pen_up_travel_mm"]),
        lifts=int(total["num_lifts"]),
        strokes=int(total["num_strokes"]),
        pens=pens,
        seconds=result.estimated_seconds,
        profile=result.profile_name,
        warnings=fit_warnings(result),
    )


def plot_numbers(
    svg: str | Path, *, profile: str | None = None, profiles_path: str | Path | None = None
) -> PlotNumbers:
    """Return a drawing's plot numbers; with a machine profile, its time and bed warnings.

    With a profile the numbers are those of the G-code (the page placed and
    fitted as ``penpath gcode`` would), so they match an export.

    Raises
    ------
    ExportError
        If the SVG cannot be read or the profile is unknown or invalid.
    """
    svg = Path(svg)
    try:
        pens = _pens(svg)
    except (OSError, ValueError) as e:
        raise ExportError(f"cannot read {svg.name}: {e}") from e
    if profile:
        path = Path(profiles_path) if profiles_path is not None else None
        return _numbers_of(_gcode(svg, profile, path, None), pens)
    total = cast(
        LayerMetrics, compute_machine_cost(insert_pen_up_moves(parse_svg_strokes(svg)))["total"]
    )
    return PlotNumbers(
        ink_mm=float(total["drawing_length_mm"]),
        travel_mm=float(total["pen_up_travel_mm"]),
        lifts=int(total["num_lifts"]),
        strokes=int(total["num_strokes"]),
        pens=pens,
    )


def export_paths(folder: str | Path, name: str, formats: Collection[ExportFormat]) -> list[Path]:
    """Return the files an export of ``formats`` would write, in :data:`EXPORT_FORMATS` order."""
    folder = Path(folder)
    return [folder / f"{name}{SUFFIXES[f]}" for f in EXPORT_FORMATS if f in formats]


def export_node(
    session: Session,
    node_id: str,
    svg: str | Path,
    folder: str | Path,
    *,
    name: str | None = None,
    formats: Collection[ExportFormat] = _SVG_ONLY,
    profile: str | None = None,
    profiles_path: str | Path | None = None,
    overwrite: bool = False,
) -> ExportResult:
    """Write a node's drawing (and G-code, project YAML) into ``folder``.

    Parameters
    ----------
    session : Session
        The session holding the node.
    node_id : str
        The node exported.
    svg : str | Path
        The node's finished (full, not draft) drawing.
    folder : str | Path
        Where the files go (made if missing).
    name : str | None, optional
        File name without suffix; default from the node's label.
    formats : Collection[ExportFormat], optional
        Any of ``svg``, ``gcode``, ``project``.
    profile : str | None, optional
        Machine profile for ``gcode`` (required with it).
    profiles_path : str | Path | None, optional
        User profiles file; default the platform's.
    overwrite : bool, optional
        Replace existing files; otherwise an existing one is an error and
        nothing is written.

    Raises
    ------
    ExportError
        Nothing to export, an unknown format, G-code without a profile, a file
        in the way, or G-code that cannot be made (nothing is left half-written:
        the G-code is made before any file is written).
    """
    unknown = set(formats) - set(EXPORT_FORMATS)
    if unknown:
        raise ExportError(f"unknown export format: {', '.join(sorted(unknown))}")
    if not formats:
        raise ExportError("choose at least one format")
    node = session.node(node_id)
    if node.project is None:
        raise ExportError(f"{node.label or node.id}: {node.problem}")
    svg = Path(svg)
    if not svg.is_file():
        raise ExportError(f"{node.label or node.id} has no finished drawing yet")
    if "gcode" in formats and not profile:
        raise ExportError("G-code needs a machine profile")
    folder = Path(folder)
    name = file_stem(name or node.label or node.id)
    chosen = [f for f in EXPORT_FORMATS if f in formats]
    paths = dict(zip(chosen, export_paths(folder, name, chosen), strict=True))
    in_the_way = [p.name for p in paths.values() if p.exists()]
    if in_the_way and not overwrite:
        raise ExportError(f"already in {folder}: {', '.join(in_the_way)}")
    result = None
    if "gcode" in formats:
        assert profile is not None
        path = Path(profiles_path) if profiles_path is not None else None
        result = _gcode(svg, profile, path, None)  # check before writing anything
    folder.mkdir(parents=True, exist_ok=True)
    out = ExportResult()
    if "svg" in paths:
        if svg.resolve() != paths["svg"].resolve():
            shutil.copyfile(svg, paths["svg"])
        out.files.append(paths["svg"])
    if result is not None:
        paths["gcode"].write_text(result.text, encoding="utf-8", newline="\n")
        out.files.append(paths["gcode"])
        out.numbers = _numbers_of(result, _pens(svg))
    if "project" in paths:
        command = export_project(session, node_id, paths["project"], svg=folder / f"{name}.svg")
        out.files.append(paths["project"])
        out.command = command
    return out


__all__ = [
    "EXPORT_FORMATS",
    "ExportError",
    "ExportFormat",
    "ExportResult",
    "PlotNumbers",
    "export_node",
    "export_paths",
    "file_stem",
    "fit_warnings",
    "format_duration",
    "format_length",
    "plot_numbers",
]
