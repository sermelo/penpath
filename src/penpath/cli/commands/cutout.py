"""``penpath cutout`` - remove a photo's background (needs ``penpath[ml]``)."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import click
from rich.console import Console

from penpath.core.image.cutout import MODELS, Subject, apply_mask, subject_mask
from penpath.core.image.depth_model import ModelError
from penpath.core.image.load import ImageLoadError, load_image

console = Console(stderr=True)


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
    """
    target = output_path or image.with_name(f"{image.stem}_cutout.png")
    model = MODELS[cast("Subject", subject)]
    try:
        photo = load_image(image, auto_orient=not no_auto_orient)
        console.print(f"Removing the background with {model.file.name} ({model.file.licence})")
        last = [-1]

        def progress(done: int, total: int) -> None:
            tenth = done * 10 // max(total, 1)
            if tenth != last[0]:
                last[0] = tenth
                console.print(f"Downloading model: {done / 1e6:.0f} / {total / 1e6:.0f} MB")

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
    console.print(f"Cut-out written to {target} (subject: {100 * mask.mean():.0f}% of the image)")
