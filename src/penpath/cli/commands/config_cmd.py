"""Config command group for penpath."""

import os
import shlex
import shutil
import subprocess
from pathlib import Path

import click

from penpath.cli.config import Config, get_config_path, load_config, save_config


def _editor_argv(editor: str) -> list[str]:
    """Split a ``VISUAL``/``EDITOR`` value into the command and its arguments.

    ``EDITOR="code --wait"`` must run ``code`` with ``--wait``. On Windows the
    quotes around a path with spaces are kept by the non-POSIX split, so one
    matching pair is stripped here instead of being passed to the program.
    """
    if os.name != "nt":
        return shlex.split(editor)
    argv = shlex.split(editor, posix=False)
    return [part[1:-1] if len(part) > 1 and part[0] == part[-1] == '"' else part for part in argv]


def _resolve_program(program: str) -> str:
    """Return the path Windows should start for ``program``.

    Without a shell, Windows only finds ``.exe`` files on ``PATH``, but most
    editor launchers are ``.cmd`` shims (VS Code's ``code.cmd``, ``subl``).
    ``shutil.which`` honours ``PATHEXT`` and finds them. Elsewhere the OS
    searches ``PATH`` itself, so the name is kept as it is.
    """
    if os.name != "nt":
        return program
    return shutil.which(program) or program


@click.group(name="config")
def config_group() -> None:
    """Manage penpath configuration."""


@config_group.command(name="show")
@click.option("--path", type=click.Path(path_type=str), help="Path to config file")
def config_show(path: str | None) -> None:
    """Show the current configuration."""
    config_path = path or str(get_config_path())
    config = load_config(Path(config_path) if path else None)

    click.echo(f"Config file: {config_path}")
    click.echo(f"Exists: {Path(config_path).exists()}")
    click.echo("")
    click.echo(f"Default pen: {config.default_pen}")
    click.echo(f"Default paper: {config.default_paper}")
    click.echo(f"Output dir: {config.output_dir}")
    click.echo("")
    click.echo("Pens:")
    for name, pen in config.pens.items():
        click.echo(f"  {name}: width={pen.width}mm, color={pen.color}, opacity={pen.opacity}")
    click.echo("")
    click.echo("Papers:")
    for name, paper in config.papers.items():
        click.echo(f"  {name}: {paper.width}x{paper.height}mm, margin={paper.margin}mm")


@config_group.command(name="init")
@click.option("--force", "-f", is_flag=True, help="Overwrite existing config file")
@click.option("--path", type=click.Path(path_type=str), help="Path to config file")
def config_init(force: bool, path: str | None) -> None:
    """Initialize a new configuration file with defaults."""
    config_path = Path(path) if path else get_config_path()

    if config_path.exists() and not force:
        click.confirm(f"Config file {config_path} exists. Overwrite?", abort=True)

    config_path.parent.mkdir(parents=True, exist_ok=True)
    save_config(Config(), config_path)
    click.echo(f"Created config file at {config_path}")


@config_group.command(name="edit")
@click.option("--path", type=click.Path(path_type=str), help="Path to config file")
def config_edit(path: str | None) -> None:
    """Open the configuration file in the default editor."""
    config_path = Path(path) if path else get_config_path()

    if not config_path.exists():
        click.confirm(f"Config file {config_path} does not exist. Create it?", abort=True)
        config_path.parent.mkdir(parents=True, exist_ok=True)
        save_config(Config(), config_path)

    editor = (
        os.environ.get("VISUAL")
        or os.environ.get("EDITOR")
        or ("notepad" if os.name == "nt" else "vi")
    )
    try:
        argv = _editor_argv(editor)
    except ValueError as e:
        click.echo(
            f"VISUAL/EDITOR could not be read ({e}): {editor}. Check its quotes.",
            err=True,
        )
        raise click.Abort from None
    if not argv:
        click.echo(
            "VISUAL/EDITOR is empty. Set it to an editor command, such as 'code --wait'.",
            err=True,
        )
        raise click.Abort
    try:
        subprocess.run([_resolve_program(argv[0]), *argv[1:], str(config_path)], check=True)
    except subprocess.CalledProcessError as e:
        click.echo(f"Editor exited with code {e.returncode}", err=True)
        raise click.Abort from e
    except FileNotFoundError:
        click.echo(
            f"Editor '{argv[0]}' not found. Set the VISUAL or EDITOR environment variable.",
            err=True,
        )
        raise click.Abort from None

    click.echo(f"Edited config file at {config_path}")


@config_group.command(name="path")
def config_path() -> None:
    """Show the path to the configuration file."""
    click.echo(str(get_config_path()))


__all__ = ["config_group"]
