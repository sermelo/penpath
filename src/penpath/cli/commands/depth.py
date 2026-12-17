"""``penpath depth`` - make a depth map of a photo (needs ``penpath[ml]``)."""

from __future__ import annotations

from pathlib import Path

import click
from rich.console import Console

from penpath.core.image.depth_model import (
    DEPTH_MODEL,
    DepthModelError,
    estimate_depth,
    save_depth,
)
from penpath.core.image.load import ImageLoadError, load_image

console = Console(stderr=True)


@click.command(name="depth")
@click.argument("image", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "-o",
    "--output",
    "output_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Depth map to write (16-bit PNG, near = white). Default: <image>_depth.png.",
)
@click.option(
    "--tiles",
    is_flag=True,
    help="Add four overlapping tiles for more detail in small subjects (about 5x slower).",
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
def depth_cmd(
    image: Path, output_path: Path | None, tiles: bool, no_download: bool, no_auto_orient: bool
) -> None:
    """Make a depth map of IMAGE for `depth_fade`, `shade`, `relief` and `pen_and_ink`.

    Uses Depth Anything V2 Small (Apache-2.0), downloaded once (99 MB) into
    the cache (PENPATH_CACHE_DIR, else the platform cache dir, e.g.
    ~/.cache/penpath). Needs the optional extra: pip install 'penpath[ml]'.
    Instead of running this first, both features also accept depth=auto,
    which makes and caches the map during convert.
    """
    target = output_path or image.with_name(f"{image.stem}_depth.png")
    try:
        photo = load_image(image, auto_orient=not no_auto_orient)
        console.print(
            f"Estimating depth with Depth Anything V2 Small ({DEPTH_MODEL.licence})"
            + (", tiled" if tiles else "")
        )
        last = [-1]

        def progress(done: int, total: int) -> None:
            tenth = done * 10 // max(total, 1)
            if tenth != last[0]:
                last[0] = tenth
                console.print(f"Downloading model: {done / 1e6:.0f} / {total / 1e6:.0f} MB")

        depth = estimate_depth(photo, tiles=tiles, download=not no_download, progress=progress)
    except (DepthModelError, ImageLoadError) as error:
        raise click.ClickException(str(error)) from error
    save_depth(depth, target)
    console.print(f"Depth map written to {target}")
