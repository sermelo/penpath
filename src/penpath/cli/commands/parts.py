"""``penpath parts`` - suggest the parts of a photo as masks ."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import cast

import click
import yaml
from rich.console import Console

from penpath.core.image.cutout import load_mask
from penpath.core.image.depth_model import ModelError
from penpath.core.image.load import ImageLoadError, load_image
from penpath.core.image.parts import (
    DEFAULT_GRID,
    METHODS,
    Method,
    part_mask,
    parts_overview,
    suggest_parts,
)
from penpath.core.session.part_advice import suggest_groups, suggest_styles
from penpath.core.session.parts import PartGroup, groups_of_parts

console = Console(stderr=True)

_LAYERS_NOTE = """\
# Layers for a penpath project file: copy this section into it.
# Group parts by putting their masks in one layer, then give each layer a style
# (pfm: flow_hatch), fewer lines (density: 0.5), a pen (pen: "0.5,#2E7D32") or
# blank paper (blank: true).
"""


def _layer(group: PartGroup, masks: list[str]) -> dict[str, object]:
    """Return a group as an entry of ``layers.yaml``."""
    layer: dict[str, object] = {"name": group.name, "masks": masks}
    if group.blank:
        layer["blank"] = True
    elif group.style is not None:
        layer["pfm"] = group.style
    return layer


@click.command(name="parts")
@click.argument("image", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "-o",
    "--output",
    "folder",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="Folder to write. Default: <image>_parts.",
)
@click.option(
    "--method",
    type=click.Choice(METHODS),
    default="objects",
    show_default=True,
    help="objects: what MobileSAM sees as one thing; colour: areas of one colour, no model.",
)
@click.option(
    "--mask",
    "own",
    multiple=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="A region of your own (white = inside, or a cut-out), on top of the others (repeatable).",
)
@click.option(
    "--grid",
    type=click.IntRange(2, 32),
    default=DEFAULT_GRID,
    show_default=True,
    help="objects: points to look at along the long side. More find smaller parts, slower.",
)
@click.option(
    "--advise",
    is_flag=True,
    help="Put parts that look alike in one layer of layers.yaml and suggest how to draw each.",
)
@click.option("--force", is_flag=True, help="Replace the parts already in the folder.")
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
def parts_cmd(
    image: Path,
    folder: Path | None,
    method: str,
    own: tuple[Path, ...],
    grid: int,
    advise: bool,
    force: bool,
    no_download: bool,
    no_auto_orient: bool,
) -> None:
    """Suggest the parts of IMAGE (sky, building, a person...) as masks.

    Writes a folder with one mask per part (--mask regions first, then the
    largest),
    overview.png with the parts numbered on the photo, and layers.yaml, a
    `layers` section for a project file: group the parts there and choose how
    each group is drawn.

    To decide a region yourself, give its mask with --mask: a black and white
    picture from any editor, or what `penpath cutout --point X,Y` writes.

    --advise groups parts of like colour and texture in layers.yaml, leaves calm
    backgrounds as paper and picks a style by texture. Look it over: it does not
    know what the parts show. The masks stay one per part.

    --method objects uses MobileSAM (45 MB, Apache-2.0, downloaded once into
    the cache) and takes about 10 - 30 seconds. It needs the optional extra:
    pip install 'penpath[ml]'. --method colour needs neither.
    """
    target = folder or image.with_name(f"{image.stem}_parts")
    old = sorted(target.glob("part_[0-9][0-9]*.png")) if target.is_dir() else []
    written = [*old, *(p for p in (target / "overview.png", target / "layers.yaml") if p.exists())]
    if written and not force:
        raise click.ClickException(
            f"{target} already holds parts ({written[0].name}): use --force to replace them, "
            "or -o for another folder"
        )
    tenths = {"download": -1, "look": -1}

    def on_download(done: int, total: int) -> None:
        if (tenth := done * 10 // max(total, 1)) != tenths["download"]:
            tenths["download"] = tenth
            console.print(f"Downloading model: {done / 1e6:.0f} / {total / 1e6:.0f} MB")

    def on_point(done: int, total: int) -> None:
        if (quarter := done * 4 // total) != tenths["look"]:
            tenths["look"] = quarter
            console.print(f"Looking for parts: {100 * done // total}%")

    try:
        photo = load_image(image, auto_orient=not no_auto_orient)
        parts = suggest_parts(
            photo,
            method=cast("Method", method),
            own=[load_mask(path, photo.size) >= 0.5 for path in own],
            grid=grid,
            download=not no_download,
            on_download=on_download,
            on_point=on_point,
        )
    except (ModelError, ImageLoadError) as error:
        raise click.ClickException(str(error)) from error
    except ValueError as error:  # grid and method are checked by click
        raise click.BadParameter(str(error), param_hint="--mask") from error
    target.mkdir(parents=True, exist_ok=True)
    for path in old:
        path.unlink()
    paths = {}
    for number in range(1, int(parts.max()) + 1):
        path = target / f"part_{number:02d}.png"
        part_mask(parts, number).save(path)
        paths[number] = str(path)
        console.print(
            f"  {path.name}: {100 * (parts == number).mean():.0f}% of the photo", highlight=False
        )
    parts_overview(photo, parts).save(target / "overview.png")
    groups = groups_of_parts(parts)
    if advise:
        groups = [replace(group, own=min(group.numbers) <= len(own)) for group in groups]
        groups = suggest_styles(photo, parts, suggest_groups(photo, parts, groups))
    layers = [
        _layer(group, [paths[number] for number in sorted(group.numbers)]) for group in groups
    ]
    text = yaml.safe_dump({"layers": layers}, sort_keys=False, allow_unicode=True)
    (target / "layers.yaml").write_text(_LAYERS_NOTE + text, encoding="utf-8")
    console.print(f"{len(paths)} parts written to {target} (see overview.png)", markup=False)
    if advise:
        console.print(f"{len(layers)} layers suggested in layers.yaml", markup=False)
