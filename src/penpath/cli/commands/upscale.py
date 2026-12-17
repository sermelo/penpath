"""``penpath upscale`` - enlarge a small photo 4x (needs ``penpath[ml]``)."""

from __future__ import annotations

from pathlib import Path

import click
from rich.console import Console

from penpath.core.image.depth_model import ModelError
from penpath.core.image.load import ImageLoadError, load_image
from penpath.core.image.upscale import SCALE, UPSCALE_MODEL, upscale

console = Console(stderr=True)


@click.command(name="upscale")
@click.argument("image", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "-o",
    "--output",
    "output_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="PNG to write. Default: <image>_x4.png.",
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
def upscale_cmd(
    image: Path, output_path: Path | None, no_download: bool, no_auto_orient: bool
) -> None:
    """Enlarge IMAGE 4x with sharp edges and cleaned JPEG artifacts.

    For small or JPEG-damaged photos (thumbnails, pictures saved from a chat),
    which otherwise draw blurred, with stray marks. Uses Real-ESRGAN's
    realesr-general-x4v3 (5 MB, BSD-3-Clause), downloaded once into the cache
    (PENPATH_CACHE_DIR, else the platform cache dir, e.g. ~/.cache/penpath). Photos up to 2 MP.
    Needs the optional extra: pip install 'penpath[ml]'.
    """
    target = output_path or image.with_name(f"{image.stem}_x{SCALE}.png")
    try:
        photo = load_image(image, auto_orient=not no_auto_orient)
        console.print(f"Upscaling with {UPSCALE_MODEL.name} ({UPSCALE_MODEL.licence})")
        result = upscale(photo, download=not no_download)
    except (ModelError, ImageLoadError) as error:
        raise click.ClickException(str(error)) from error
    except ValueError as error:
        raise click.BadParameter(str(error), param_hint="IMAGE") from error
    target.parent.mkdir(parents=True, exist_ok=True)
    result.save(target)
    console.print(
        f"Upscaled image written to {target} ({photo.width}x{photo.height} -> "
        f"{result.width}x{result.height} px)"
    )
