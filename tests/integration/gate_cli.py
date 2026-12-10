"""Run ``penpath convert`` the way every quality gate does."""

from __future__ import annotations

from typing import TYPE_CHECKING

from click.testing import CliRunner

from penpath.cli.main import main

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from click.testing import Result


def run_gate_convert(image: Path, output: Path, args: Sequence[str], *, config_dir: Path) -> Result:
    """Convert ``image`` to ``output`` through the real CLI for a gate.

    Gates measure the algorithm itself, so the ink coverage cap is turned off
    (``--max-coverage 1``; it has its own tests), and the user's config is
    replaced by an empty one under ``config_dir``.

    Parameters
    ----------
    image, output : Path
        Source image and SVG to write.
    args : Sequence[str]
        Further ``convert`` arguments (PFM, paper, pen, seed, ...).
    config_dir : Path
        Folder that holds the isolated ``config`` directory.

    Returns
    -------
    click.testing.Result
        The CLI result; callers check ``exit_code``.
    """
    return CliRunner().invoke(
        main,
        ["convert", "--max-coverage", "1", str(image), "-o", str(output), *args],
        env={"XDG_CONFIG_HOME": str(config_dir / "config")},
    )
