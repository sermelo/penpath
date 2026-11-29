"""``penpath evaluate`` - score likeness and machine cost of a pen plot."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import click
from rich.console import Console
from rich.table import Table

from penpath.cli.commands._resolution import resolve_px_per_mm
from penpath.core.evaluate import (
    DEFAULT_DPI,
    DEFAULT_PX_PER_MM,
    EvaluationError,
    PaperColorError,
    RenderBudgetError,
    evaluate,
)
from penpath.core.simulation import LayerMetrics, MachineCostResult

console = Console(stderr=True)


def _pen_name(metrics: LayerMetrics, layer: str) -> str:
    """Return the pen name added to a per-layer machine-cost row."""
    return cast(str, cast(dict[str, object], metrics).get("pen", layer))


def _cost_table(cost: MachineCostResult) -> Table:
    """Build the human-readable machine cost table."""
    table = Table(title="Machine Cost", show_header=True, header_style="bold", padding=(0, 0))
    table.add_column("Layer", style="cyan")
    table.add_column("Pen", style="cyan", overflow="fold")
    table.add_column("Draw mm", justify="right")
    table.add_column("Travel mm", justify="right")
    table.add_column("Lifts", justify="right")
    table.add_column("Short", justify="right")
    table.add_column("Strokes", justify="right")
    table.add_column("Ink %", justify="right")

    per_layer = cast(dict[str, LayerMetrics], cost["per_layer"])
    for layer, metrics in per_layer.items():
        table.add_row(
            layer,
            _pen_name(metrics, layer),
            f"{metrics['drawing_length_mm']:.2f}",
            f"{metrics['pen_up_travel_mm']:.2f}",
            str(metrics["num_lifts"]),
            str(metrics["num_short_segments"]),
            str(metrics["num_strokes"]),
            f"{metrics['ink_coverage_pct']:.1f}",
        )

    total = cast(LayerMetrics, cost["total"])
    table.add_row(
        "TOTAL",
        "",
        f"{total['drawing_length_mm']:.2f}",
        f"{total['pen_up_travel_mm']:.2f}",
        str(total["num_lifts"]),
        str(total["num_short_segments"]),
        str(total["num_strokes"]),
        f"{total['ink_coverage_pct']:.1f}",
        style="bold",
    )
    return table


@click.command(name="evaluate")
@click.argument("image", type=click.Path(exists=True, path_type=Path))
@click.argument("drawing_svg", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--json",
    "as_json",
    is_flag=True,
    help="Print only JSON on stdout (for scripts and agents).",
)
@click.option(
    "--dpi",
    "dpi",
    type=float,
    default=None,
    help="Resolution in dots per inch (converted with /25.4). "
    f"Default: {DEFAULT_DPI:g} DPI ({DEFAULT_PX_PER_MM:g} px/mm).",
)
@click.option(
    "--px-per-mm",
    "px_per_mm_option",
    type=float,
    default=None,
    help="Resolution in pixels per millimetre (shared by simulation and likeness). "
    f"Default: {DEFAULT_PX_PER_MM:g}. Mutually exclusive with --dpi.",
)
@click.option(
    "--force",
    is_flag=True,
    help="Evaluate even if the simulation exceeds 40 MP (bypasses only the pixel budget).",
)
@click.option(
    "--paper-color",
    default="#FFFFFF",
    show_default=True,
    help="Paper background colour (hex or named CSS colour).",
)
@click.option(
    "--layer",
    "layer_label",
    default=None,
    help="Only evaluate this pen layer (layer label or id). Default: all layers.",
)
@click.option(
    "--coverage-warn",
    "coverage_warn_pct",
    type=click.FloatRange(min=0),
    default=50.0,
    show_default=True,
    metavar="PCT",
    help="Warn on stderr when a layer covers more than this percentage of the page "
    "(0 disables the warning; must be >= 0).",
)
def evaluate_cmd(
    image: Path,
    drawing_svg: Path,
    as_json: bool,
    dpi: float | None,
    px_per_mm_option: float | None,
    force: bool,
    paper_color: str,
    layer_label: str | None,
    coverage_warn_pct: float,
) -> None:
    """Evaluate DRAWING_SVG against the original IMAGE.

    ``--dpi`` is real dots per inch and ``--px-per-mm`` is pixels per
    millimetre; they are mutually exclusive, and the default is 96 DPI
    (96/25.4 px/mm). A simulation over 40 MP is refused before allocation
    unless ``--force`` is given. The SVG is simulated at the chosen resolution,
    cropped to the recorded image placement, and scored with greyscale SSIM over
    the whole page, greyscale SSIM over the source image's ink only, and edge
    SSIM. Whole-page greyscale SSIM misses pale ink on a near-blank page and
    rewards agreeing
    with mostly-white paper; ink-only SSIM averages the same SSIM map over the
    source ink pixels instead. Edge SSIM compares Sobel edge maps and penalises
    spurious structure. Tone compares the grey of both images after a 2 mm
    blur: SSIM ignores whether an area is as dark as the original, so a plot
    that leaves light tones blank can still score well there. Machine cost,
    ink coverage and the pen name from the SVG layer are reported per pen
    layer and in total; a layer covering most of
    the page warns on stderr. With --json, only a JSON object is written to
    stdout.
    """
    px_per_mm = resolve_px_per_mm(dpi, px_per_mm_option, DEFAULT_PX_PER_MM)
    try:
        result = evaluate(
            image,
            drawing_svg,
            px_per_mm=px_per_mm,
            force=force,
            paper_color=paper_color,
            layer=layer_label,
            coverage_warn_pct=coverage_warn_pct,
        )
    except PaperColorError as exc:
        raise click.BadParameter(str(exc), param_hint="--paper-color") from exc
    except RenderBudgetError as exc:
        raise click.ClickException(
            f"Render too large: {exc}. Lower --px-per-mm (or --dpi) or pass --force."
        ) from exc
    except EvaluationError as exc:
        raise click.ClickException(str(exc)) from exc

    if as_json:
        click.echo(result.to_json())
        return

    console.print(f"Evaluation: {drawing_svg.name} vs {image.name}")
    console.print()
    table = Table(title="Likeness", show_header=True, header_style="bold")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", justify="right")
    table.add_row("SSIM (whole page)", f"{result.likeness:.4f}")
    table.add_row("SSIM (ink only)", f"{result.masked_likeness:.4f}")
    table.add_row("Edge SSIM", f"{result.edge_likeness:.4f}")
    table.add_row("Tone", f"{result.tone_likeness:.4f}")
    console.print(table)
    console.print()
    console.print(_cost_table(result.machine_cost))


__all__ = ["evaluate_cmd"]
