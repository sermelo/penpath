"""Score a pen plot against its source image.

This is the library implementation behind ``penpath evaluate``: it parses an
SVG or an in-memory :class:`~penpath.core.convert.Drawing`, simulates the plot,
computes the likeness and machine-cost scores, and returns an
:class:`EvaluationResult` whose ``to_dict()``/``to_json()`` match the CLI's
``--json`` payload.
"""

from __future__ import annotations

import json
import math
import sys
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from PIL import Image, UnidentifiedImageError

from penpath.core.convert import Drawing
from penpath.core.likeness import (
    compute_edge_likeness,
    compute_likeness,
    compute_masked_likeness,
    compute_tone_likeness,
)
from penpath.core.simulation import (
    MAX_RENDER_MEGAPIXELS,
    CoverageResult,
    LayerMetrics,
    MachineCostResult,
    PenStroke,
    check_render_budget,
    compute_layer_coverage,
    compute_machine_cost,
    render_size_px,
    simulate_plot,
)
from penpath.core.svg_parse import (
    get_image_placement,
    get_layer_pen_names,
    get_svg_paper_size,
    parse_svg_strokes,
)

DEFAULT_DPI = 96.0
DEFAULT_PX_PER_MM = DEFAULT_DPI / 25.4
FALLBACK_PAPER_MM = (210.0, 297.0)
MM_PER_INCH = 25.4
TONE_MIN_PEN_PX = 4.0
"""Thinnest pen width, in pixels, of the simulation the tone score uses.

The simulation rounds each line to whole pixels, so at 96 DPI a 0.4 mm line
(1.5 px) is drawn 2 px wide and the page looks a third darker than it plots.
"""


class EvaluationError(ValueError):
    """Raised when an image or drawing cannot be evaluated.

    The message is written verbatim by the CLI as a ``click.ClickException``.
    """


class PaperColorError(EvaluationError):
    """Raised when the requested paper colour cannot be parsed."""


class RenderBudgetError(EvaluationError):
    """Raised when the requested simulation exceeds the pixel budget."""


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    """Scores and machine cost for one evaluated plot.

    Attributes
    ----------
    likeness : float
        Greyscale SSIM over the whole placed image.
    masked_likeness : float
        Mean SSIM over the source image's ink pixels.
    edge_likeness : float
        SSIM of the two Sobel edge maps.
    tone_likeness : float
        ``1 - mean |plot - original|`` of the grey values after a 2 mm blur:
        whether each area is as dark as in the original. Simulated at a
        resolution where the thinnest pen is at least
        :data:`TONE_MIN_PEN_PX` wide, so line widths are not rounded up.
    machine_cost : MachineCostResult
        Per-layer and total cost, with ``ink_coverage_pct`` and ``pen`` added.
    coverage : CoverageResult
        Per-layer and union ink coverage used to build those cost fields.
    """

    likeness: float
    masked_likeness: float
    edge_likeness: float
    tone_likeness: float
    machine_cost: MachineCostResult
    coverage: CoverageResult

    def to_dict(self) -> dict[str, object]:
        """Return the CLI's ``--json`` payload, without the coverage summary."""
        return {
            "likeness": self.likeness,
            "masked_likeness": self.masked_likeness,
            "edge_likeness": self.edge_likeness,
            "tone_likeness": self.tone_likeness,
            "machine_cost": self.machine_cost,
        }

    def to_json(self) -> str:
        """Return :meth:`to_dict` as two-space-indented JSON."""
        return json.dumps(self.to_dict(), indent=2)


def _resolve_px_per_mm(dpi: float | None, px_per_mm: float | None) -> float:
    """Resolve the two resolution inputs to one pixels-per-millimetre value."""
    if dpi is not None and px_per_mm is not None:
        raise EvaluationError("--dpi and --px-per-mm are mutually exclusive; pass only one.")
    for value, flag in ((dpi, "--dpi"), (px_per_mm, "--px-per-mm")):
        if value is not None and (not math.isfinite(value) or value <= 0):
            raise EvaluationError(f"{flag} must be a finite number greater than zero")
    if dpi is not None:
        return dpi / MM_PER_INCH
    if px_per_mm is not None:
        return px_per_mm
    return DEFAULT_PX_PER_MM


