"""Main CLI entry point for penpath."""

import click

from penpath import __version__
from penpath.cli.commands.compare import compare_cmd
from penpath.cli.commands.config_cmd import config_group
from penpath.cli.commands.convert import convert_cmd
from penpath.cli.commands.cutout import cutout_cmd
from penpath.cli.commands.depth import depth_cmd
from penpath.cli.commands.erase import erase_cmd
from penpath.cli.commands.evaluate import evaluate_cmd
from penpath.cli.commands.gcode import gcode_cmd
from penpath.cli.commands.gui import gui_cmd
from penpath.cli.commands.info import info_group
from penpath.cli.commands.machine import machine_group
from penpath.cli.commands.parts import parts_cmd
from penpath.cli.commands.preview import preview_cmd
from penpath.cli.commands.session import session_group
from penpath.cli.commands.suggest import suggest_cmd
from penpath.cli.commands.text import text_cmd
from penpath.cli.commands.upscale import upscale_cmd


@click.group(
    context_settings={"help_option_names": ["-h", "--help"]},
    invoke_without_command=True,
)
@click.version_option(version=__version__, prog_name="penpath")
@click.pass_context
def main(ctx: click.Context) -> None:
    """Penpath - A CLI tool for generating pen plotter paths."""
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


main.add_command(compare_cmd)
main.add_command(config_group)
main.add_command(convert_cmd)
main.add_command(cutout_cmd)
main.add_command(parts_cmd)
main.add_command(upscale_cmd)
main.add_command(depth_cmd)
main.add_command(erase_cmd)
main.add_command(evaluate_cmd)
main.add_command(gcode_cmd)
main.add_command(gui_cmd)
main.add_command(info_group)
main.add_command(machine_group)
main.add_command(preview_cmd)
main.add_command(session_group)
main.add_command(suggest_cmd)
main.add_command(text_cmd)


if __name__ == "__main__":
    main()
