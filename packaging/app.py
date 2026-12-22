"""Start-up of the standalone app (#354): what PyInstaller turns into a program.

Without arguments it opens the GUI; with arguments it is the ``penpath``
command. The app also acts as its own ``vpype`` command, because there is no
separate one to call.
"""

from __future__ import annotations

import multiprocessing
import sys
import time
from pathlib import Path

SELF_TEST = "--self-test"
"""``penpath --self-test PHOTO FOLDER``: CI's check that a build can draw."""


def self_test(photo: Path, folder: Path) -> int:
    """Open the window, draw ``photo`` in a worker process, export it; 0 if that worked."""
    from PySide6.QtWidgets import QApplication

    from penpath.core.drawing.pfm_stipple import StippleSettings
    from penpath.core.models import make_pfm_settings
    from penpath.core.session import create_session, save_session
    from penpath.gui.app import brand
    from penpath.gui.main_window import MainWindow

    app = QApplication(sys.argv[:1])
    brand(app)
    path = folder / "self test ñ.penpath"
    session = create_session(path, photo)
    project = session.active.draft()
    project.pfm = make_pfm_settings("stipple", StippleSettings(seed=1))
    node = session.apply("draw", project, {}, label="self test")
    save_session(session, path)
    window = MainWindow(workers=1)
    window.show()
    window.open_session(path)
    window.want_full_result(node.id)
    end = time.monotonic() + 300
    while window.full_svg(node.id) is None and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.05)
    drawn = window.full_svg(node.id) is not None
    if drawn:
        window.export_node(
            node.id, folder, name="self-test", formats=["svg", "gcode"], profile="aquila"
        )
    window.close()
    app.processEvents()
    return 0 if drawn and (folder / "self-test.gcode").is_file() else 1


def main() -> None:
    """Run the GUI, the command line or vpype, by the first argument."""
    from penpath.core.output.vpype import RUN_VPYPE

    if sys.argv[1:2] == [RUN_VPYPE]:
        from vpype_cli import cli

        sys.argv = ["vpype", *sys.argv[2:]]
        cli()
    elif sys.argv[1:2] == [SELF_TEST]:
        sys.exit(self_test(Path(sys.argv[2]), Path(sys.argv[3])))
    elif len(sys.argv) > 1:
        from penpath.cli.main import main as command_line

        command_line()
    else:
        from penpath.gui.app import run

        sys.exit(run())


if __name__ == "__main__":
    multiprocessing.freeze_support()  # the GUI's workers start this program again
    main()