def _tone_px_per_mm(
    strokes: list[PenStroke], width_mm: float, height_mm: float, px_per_mm: float
) -> float:
    """Resolution at which the thinnest pen is at least TONE_MIN_PEN_PX wide.

    Never below ``px_per_mm`` and never above the render budget.
    """
    widths = [stroke.width_mm for stroke in strokes if not stroke.pen_up]
    if not widths:
        return px_per_mm
    wanted = max(px_per_mm, TONE_MIN_PEN_PX / min(widths))
    budget = math.sqrt(MAX_RENDER_MEGAPIXELS * 1_000_000 / max(width_mm * height_mm, 1e-9))
    return max(px_per_mm, min(wanted, budget * 0.99))


def _load_image(image: str | Path) -> tuple[Image.Image, tuple[int, int]]:
    """Load the source image in RGB and return it with its original pixel size."""
    try:
        with Image.open(image) as opened:
            return opened.convert("RGB"), opened.size
    except (UnidentifiedImageError, OSError) as exc:
        raise EvaluationError(f"Could not read image: {exc}") from exc


def _evaluate_svg(
    image: Path,
    svg_path: Path,
    *,
    px_per_mm: float,
    force: bool,
    paper_color: str,
    layer: str | None,
    coverage_warn_pct: float,
) -> EvaluationResult:
    """Evaluate one SVG against a source image at a resolved resolution."""
    original, original_size = _load_image(image)

    try:
        strokes = parse_svg_strokes(svg_path, layer=layer, include_pen_up=True)
    except (ET.ParseError, OSError, ValueError) as exc:
        raise EvaluationError(f"Could not parse SVG: {exc}") from exc
    if not strokes:
        raise EvaluationError("No pen strokes found in SVG")

    try:
        pen_names = get_layer_pen_names(svg_path)
    except (ET.ParseError, OSError, ValueError) as exc:
        raise EvaluationError(f"Could not parse SVG pen names: {exc}") from exc

    try:
        placement = get_image_placement(svg_path, original_size)
    except (ET.ParseError, OSError, ValueError) as exc:
        raise EvaluationError(f"Could not read image placement: {exc}") from exc
    try:
        paper_size = get_svg_paper_size(svg_path)
    except (ET.ParseError, OSError, ValueError) as exc:
        raise EvaluationError(f"Could not parse SVG: {exc}") from exc
    width_mm, height_mm = paper_size or FALLBACK_PAPER_MM

    if not force:
        width_px, height_px = render_size_px(width_mm, height_mm, px_per_mm)
        try:
            check_render_budget(width_px, height_px)
        except ValueError as exc:
            raise RenderBudgetError(str(exc)) from exc

    try:
        simulated = simulate_plot(
            strokes,
            paper_width_mm=width_mm,
            paper_height_mm=height_mm,
            paper_color=paper_color,
            dpi_px_per_mm=px_per_mm,
        )
    except ValueError as exc:
        raise PaperColorError(str(exc)) from exc

    placement_rect = (placement.x, placement.y, placement.width, placement.height)
    likeness = compute_likeness(simulated, original, placement_rect, dpi_px_per_mm=px_per_mm)
    masked_likeness = compute_masked_likeness(
        simulated, original, placement_rect, dpi_px_per_mm=px_per_mm
    )
    edge_likeness = compute_edge_likeness(
        simulated, original, placement_rect, dpi_px_per_mm=px_per_mm
    )
    tone_px = _tone_px_per_mm(strokes, width_mm, height_mm, px_per_mm)
    tone_simulated = simulated
    if tone_px > px_per_mm:
        tone_simulated = simulate_plot(
            strokes,
            paper_width_mm=width_mm,
            paper_height_mm=height_mm,
            paper_color=paper_color,
            dpi_px_per_mm=tone_px,
        )
    tone_likeness = compute_tone_likeness(
        tone_simulated, original, placement_rect, dpi_px_per_mm=tone_px
    )
    del tone_simulated
    cost = compute_machine_cost(strokes)
    coverage = compute_layer_coverage(strokes, width_mm, height_mm, dpi_px_per_mm=px_per_mm)

    per_layer_cost = cast(dict[str, LayerMetrics], cost["per_layer"])
    for layer_key, metrics in per_layer_cost.items():
        metrics["ink_coverage_pct"] = coverage.per_layer.get(layer_key, 0.0)
        cast(dict[str, object], metrics)["pen"] = pen_names.get(layer_key, layer_key)
    total_cost = cast(LayerMetrics, cost["total"])
    total_cost["ink_coverage_pct"] = coverage.total

    if coverage_warn_pct > 0:
        for layer_key, percentage in coverage.per_layer.items():
            if percentage > coverage_warn_pct:
                sys.stderr.write(
                    f"Warning: layer {layer_key} covers {percentage:.1f}% of the page "
                    f"(above --coverage-warn {coverage_warn_pct:g}%). "
                    "Check --background-threshold / --saturation: pale areas may be "
                    "filling the page.\n"
                )

    return EvaluationResult(
        likeness=likeness,
        masked_likeness=masked_likeness,
        edge_likeness=edge_likeness,
        tone_likeness=tone_likeness,
        machine_cost=cost,
        coverage=coverage,
    )


