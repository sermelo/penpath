"""Make the screenshots in docs/GUI.md (#352).

Runs the GUI offscreen on the public-domain owl photo (docs/images/sources),
builds a small session (a flow_hatch step and a group of three spacings), and
saves PNGs of the main window, a setting's help, a text being placed, a frame,
the parts window (on the olive tree photo), the suggestions, the style gallery,
the variations dialog, the compare view and the export dialog and the machine
questions into docs/images/gui/.

Needs the ``gui``, ``ml`` and ``vpype`` extras. Run from the repository root::

    QT_QPA_PLATFORM=offscreen python scripts/gui_screenshots.py

Settings and recovery folders go to a temporary folder, so the user's own
penpath settings are neither read nor changed.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OWL = ROOT / "docs" / "images" / "sources" / "owl.jpg"
OLIVE = ROOT / "docs" / "images" / "sources" / "olive_tree.jpg"
OUT = ROOT / "docs" / "images" / "gui"
SIZE = (1440, 900)
SPACING = "pfm.settings.spacing"


def main() -> int:
    """Build the session, open the window, save the screenshots."""
    tmp = Path(tempfile.mkdtemp(prefix="penpath-shots-"))
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["PENPATH_RECOVERY_DIR"] = str(tmp / "recovery")

    from PIL import Image
    from PySide6.QtCore import QPointF, QSettings
    from PySide6.QtWidgets import QApplication, QDialog, QScrollArea, QWidget

    from penpath.core.models import Pen
    from penpath.core.session import Vary, create_session, save_session, with_values
    from penpath.gui.app import application
    from penpath.gui.machine_dialog import MachineDialog
    from penpath.gui.main_window import MainWindow
    from penpath.gui.parts_dialog import PartsDialog
    from penpath.gui.theme import LIGHT
    from penpath.gui.variations import VariationsDialog

    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp / "qt"))
    app = application(["penpath"])

    def wait(done: Callable[[], bool], seconds: float = 600) -> None:
        end = time.monotonic() + seconds
        while not done():
            if time.monotonic() > end:
                raise TimeoutError("the GUI did not finish in time")
            app.processEvents()
            time.sleep(0.05)

    def settle(seconds: float = 1.5) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.02)

    def shot(widget: QWidget, name: str) -> None:
        settle()
        OUT.mkdir(parents=True, exist_ok=True)
        path = OUT / f"{name}.png"
        widget.grab().save(str(path))
        # 256 colours: a third of the size, no visible change on UI and line art.
        with Image.open(path) as picture:
            small = picture.convert("RGB").quantize(
                256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE
            )
        small.save(path, optimize=True)
        print(f"wrote docs/images/gui/{name}.png")

    folder = tmp / "owl.penpath"
    session = create_session(folder, OWL)
    project = with_values(session.active.draft(), {"pfm": "flow_hatch"})
    session.apply("draw", project, {"pfm": "flow_hatch"}, label="flow hatch")
    save_session(session, folder)

    window = MainWindow(workers=max(1, (os.cpu_count() or 2) - 1))
    window.ask_leave = lambda: "discard"
    window.resize(*SIZE)
    window.show()
    window.open_session(folder)
    live = window.session
    assert live is not None
    base = live.active_id
    wait(lambda: live.node(base).status == "ready")

    nodes = window.make_variations([Vary(SPACING, [0.6, 0.8, 1.2])], name="spacing")
    wait(lambda: all(live.node(n.id).status == "ready" for n in nodes))
    window.toggle_pin(nodes[1].id)
    window.rename_node(nodes[1].id, "spacing 0.8 (keep)")
    window.show_node(base)
    settle()
    window.canvas.actual_size()  # zoomed in enough to show single strokes
    window.canvas.zoom_by(0.7)
    width, height = window.canvas.image_size()
    window.canvas.centerOn(width * 0.5, height * 0.4)
    shot(window, "main_window")

    window.set_theme("dark")
    shot(window, "main_window_dark")
    window.set_theme("light")

    window.inspector.tabs.setCurrentIndex(window.inspector.TABS.index("Style"))
    window.inspector.forms["style"].rows[SPACING].help.setChecked(True)
    shot(window, "help")
    window.inspector.forms["style"].rows[SPACING].help.setChecked(False)

    window.inspector.tabs.setCurrentIndex(window.inspector.TABS.index("Text"))
    window.inspector.text_list.add()
    window.inspector.edit_text(
        0,
        {
            "text": "Owl",
            "font": "scripts",
            "size_mm": 34.0,
            "position": [150.0, 250.0],
            "rotation_deg": -8.0,
            "knockout_mm": 2.0,
        },
    )
    wait(lambda: window._shown == ("draft", True))
    window.canvas.fit()
    shot(window, "text")
    window.inspector.discard()

    window.inspector.edit_many({"frame": "notched"})
    window.inspector.edit_many({"frame.lines": 3, "frame.size_mm": 14.0})
    window.inspector.tabs.setCurrentIndex(window.inspector.TABS.index("Page"))
    wait(lambda: window._shown == ("draft", True))
    window.canvas.fit()
    settle()
    page = window.inspector.tabs.currentWidget()
    assert isinstance(page, QScrollArea)
    page.ensureWidgetVisible(window.inspector.forms["frame"])
    shot(window, "frame")
    window.inspector.discard()
    window.inspector.tabs.setCurrentIndex(0)

    def group_parts(dialog: QDialog) -> bool:
        assert isinstance(dialog, PartsDialog)
        dialog.show()
        dialog.suggest()
        wait(lambda: dialog.task is not None and not dialog.task.running)
        settle()
        dialog.group_button.click()
        dialog.styles_button.click()
        for points, name, look in (
            (((0.03, 0.05), (0.95, 0.1)), "sky", None),
            (((0.2, 0.4), (0.45, 0.4), (0.7, 0.4)), "tree", "flow_hatch"),
        ):
            dialog.select([])
            for x, y in points:
                dialog.click(QPointF(x * dialog.image.width, y * dialog.image.height))
            dialog.merge()
            dialog.rename(dialog.selected()[0], name)
            if look is None:
                dialog.set_blank()
            else:
                dialog.set_style(look)
                dialog.set_pen(Pen(name="green", width_mm=0.4, color="#2E7D32"))
        shot(dialog, "parts")
        return False

    parts_window = MainWindow(workers=1)
    parts_window.open_photo(OLIVE)
    parts_window.run_dialog = group_parts
    parts_window.open_parts()
    parts_window.ask_save = lambda: "discard"
    parts_window.close()

    window.checkout(live.root_id)
    suggestions = window.show_suggestions()
    assert suggestions is not None
    wait(lambda: len(suggestions.cards) == 5 and all(c.state == "ready" for c in suggestions.cards))
    shot(suggestions, "suggestions")
    suggestions.close()
    window.checkout(base)

    gallery = window.show_gallery()
    assert gallery is not None
    gallery.resize(1200, 780)
    wait(lambda: sum(1 for c in gallery.cards.values() if c.state == "ready") >= 12, 900)
    gallery.select(gallery.cards["flow_hatch"].entry)
    shot(gallery, "style_gallery")
    gallery.close()

    dialog = VariationsDialog(
        window.inspector.field_specs(),
        live.node(base),
        cost=lambda projects: window.variation_cost(projects, live.node(base)),
        keys=(SPACING,),
        palette=window.theme.palette if window.theme is not None else LIGHT,
        parent=window,
    )
    dialog.show()
    shot(dialog, "variations")
    dialog.close()

    view = window.show_compare(nodes[0].group)
    assert view is not None
    view.resize(1300, 760)
    wait(lambda: all(view.stats[i].numbers is not None for i in view.tiles), 300)
    view.zoom.setValue(250)
    shot(view, "compare")
    view.close()

    export = window.ask_export(nodes[1].id)
    shot(export, "export")
    export.close()

    machine = MachineDialog(window)
    machine.answers = {
        "type": "printer",
        "name": "my_printer",
        "firmware": "marlin",
        "bed": "220x220",
        "pen_offset": "-22.7,-28.6",
    }
    machine.page = 2  # the pen
    machine._show_page()
    shot(machine, "machine")
    machine.close()

    window.close()
    QApplication.processEvents()
    return 0


if __name__ == "__main__":
    sys.exit(main())
