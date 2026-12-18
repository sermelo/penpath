"""``penpath gui`` - open the desktop app (needs ``penpath[gui]``)."""

from __future__ import annotations

from pathlib import Path

import click

from penpath.gui.extra import GUI_EXTRA_HINT


@click.command(name="gui")
@click.argument(
    "path",
    required=False,
    type=click.Path(exists=True, path_type=Path),
)
def gui_cmd(path: Path | None) -> None:
    """Open the penpath window, optionally with PATH.

    PATH is a photo, a session folder (NAME.penpath) or a drawing (SVG, or
    G-code written by penpath gcode). Needs the optional extra:
    pip install 'penpath[gui]'.
    """
    try:
        from penpath.gui.app import run
    except ImportError as error:
        if error.name is not None and error.name.startswith("PySide6"):
            raise click.ClickException(GUI_EXTRA_HINT) from error
        raise
    raise SystemExit(run(path))
