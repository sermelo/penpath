"""Text-only SVG command."""

from __future__ import annotations

from pathlib import Path

import click

from penpath.core.models import TextItem
from penpath.core.output.svg import write_penpath_svg
from penpath.core.resolve import ResolutionError, resolve_paper, resolve_pen
from penpath.core.text import place_text


@click.command("text")
@click.argument("string")
@click.option("-o", "--output", "output_path", type=click.Path(path_type=Path), default=None)
@click.option("--font", default="futural", show_default=True, help="Hershey single-stroke font")
@click.option("--size", "size_mm", type=click.FloatRange(min=0.1), default=12.0, show_default=True)
@click.option(
    "--at",
    default="center,middle",
    show_default=True,
    help="Anchor: horizontal,vertical (left|center|right,top|middle|bottom)",
)
@click.option("--position", default=None, metavar="X,Y", help="Anchor point in mm instead of --at")
@click.option("--paper", "paper_spec", default="a4", show_default=True)
@click.option("--margin", "margin_spec", default=None, help="Margin override in mm")
@click.option("--pen", "pen_spec", default="fine", show_default=True)
def text_cmd(
    string: str,
    output_path: Path | None,
    font: str,
    size_mm: float,
    at: str,
    position: str | None,
    paper_spec: str,
    margin_spec: str | None,
    pen_spec: str,
) -> None:
    """Write one line of single-stroke text as a plottable SVG."""
    try:
        paper = resolve_paper(paper_spec)
        if margin_spec is not None:
            margin = float(margin_spec)
            if margin < 0:
                raise ValueError("margin must be non-negative")
            paper = paper.model_copy(update={"margin_mm": margin})
        pen = resolve_pen(pen_spec)
        anchor: tuple[float, float] | None = None
        if position is not None:
            try:
                px, py = (float(part) for part in position.split(",", 1))
            except ValueError as error:
                raise ValueError("position must be X,Y in millimetres") from error
            anchor = (px, py)
        item = TextItem(text=string, font=font, size_mm=size_mm, at=at, position=anchor)
    except (ResolutionError, ValueError) as error:
        raise click.BadParameter(str(error)) from error
    strokes = place_text(item, paper)
    if not strokes:
        raise click.ClickException("text produced no strokes inside the paper margin")
    output = output_path if output_path is not None else Path("text.svg")
    pen = pen.model_copy(update={"name": "text"})
    write_penpath_svg([strokes], paper, [pen], output)
    click.echo(f"Wrote {output}")


__all__ = ["text_cmd"]
