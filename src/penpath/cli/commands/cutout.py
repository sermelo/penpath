"""``penpath cutout`` - remove a photo's background (needs ``penpath[ml]``)."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import click
from rich.console import Console

from penpath.core.image.cutout import (
    MODELS,
    Subject,
    apply_mask,
    clean_mask,
    refine_edges,
    subject_mask,
)
from penpath.core.image.depth_model import ModelError
from penpath.core.image.load import ImageLoadError, load_image
from penpath.core.image.prompt_mask import (
    DECODER_MODEL,
    ENCODER_MODEL,
    PARTS,
    Part,
    prompt_mask,
)

console = Console(stderr=True)

_PROMPT_MASK_SIZE = 256
"""Resolution of SAM's masks before upscaling (sets the edge refinement window)."""


def _numbers(value: str, count: int, param: click.Parameter | None) -> tuple[float, ...]:
    try:
        numbers = tuple(float(part) for part in value.split(","))
    except ValueError:
        numbers = ()
    if len(numbers) != count:
        shape = "X,Y" if count == 2 else "LEFT,TOP,RIGHT,BOTTOM"
        raise click.BadParameter(f"expected {shape} in pixels, got {value!r}", param=param)
    return numbers


def _points(
    _ctx: click.Context, param: click.Parameter, values: tuple[str, ...]
) -> list[tuple[float, float]]:
    return [cast("tuple[float, float]", _numbers(value, 2, param)) for value in values]


def _box(
    _ctx: click.Context, param: click.Parameter, value: str | None
) -> tuple[float, float, float, float] | None:
    if value is None:
        return None
    return cast("tuple[float, float, float, float]", _numbers(value, 4, param))


@click.command(name="cutout")
@click.argument("image", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "-o",
    "--output",
    "output_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="PNG to write. Default: <image>_cutout.png.",
)
@click.option(
    "--subject",
    type=click.Choice(sorted(MODELS)),
    default="people",
    show_default=True,
    help="people: U2-Net human segmentation; any: IS-Net, for toys, animals and objects.",
)
@click.option(
    "--point",
    "points",
    multiple=True,
    callback=_points,
    metavar="X,Y",
    help="Keep the object at this pixel (repeatable). Uses MobileSAM instead of --subject.",
)
@click.option(
    "--exclude",
    multiple=True,
    callback=_points,
    metavar="X,Y",
    help="Leave out what is at this pixel (repeatable; with --point or --box).",
)
@click.option(
    "--box",
    callback=_box,
    metavar="LEFT,TOP,RIGHT,BOTTOM",
    help="Keep the object inside this box, in pixels. Uses MobileSAM instead of --subject.",
)
@click.option(
    "--part",
    type=click.Choice(PARTS),
    default="auto",
    show_default=True,
    help="With --point/--box: the mask the model is surest of, or its largest / middle / "
    "smallest answer (e.g. the whole person, the head, the face).",
)
@click.option(
    "--background",
    default=None,
    help="Fill the removed background with this colour (e.g. white) instead of transparency.",
)
@click.option("--no-clean", is_flag=True, help="Keep small stray parts and holes in the mask.")
@click.option(
    "--no-refine",
    is_flag=True,
    help="Keep the model's soft edge instead of snapping it to the photo's own edges.",
)
@click.option(
    "--no-download",
    is_flag=True,
    help="Fail instead of downloading the model when it is not cached yet.",
)
@click.option(
    "--no-auto-orient",
    is_flag=True,
    help="Keep the stored pixel orientation (use with convert --no-auto-orient).",
)
def cutout_cmd(
    image: Path,
    output_path: Path | None,
    subject: str,
    points: list[tuple[float, float]],
    exclude: list[tuple[float, float]],
    box: tuple[float, float, float, float] | None,
    part: str,
    background: str | None,
    no_clean: bool,
    no_refine: bool,
    no_download: bool,
    no_auto_orient: bool,
) -> None:
    """Remove the background of IMAGE, keeping the people (or any main subject).

    Writes a PNG with a transparent background, ready for `penpath convert`
    (transparent parts are paper). The model (about 175 MB, Apache-2.0) is
    downloaded once into the cache (PENPATH_CACHE_DIR, else ~/.cache/penpath).
    Needs the optional extra: pip install 'penpath[ml]'.

    To keep something else, point at it: --point X,Y (pixels from the top
    left of the photo as shown, repeatable), --exclude X,Y for what to leave
    out, or --box round it. These use MobileSAM (45 MB, Apache-2.0) instead.
    """
    target = output_path or image.with_name(f"{image.stem}_cutout.png")
    model = MODELS[cast("Subject", subject)]
    prompted = bool(points) or box is not None
    if exclude and not prompted:
        raise click.UsageError("--exclude needs --point or --box")
    try:
        photo = load_image(image, auto_orient=not no_auto_orient)
        if prompted:
            console.print(
                f"Masking the object with {ENCODER_MODEL.name} + {DECODER_MODEL.name} "
                f"({ENCODER_MODEL.licence})"
            )
        else:
            console.print(f"Removing the background with {model.file.name} ({model.file.licence})")
        last = [-1]

        def progress(done: int, total: int) -> None:
            tenth = done * 10 // max(total, 1)
            if tenth != last[0]:
                last[0] = tenth
                console.print(f"Downloading model: {done / 1e6:.0f} / {total / 1e6:.0f} MB")

        if prompted:
            try:
                mask = prompt_mask(
                    photo,
                    points,
                    exclude=exclude,
                    box=box,
                    part=cast("Part", part),
                    download=not no_download,
                    progress=progress,
                )
            except ValueError as error:
                raise click.BadParameter(str(error), param_hint="--point/--box") from error
            if not no_clean:
                mask = clean_mask(mask)
            if not no_refine:
                mask = refine_edges(mask, photo, model_size=_PROMPT_MASK_SIZE)
        else:
            mask = subject_mask(
                photo,
                cast("Subject", subject),
                clean=not no_clean,
                refine=not no_refine,
                download=not no_download,
                progress=progress,
            )
        result = apply_mask(photo, mask, background=background)
    except (ModelError, ImageLoadError) as error:
        raise click.ClickException(str(error)) from error
    except ValueError as error:
        raise click.BadParameter(str(error), param_hint="--background") from error
    target.parent.mkdir(parents=True, exist_ok=True)
    result.save(target)
    kept = "object" if prompted else "subject"
    console.print(f"Cut-out written to {target} ({kept}: {100 * mask.mean():.0f}% of the image)")