def evaluate(
    image: str | Path,
    drawing_or_svg: Drawing | str | Path,
    *,
    dpi: float | None = None,
    px_per_mm: float | None = None,
    force: bool = False,
    paper_color: str = "#FFFFFF",
    layer: str | None = None,
    coverage_warn_pct: float = 50.0,
) -> EvaluationResult:
    """Evaluate a drawing or SVG against the original image.

    The SVG is simulated at the chosen resolution, cropped to the recorded image
    placement and scored with greyscale SSIM over the whole page, greyscale SSIM
    over the source image's ink only, Sobel edge SSIM, and a tone score (grey
    difference after a 2 mm blur). Machine cost, ink
    coverage and each layer's pen name are attached to ``machine_cost``; a layer
    above ``coverage_warn_pct`` writes one warning to stderr.

    Parameters
    ----------
    image : str | Path
        Path to the original source image.
    drawing_or_svg : Drawing | str | Path
        An in-memory drawing or a path to its saved SVG. A ``Drawing`` is
        exported without vpype to a temporary SVG, so no file is left behind.
    dpi : float | None, optional
        Real dots per inch, converted with ``/25.4``. Mutually exclusive with
        ``px_per_mm``.
    px_per_mm : float | None, optional
        Pixels per millimetre shared by the simulation, likeness and coverage.
        Mutually exclusive with ``dpi``. Defaults to 96 DPI.
    force : bool, optional
        Evaluate even when the simulation exceeds the 40 MP budget. Defaults to
        False.
    paper_color : str, optional
        Simulated paper colour as a hex or CSS colour. Defaults to ``#FFFFFF``.
    layer : str | None, optional
        Only evaluate this pen layer (label or id). Default: all layers.
    coverage_warn_pct : float, optional
        Warn on stderr above this per-layer coverage percentage; ``0`` disables
        the warning. Defaults to 50.0.

    Returns
    -------
    EvaluationResult
        The four scores, machine cost with coverage and pen names, and the
        coverage summary. Use ``to_dict()`` or ``to_json()`` for the CLI shape.

    Raises
    ------
    EvaluationError
        If the image or SVG cannot be read, has no strokes, or the resolution
        flags conflict.
    PaperColorError
        If ``paper_color`` is not a recognised colour.
    RenderBudgetError
        If the raster exceeds the 40 MP budget and ``force`` is False.
    """
    px = _resolve_px_per_mm(dpi, px_per_mm)
    image_path = Path(image)
    if isinstance(drawing_or_svg, Drawing):
        with tempfile.TemporaryDirectory(prefix="penpath-evaluate-") as temporary:
            svg_path = Path(temporary) / "drawing.svg"
            drawing_or_svg.to_svg(svg_path, use_vpype=False)
            if not svg_path.exists():
                raise EvaluationError("No pen strokes found in SVG")
            return _evaluate_svg(
                image_path,
                svg_path,
                px_per_mm=px,
                force=force,
                paper_color=paper_color,
                layer=layer,
                coverage_warn_pct=coverage_warn_pct,
            )
    return _evaluate_svg(
        image_path,
        Path(drawing_or_svg),
        px_per_mm=px,
        force=force,
        paper_color=paper_color,
        layer=layer,
        coverage_warn_pct=coverage_warn_pct,
    )


__all__ = [
    "DEFAULT_DPI",
    "DEFAULT_PX_PER_MM",
    "TONE_MIN_PEN_PX",
    "EvaluationError",
    "EvaluationResult",
    "PaperColorError",
    "RenderBudgetError",
    "evaluate",
]
