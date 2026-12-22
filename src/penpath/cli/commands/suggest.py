"""``penpath suggest`` - propose five ways to draw a photo."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import click
from rich.console import Console

from penpath.core import ImageLoadError
from penpath.core.suggest import Advice, render_suggestions, suggest

console = Console(stderr=True, soft_wrap=True)

_KINDS = {
    "person": "a person",
    "subject": "one clear subject",
    "building": "a building or street",
    "scene": "a scene without one clear subject",
    "graphic": "flat colours, like a logo",
}


def _output_name(photo: Path, number: int) -> Path:
    return photo.with_name(f"{photo.stem}_{number}.svg")


def _as_json(advice: Advice, photo: Path) -> str:
    return json.dumps(
        {
            "kind": advice.kind,
            "facts": asdict(advice.facts),
            "notes": list(advice.notes),
            "suggestions": [
                {
                    "pfm": item.pfm,
                    "reason": item.reason,
                    "command": item.command(photo, _output_name(photo, number)),
                    "arguments": item.arguments(photo, _output_name(photo, number)),
                }
                for number, item in enumerate(advice.suggestions, start=1)
            ],
        },
        indent=2,
    )


@click.command(name="suggest")
@click.argument("photo", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "--render",
    is_flag=True,
    help="Also draw the five previews on one sheet (takes about a minute).",
)
@click.option(
    "-o",
    "--output",
    "sheet",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="PNG of the sheet; implies --render. Default: <photo>_suggestions.png.",
)
@click.option(
    "--json", "as_json", is_flag=True, help="Print the measurements and commands as JSON."
)
@click.option(
    "--no-models",
    is_flag=True,
    help="Don't look for the subject: no 'ml' extra needed, but more general suggestions.",
)
@click.option(
    "--no-download",
    is_flag=True,
    help="Don't download the models when they are missing; go on without them.",
)
def suggest_cmd(
    photo: Path,
    render: bool,
    sheet: Path | None,
    as_json: bool,
    no_models: bool,
    no_download: bool,
) -> None:
    """Suggest five ways to draw PHOTO, best first, as commands ready to run.

    Measures the photo (subject, background, skin, edges, tones, colour, grain,
    size) and applies written rules. The order is a starting point: draw them
    with --render and judge by eye.

    Finding the subject uses the two models of `penpath cutout` (about 355 MB,
    downloaded once) and the optional extra: pip install 'penpath[ml]'.
    """
    last = [-1]

    def progress(done: int, total: int) -> None:
        tenth = done * 10 // max(total, 1)
        if tenth != last[0]:
            last[0] = tenth
            console.print(f"Downloading model: {done / 1e6:.0f} / {total / 1e6:.0f} MB")

    try:
        advice = suggest(photo, models=not no_models, download=not no_download, progress=progress)
    except (ImageLoadError, OSError) as error:
        raise click.ClickException(f"Could not load image {photo}: {error}") from error

    if as_json:
        click.echo(_as_json(advice, photo))
    else:
        click.echo(f"# {photo.name}: {_KINDS[advice.kind]}")
        for note in advice.notes:
            click.echo(f"# {note}")
        for number, item in enumerate(advice.suggestions, start=1):
            click.echo(f"\n# {number}. {item.pfm}: {item.reason}")
            click.echo(item.command(photo, _output_name(photo, number)))

    if not render and sheet is None:
        return
    target = sheet or photo.with_name(f"{photo.stem}_suggestions.png")
    console.print("Drawing the previews at A5...")
    image, errors = render_suggestions(advice, photo)
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, format="PNG")
    for number, message in errors.items():
        console.print(f"Suggestion {number} failed: {message}", markup=False)
    console.print(f"Sheet saved to {target}", markup=False)
    if len(errors) == len(advice.suggestions):
        raise click.ClickException("No suggestion could be drawn")


__all__ = ["suggest_cmd"]
