"""``penpath erase`` - remove objects from a photo before drawing (needs ``penpath[ml]``)."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import click
import numpy as np
from PIL import Image
from rich.console import Console

from penpath.cli.commands._prompts import parse_box, parse_points
from penpath.core.image.cutout import load_mask
from penpath.core.image.depth_model import ModelError
from penpath.core.image.inpaint import LAMA_MODEL, erase, erase_region
from penpath.core.image.load import ImageLoadError, load_image
from penpath.core.image.prompt_mask import PARTS, Part, prompt_mask

console = Console(stderr=True)


@click.command(name="erase")
@click.argument("image", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "-o",
    "--output",
    "output_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Image to write. Default: <image>_erased.png.",
)
@click.option(
    "--point",
    "points",
    multiple=True,
    callback=parse_points,
    metavar="X,Y",
    help="Erase the object at this pixel (repeatable; masked with MobileSAM).",
)
@click.option(
    "--exclude",
    multiple=True,
    callback=parse_points,
    metavar="X,Y",
    help="Keep what is at this pixel (repeatable; with --point or --box).",
)
@click.option(
    "--box",
    callback=parse_box,
    metavar="LEFT,TOP,RIGHT,BOTTOM",
    help="Erase the object inside this box, in pixels (masked with MobileSAM).",
)
@click.option(
    "--part",
    type=click.Choice(PARTS),
    default="auto",
    show_default=True,
    help="With --point/--box: which of MobileSAM's answers, as in `penpath cutout`.",
)
@click.option(
    "--mask",
    "mask_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Erase where this image is white (or opaque); instead of --point/--box.",
)
@click.option(
    "--grow",
    type=click.IntRange(min=0),
    default=None,
    help="Grow the region by this many pixels first. Default: 0.8 %% of the long side.",
)
@click.option(
    "--save-mask",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Also write the region that was erased (white), to check or reuse it.",
)
@click.option(
    "--no-download",
    is_flag=True,
    help="Fail instead of downloading a model when it is not cached yet.",
)
@click.option(
    "--no-auto-orient",
    is_flag=True,
    help="Keep the stored pixel orientation (use with convert --no-auto-orient).",
)
def erase_cmd(
    image: Path,
    output_path: Path | None,
    points: list[tuple[float, float]],
    exclude: list[tuple[float, float]],
    box: tuple[float, float, float, float] | None,
    part: str,
    mask_path: Path | None,
    grow: int | None,
    save_mask: Path | None,
    no_download: bool,
    no_auto_orient: bool,
) -> None:
    """Erase objects from IMAGE, filling them with plausible background.

    Point at what to remove (--point X,Y in pixels from the top left of the
    photo as shown, repeatable; --box round it; --exclude what to keep), or
    give a --mask image (white = erase). The filled photo goes to `penpath
    convert` like any other. LaMa (93 MB, Apache-2.0) does the filling;
    pointing uses MobileSAM (45 MB, Apache-2.0). Both run on the CPU and are
    downloaded once into the cache. Needs: pip install 'penpath[ml]'.
    """
    prompted = bool(points) or box is not None
    if prompted == (mask_path is not None):
        raise click.UsageError("give either --point/--box or --mask")
    if exclude and not prompted:
        raise click.UsageError("--exclude needs --point or --box")
    target = output_path or image.with_name(f"{image.stem}_erased.png")
    last = [-1]

    def progress(done: int, total: int) -> None:
        tenth = done * 10 // max(total, 1)
        if tenth != last[0]:
            last[0] = tenth
            console.print(f"Downloading model: {done / 1e6:.0f} / {total / 1e6:.0f} MB")

    try:
        photo = load_image(image, auto_orient=not no_auto_orient)
        if prompted:
            try:
                region = prompt_mask(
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
        else:
            try:
                region = load_mask(cast("Path", mask_path), photo.size)
            except ValueError as error:
                raise click.BadParameter(str(error), param_hint="--mask") from error
        if not (region > 0.5).any():
            raise click.ClickException("the region to erase is empty: nothing to do")
        grown = erase_region(region, photo.size, grow)
        console.print(f"Erasing {100 * grown.mean():.0f}% of the photo with LaMa")
        result = erase(photo, grown, grow=0, download=not no_download, progress=progress)
    except (ModelError, ImageLoadError) as error:
        raise click.ClickException(str(error)) from error
    target.parent.mkdir(parents=True, exist_ok=True)
    result.save(target)
    if save_mask is not None:
        save_mask.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(grown.astype(np.uint8) * 255).save(save_mask)
    console.print(f"Erased photo written to {target} ({LAMA_MODEL.licence} model)")
