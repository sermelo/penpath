"""``penpath session`` - drive a GUI session folder from the terminal (#351).

The same session folder (``NAME.penpath``) as ``penpath gui``: a session
started here opens in the window and the other way round. Every command loads
the folder, changes it and saves it; none keeps it open. A folder another
running penpath has open is not written to unless ``--force``.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar, cast

import click
import yaml
from rich.console import Console

from penpath.cli.commands._prompts import parse_box, parse_points
from penpath.cli.progress import StageReporter
from penpath.core.image.depth_model import ModelError
from penpath.core.image.prompt_mask import PARTS
from penpath.core.session import (
    DEFAULT_CAP,
    LoadedSession,
    Node,
    Session,
    SessionError,
    StageCache,
    Vary,
    apply_variants,
    compute_now,
    create_session,
    export_node,
    format_size,
    image_steps,
    load_session,
    lock,
    parse_size,
    protected_nodes,
    save_session,
    step_label,
    unlock,
    vary_range,
    with_values,
)
from penpath.core.session.cache import CacheError
from penpath.core.session.export import EXPORT_FORMATS, ExportFormat
from penpath.core.session.recovery import lock_info, open_elsewhere
from penpath.core.session.tree import StepKind

console = Console(stderr=True)

SESSION_SUFFIX = ".penpath"


# -- loading and saving -------------------------------------------------------------


@dataclass
class _Opened:
    folder: Path
    loaded: LoadedSession

    @property
    def session(self) -> Session:
        return self.loaded.session


def _load(folder: Path) -> _Opened:
    try:
        return _Opened(folder, load_session(folder))
    except SessionError as error:
        raise click.ClickException(str(error)) from error


@contextmanager
def _writing(folder: Path, force: bool) -> Generator[_Opened]:
    """Load a session to change it; save it afterwards.

    Refused while another running penpath has the folder open (``open.lock``),
    unless ``force``. While writing, the folder is marked open by this
    process, unless a mark is already there (another window's or a crashed
    one's, which must stay for crash recovery).
    """
    other = open_elsewhere(folder)
    if other is not None and not force:
        raise click.ClickException(
            f"{folder} is open in another penpath (process {other.pid} on {other.host}, "
            f"since {other.since}): close it there first, or pass --force"
        )
    marked = lock_info(folder) is None and (folder / "session.json").is_file()
    if marked:
        lock(folder)
    try:
        opened = _load(folder)
        yield opened
        save_session(opened.session, folder)
    finally:
        if marked:
            unlock(folder)


def _at(session: Session, node_id: str | None) -> Node:
    """Make ``node_id`` (default: the active node) active and return it."""
    if node_id is None:
        return session.active
    try:
        return session.checkout(node_id)
    except SessionError as error:
        raise click.BadParameter(str(error), param_hint="--at") from error


# -- values ------------------------------------------------------------------------


def _parse_value(text: str) -> object:
    """Read a value as YAML: ``1`` int, ``0.5`` float, ``true`` bool, ``[a, b]`` list, else text."""
    try:
        return yaml.safe_load(text) if text.strip() else text
    except yaml.YAMLError:
        return text


def _split(text: str, param: str) -> tuple[str, str]:
    key, sep, value = text.partition("=")
    if not sep or not key.strip():
        raise click.BadParameter(f"expected KEY=VALUE, got {text!r}", param_hint=param)
    return key.strip(), value


def parse_sets(texts: tuple[str, ...]) -> dict[str, object]:
    """Read repeated ``KEY=VALUE`` options into dotted keys and values."""
    values: dict[str, object] = {}
    for text in texts:
        key, value = _split(text, "--set")
        values[key] = _parse_value(value)
    return values


def parse_axis(text: str) -> Vary:
    """Read ``KEY=a,b,c`` as an axis; the values are a YAML flow list (``[1,2],[3,4]`` works)."""
    key, value = _split(text, "--set")
    try:
        values = yaml.safe_load(f"[{value}]")
    except yaml.YAMLError as error:
        raise click.BadParameter(f"{text!r}: {error}", param_hint="--set") from error
    try:
        return Vary(key, [v if v is not None else "" for v in values])
    except SessionError as error:
        raise click.BadParameter(str(error), param_hint="--set") from error


def parse_range(text: str) -> Vary:
    """Read ``KEY=START:STOP:COUNT`` as evenly spaced values."""
    key, value = _split(text, "--range")
    parts = value.split(":")
    try:
        if len(parts) != 3:
            raise ValueError
        start, stop = (_number(p) for p in parts[:2])
        return vary_range(key, start, stop, int(parts[2]))
    except (ValueError, SessionError) as error:
        raise click.BadParameter(
            f"expected KEY=START:STOP:COUNT, got {text!r}", param_hint="--range"
        ) from error


def _number(text: str) -> float:
    value = float(text)
    return int(value) if value.is_integer() and "." not in text else value


# -- the group ---------------------------------------------------------------------


# Annotated: mypy cannot infer the type of a group made here
# through the penpath -> penpath.cli.main -> here -> penpath.core.session import cycle.
session_group: click.Group = click.Group(
    name="session",
    help="""Make and change GUI session folders (NAME.penpath) from the terminal.

    A session is a tree of steps over one photo; each step is a node (n1, n2,
    ...) holding the whole project after it. These commands work on the same
    folders as `penpath gui`, so a session started here opens in the window.
    Every command reads the folder, changes it and saves it again; a folder
    another running penpath has open is not changed unless --force.
    """,
)


F = TypeVar("F", bound=Callable[..., Any])


def _force_option(function: F) -> F:
    return click.option(
        "--force",
        is_flag=True,
        help="Write even though another running penpath has the session open.",
    )(function)


_SESSION_ARG = click.argument(
    "folder", metavar="SESSION", type=click.Path(file_okay=False, path_type=Path)
)


@session_group.command(name="new")
@click.argument("photo", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.argument("folder", required=False, type=click.Path(file_okay=False, path_type=Path))
def new_cmd(photo: Path, folder: Path | None) -> None:
    """Start a session on PHOTO in FOLDER (default: PHOTO's name + .penpath, here).

    The photo is copied into the folder's source/; the first node (n1) is the
    photo with `penpath convert`'s default settings.
    """
    folder = folder or Path(f"{photo.stem}{SESSION_SUFFIX}")
    try:
        session = create_session(folder, photo)
    except (SessionError, OSError) as error:
        raise click.ClickException(str(error)) from error
    click.echo(f"Session written to {folder} (root {session.root_id}: {session.root.label})")


# -- add ---------------------------------------------------------------------------


@session_group.group(name="add")
@_SESSION_ARG
@click.pass_context
def add_group(ctx: click.Context, folder: Path) -> None:
    """Add one step to SESSION, under its active node or --at NODE.

    The new node becomes the active one. Settings steps (image, draw, finish)
    take --set KEY=VALUE with dotted project keys, as `penpath info project`
    shows them (pfm.settings.spacing, image.contrast, paper ...); `--set
    pfm=ID` swaps the style (flow_hatch, stipple:fine), keeping the seed.
    Picture steps (cutout, erase, upscale, denoise) store a new photo in the
    session's assets/.
    """
    ctx.meta[_FOLDER_KEY] = folder


_FOLDER_KEY = "penpath.session.folder"


def _pass_folder(function: Callable[..., Any]) -> Callable[..., Any]:
    """Pass ``add``'s SESSION folder as the first argument of its subcommands."""

    @functools.wraps(function)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        return function(click.get_current_context().meta[_FOLDER_KEY], *args, **kwargs)

    return wrapper


def _step_options(function: F) -> F:
    function = click.option(
        "--at", "at", metavar="NODE", default=None, help="Add under this node (default: active)."
    )(function)
    function = click.option("--label", default=None, help="Name of the step in the tree.")(function)
    return _force_option(function)


def _add_settings(kind: StepKind) -> click.Command:
    @click.command(name="finish" if kind == "finish" else kind)
    @click.option(
        "--set",
        "sets",
        multiple=True,
        required=True,
        metavar="KEY=VALUE",
        help="Set a dotted project key (repeatable).",
    )
    @_step_options
    @_pass_folder
    def command(
        folder: Path, sets: tuple[str, ...], at: str | None, label: str | None, force: bool
    ) -> None:
        values = parse_sets(sets)
        with _writing(folder, force) as opened:
            base = _at(opened.session, at)
            try:
                project = with_values(base.draft(), values)
            except SessionError as error:
                raise click.BadParameter(str(error), param_hint="--set") from error
            node = opened.session.apply(
                kind, project, {"set": values}, label=label or step_label(values)
            )
        click.echo(f"{node.id}: {node.label} (under {base.id})")

    command.help = {
        "image": "Change image settings (image.* keys: filters, contrast, cut-out ...).",
        "draw": "Change the drawing: style, its settings, paper, pens.",
        "finish": "Change what is added to the drawing (text.* keys).",
    }[kind]
    return command


_SETTINGS_KINDS: tuple[StepKind, ...] = ("image", "draw", "finish")
for _kind in _SETTINGS_KINDS:
    add_group.add_command(_add_settings(_kind))


def _download_progress() -> Callable[[int, int], None]:
    last = [-1]

    def progress(done: int, total: int) -> None:
        tenth = done * 10 // max(total, 1)
        if tenth != last[0]:
            last[0] = tenth
            console.print(f"Downloading model: {done / 1e6:.0f} / {total / 1e6:.0f} MB")

    return progress


def _picture_step(
    folder: Path,
    at: str | None,
    label: str | None,
    force: bool,
    run: Callable[[Session], Node],
) -> None:
    with _writing(folder, force) as opened:
        base = _at(opened.session, at)
        try:
            node = run(opened.session)
        except ModelError as error:
            raise click.ClickException(str(error)) from error
        except (SessionError, ValueError) as error:
            raise click.ClickException(str(error)) from error
        if label:
            opened.session.set_label(node.id, label)
    click.echo(f"{node.id}: {node.label} (under {base.id})")


@add_group.command(name="cutout")
@click.option(
    "--subject",
    type=click.Choice(["people", "any"]),
    default="people",
    show_default=True,
    help="people: U2-Net human segmentation; any: IS-Net, for toys, animals and objects.",
)
@click.option(
    "--point",
    "points",
    multiple=True,
    callback=parse_points,
    metavar="X,Y",
    help="Keep the object at this pixel (repeatable). Uses MobileSAM instead of --subject.",
)
@click.option(
    "--exclude",
    multiple=True,
    callback=parse_points,
    metavar="X,Y",
    help="Leave out what is at this pixel (repeatable; with --point or --box).",
)
@click.option(
    "--box",
    callback=parse_box,
    metavar="LEFT,TOP,RIGHT,BOTTOM",
    help="Keep the object inside this box, in pixels. Uses MobileSAM instead of --subject.",
)
@click.option(
    "--part",
    type=click.Choice(PARTS),
    default="auto",
    show_default=True,
    help="With --point/--box: which of MobileSAM's answers, as in `penpath cutout`.",
)
@click.option("--no-refine", is_flag=True, help="Keep the model's soft edge.")
@click.option("--no-download", is_flag=True, help="Fail instead of downloading a missing model.")
@_step_options
@_pass_folder
def add_cutout(
    folder: Path,
    subject: str,
    points: list[tuple[float, float]],
    exclude: list[tuple[float, float]],
    box: tuple[float, float, float, float] | None,
    part: str,
    no_refine: bool,
    no_download: bool,
    at: str | None,
    label: str | None,
    force: bool,
) -> None:
    """Remove the background, as `penpath cutout` (needs penpath[ml])."""
    if exclude and not (points or box):
        raise click.UsageError("--exclude needs --point or --box")
    _picture_step(
        folder,
        at,
        label,
        force,
        lambda session: image_steps.cutout(
            session,
            folder,
            subject=cast("Any", subject),
            points=points,
            exclude=exclude,
            box=box,
            part=cast("Any", part),
            refine=not no_refine,
            download=not no_download,
            progress=_download_progress(),
        ),
    )


@add_group.command(name="erase")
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
    help="With --point/--box: which of MobileSAM's answers.",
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
@click.option("--no-download", is_flag=True, help="Fail instead of downloading a missing model.")
@_step_options
@_pass_folder
def add_erase(
    folder: Path,
    points: list[tuple[float, float]],
    exclude: list[tuple[float, float]],
    box: tuple[float, float, float, float] | None,
    part: str,
    mask_path: Path | None,
    grow: int | None,
    no_download: bool,
    at: str | None,
    label: str | None,
    force: bool,
) -> None:
    """Fill a region with plausible background, as `penpath erase` (needs penpath[ml])."""
    prompted = bool(points) or box is not None
    if prompted == (mask_path is not None):
        raise click.UsageError("give either --point/--box or --mask")
    if exclude and not prompted:
        raise click.UsageError("--exclude needs --point or --box")

    def run(session: Session) -> Node:
        from penpath.core.image.cutout import load_mask
        from penpath.core.image.prompt_mask import prompt_mask

        photo = image_steps.current_image(session.active)
        if prompted:
            region = prompt_mask(
                photo,
                points,
                exclude=exclude,
                box=box,
                part=cast("Any", part),
                download=not no_download,
                progress=_download_progress(),
            )
        else:
            region = load_mask(cast("Path", mask_path), photo.size)
        if not (region > 0.5).any():
            raise click.ClickException("the region to erase is empty: nothing to do")
        return image_steps.erase(
            session,
            folder,
            region > 0.5,
            grow=grow,
            download=not no_download,
            progress=_download_progress(),
        )

    _picture_step(folder, at, label, force, run)


@add_group.command(name="upscale")
@click.option("--no-download", is_flag=True, help="Fail instead of downloading a missing model.")
@_step_options
@_pass_folder
def add_upscale(
    folder: Path, no_download: bool, at: str | None, label: str | None, force: bool
) -> None:
    """Enlarge the picture 4x, as `penpath upscale` (needs penpath[ml])."""
    _picture_step(
        folder,
        at,
        label,
        force,
        lambda session: image_steps.upscale(
            session, folder, download=not no_download, progress=_download_progress()
        ),
    )


@add_group.command(name="denoise")
@click.option("--strength", type=float, default=1.0, show_default=True, help="Smoothing.")
@click.option(
    "--chroma", type=float, default=2.0, show_default=True, help="Extra colour smoothing."
)
@_step_options
@_pass_folder
def add_denoise(
    folder: Path,
    strength: float,
    chroma: float,
    at: str | None,
    label: str | None,
    force: bool,
) -> None:
    """Remove grain (NL-means, as the denoise filter), stored as a new picture."""
    _picture_step(
        folder,
        at,
        label,
        force,
        lambda session: image_steps.denoise(session, folder, strength=strength, chroma=chroma),
    )


# -- vary --------------------------------------------------------------------------


@session_group.command(name="vary")
@_SESSION_ARG
@click.argument("kind", metavar="STEP", type=click.Choice(["image", "draw", "finish"]))
@click.option(
    "--set",
    "sets",
    multiple=True,
    metavar="KEY=A,B,C",
    help="Values to try for a dotted key (repeatable; several give every combination).",
)
@click.option(
    "--range",
    "ranges",
    multiple=True,
    metavar="KEY=START:STOP:COUNT",
    help="COUNT evenly spaced values from START to STOP (repeatable).",
)
@click.option("--at", metavar="NODE", default=None, help="Vary this node (default: active).")
@click.option("--name", default="", help="Group name. Default: the varied keys.")
@click.option(
    "-y", "--yes", is_flag=True, help=f"Make them even when there are more than {DEFAULT_CAP}."
)
@_force_option
def vary_cmd(
    folder: Path,
    kind: str,
    sets: tuple[str, ...],
    ranges: tuple[str, ...],
    at: str | None,
    name: str,
    yes: bool,
    force: bool,
) -> None:
    """Add one STEP (image, draw or finish) per combination of values, as a group.

    The variants are siblings under the active node (or --at NODE), in a new
    group; the active node does not move. Duplicates are dropped. More than
    12 variants needs --yes. Example:

        penpath session vary owl.penpath draw --set pfm=flow_hatch,stipple
        --range pfm.settings.seed=1:3:3
    """
    axes = [parse_axis(text) for text in sets] + [parse_range(text) for text in ranges]
    if not axes:
        raise click.UsageError("give at least one --set or --range")
    with _writing(folder, force) as opened:
        session = opened.session
        base = _at(session, at)
        try:
            group, nodes = apply_variants(
                session, cast("StepKind", kind), axes, name=name, confirm=yes
            )
        except SessionError as error:
            hint = " (pass --yes)" if "confirm" in str(error) else ""
            raise click.ClickException(f"{error}{hint}") from error
    click.echo(f"{group.id} ({group.name}): {len(nodes)} variants under {base.id}")
    for node in nodes:
        click.echo(f"  {node.id}: {node.label}")


# -- tree --------------------------------------------------------------------------


def tree_data(opened: _Opened) -> dict[str, object]:
    """Return the session as JSON-ready data for ``tree --json``."""
    session = opened.session
    problems = {p.node_id: p for p in opened.loaded.problems}
    nodes = []
    for node in session:
        problem = problems.get(node.id)
        nodes.append(
            {
                "id": node.id,
                "parent": node.parent,
                "kind": node.kind,
                "label": node.label,
                "status": node.status,
                "pinned": node.pinned,
                "group": node.group,
                "active": node.id == session.active_id,
                "note": node.note,
                "created": node.created.isoformat(timespec="seconds"),
                "reason": node.reason,
                "problem": None
                if problem is None
                else {"keys": problem.keys, "message": problem.message},
            }
        )
    return {
        "folder": str(opened.folder),
        "active": session.active_id,
        "saved_with": opened.loaded.saved_with,
        "groups": [
            {
                "id": g.id,
                "name": g.name,
                "resolved": g.resolved,
                "members": [n.id for n in session.members(g.id)],
            }
            for g in session.groups
        ],
        "nodes": nodes,
    }


def _tree_lines(opened: _Opened) -> list[str]:
    session = opened.session
    problems = {p.node_id: p for p in opened.loaded.problems}
    groups = {g.id: g for g in session.groups}
    lines: list[str] = []

    def walk(node: Node, prefix: str, last: bool, top: bool) -> None:
        marks: list[str] = [node.status]
        if node.pinned:
            marks.append("pinned")
        if node.group is not None:
            group = groups[node.group]
            marks.append(f"{group.id} {group.name}" + (" resolved" if group.resolved else ""))
        if node.id == session.active_id:
            marks.append("active")
        branch = "" if top else ("└─ " if last else "├─ ")
        lines.append(f"{prefix}{branch}{node.id} {node.kind}: {node.label}  [{', '.join(marks)}]")
        problem = problems.get(node.id)
        below = prefix + ("" if top else ("   " if last else "│  "))
        if problem is not None:
            lines.append(f"{below}   does not load: {', '.join(problem.keys) or problem.message}")
        children = session.children(node.id)
        for index, child in enumerate(children):
            walk(child, below, index == len(children) - 1, False)

    walk(session.root, "", True, True)
    return lines


@session_group.command(name="tree")
@_SESSION_ARG
@click.option("--json", "as_json", is_flag=True, help="Print the tree as JSON.")
def tree_cmd(folder: Path, as_json: bool) -> None:
    """Show SESSION's steps: ids, labels, status, pins, groups and the active node.

    Steps whose saved settings no longer load (a setting removed by an upgrade)
    are listed with the keys that fail; the GUI offers to repair them.
    """
    opened = _load(folder)
    if as_json:
        click.echo(json.dumps(tree_data(opened), indent=2, ensure_ascii=False))
        return
    for line in _tree_lines(opened):
        click.echo(line)


# -- clean ---------------------------------------------------------------------------


@session_group.command(name="clean")
@_SESSION_ARG
@click.option(
    "--limit",
    "limit_text",
    metavar="SIZE",
    default=None,
    help="Size to bring the cache down to, e.g. 500M or 1G. Default: 2G.",
)
@click.option("--all", "everything", is_flag=True, help="Remove every result that can be rebuilt.")
@click.option("--dry-run", is_flag=True, help="Only say how much would be freed.")
@_force_option
def clean_cmd(
    folder: Path, limit_text: str | None, everything: bool, dry_run: bool, force: bool
) -> None:
    """Shrink SESSION's cache/ folder, least recently used results first.

    Results of the active step, pinned steps and open variant groups are kept,
    so the cache can stay above the limit. Anything removed is made again when
    it is next needed. The GUI does this on its own when it saves.
    """
    if everything and limit_text is not None:
        raise click.UsageError("--all and --limit don't go together")
    try:
        limit = 0 if everything else (None if limit_text is None else parse_size(limit_text))
    except CacheError as error:
        raise click.BadParameter(str(error), param_hint="--limit") from error
    opened = _load(folder)
    other = open_elsewhere(folder)
    if other is not None and not force and not dry_run:
        raise click.ClickException(
            f"{folder} is open in another penpath (process {other.pid} on {other.host}): "
            "it cleans its cache itself when it saves; close it there first, or pass --force"
        )
    cache = StageCache(folder / "cache")
    keep = protected_nodes(opened.session)
    before = cache.total_bytes
    if dry_run:
        click.echo(
            f"Cache {format_size(before)}; {format_size(cache.rebuildable_bytes(keep))} "
            "can be freed (the active, pinned and open-group steps are kept)."
        )
        return
    removed = cache.clean(keep, limit_bytes=limit)
    after = cache.total_bytes
    click.echo(
        f"Removed {len(removed)} cached results, {format_size(before - after)} freed; "
        f"cache now {format_size(after)}."
    )


# -- export ------------------------------------------------------------------------


@session_group.command(name="export")
@_SESSION_ARG
@click.argument("node_id", metavar="NODE")
@click.option("--svg", "want_svg", is_flag=True, help="Write NAME.svg (the default).")
@click.option("--gcode", "profile", metavar="PROFILE", default=None, help="Write NAME.gcode.")
@click.option("--project", "want_project", is_flag=True, help="Write NAME.yaml (project file).")
@click.option(
    "-o",
    "--output",
    "out",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="Folder to write to. Default: SESSION/exports.",
)
@click.option("--name", default=None, help="File name without suffix. Default: the node's label.")
@click.option("--overwrite", is_flag=True, help="Replace files that are already there.")
@click.option(
    "--profiles",
    "profiles_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="User profiles file. Default: the platform's.",
)
@click.option("--no-vpype", is_flag=True, help="Don't optimise the SVG with vpype.")
@click.option("-q", "--quiet", is_flag=True, help="No progress output.")
@_force_option
def export_cmd(
    folder: Path,
    node_id: str,
    want_svg: bool,
    profile: str | None,
    want_project: bool,
    out: Path | None,
    name: str | None,
    overwrite: bool,
    profiles_path: Path | None,
    no_vpype: bool,
    quiet: bool,
    force: bool,
) -> None:
    """Write NODE's drawing (SVG), G-code (--gcode PROFILE) and/or project file.

    A drawing the session has not made yet is made now and kept in the
    session's cache, where the GUI finds it.
    """
    formats: list[ExportFormat] = [
        f
        for f, wanted in zip(
            EXPORT_FORMATS, (want_svg, profile is not None, want_project), strict=True
        )
        if wanted
    ] or ["svg"]
    with _writing(folder, force) as opened:
        session = opened.session
        try:
            node = session.node(node_id)
        except SessionError as error:
            raise click.BadParameter(str(error), param_hint="NODE") from error
        cache = StageCache(folder / "cache")
        try:
            with StageReporter(console, quiet=quiet) as reporter:
                output = compute_now(node, cache, use_vpype=not no_vpype, reporter=reporter)
        except (SessionError, CacheError) as error:
            raise click.ClickException(str(error)) from error
        if node.project is not None:
            session.set_status(node.id, "ready")
            node.reason = None
        try:
            result = export_node(
                session,
                node.id,
                output.svg,
                out or folder / "exports",
                name=name,
                formats=formats,
                profile=profile,
                profiles_path=profiles_path,
                overwrite=overwrite,
            )
        except SessionError as error:
            raise click.ClickException(str(error)) from error
    for path in result.files:
        click.echo(f"Wrote {path}")
    if result.numbers is not None:
        click.echo(result.numbers.text())
        for warning in result.numbers.warnings:
            console.print(f"[yellow]{warning}[/yellow]")
    if result.command is not None:
        click.echo(f"Reproduce with: {result.command}")


__all__ = ["parse_axis", "parse_range", "parse_sets", "session_group", "tree_data"]
