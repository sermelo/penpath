"""Walk through the GUI on the OS's own window system and report what broke (#353).

CI's GUI tests run with ``QT_QPA_PLATFORM=offscreen``. This script does the
same things a person would, but with the native platform plugin (``windows``,
``cocoa``, ``xcb``/``wayland``), so native dialogs, fonts, the screen's scale,
``spawn`` workers and per-OS paths are exercised. Each step is timed and
recorded; screenshots of every window go into the output folder with a
``report.md`` and ``report.json``. A message box that pops up (an error) is
screenshotted and closed so the run never hangs. Exit code 1 if any step
failed or any message box appeared.

Run from the repository root (``gui`` and ``vpype`` extras installed)::

    python scripts/gui_native_check.py --out gui-check
    QT_SCALE_FACTOR=2 python scripts/gui_native_check.py --out gui-check-2x

``--installed`` first checks that penpath comes from an installed wheel, not
this checkout, and that the wheel's fonts and window icon load (CI's
``installed-wheel`` job).

Settings, recovery folders and sessions go to a temporary folder whose path
has spaces and non-ASCII characters; the user's own settings are untouched.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import sys
import tempfile
import time
import traceback
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PHOTO = ROOT / "docs" / "images" / "sources" / "owl.jpg"
DRAW_SECONDS = 1200


@dataclass
class Step:
    """One checked step."""

    name: str
    ok: bool = False
    seconds: float = 0.0
    detail: str = ""
    shots: list[str] = field(default_factory=list)


def main(argv: list[str] | None = None) -> int:  # ruff: ignore[complex-structure] (one linear walkthrough)
    """Run every step, write the report, return the exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=Path("gui-check"), help="report folder")
    parser.add_argument("--keep", action="store_true", help="keep the temporary folder")
    parser.add_argument(
        "--stable-temp",
        action="store_true",
        help="use a fixed temporary folder name, so screenshots of two runs compare (#398)",
    )
    parser.add_argument(
        "--installed",
        action="store_true",
        help="also check penpath is an installed wheel with its fonts and icon",
    )
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):  # a cp1252 console must not stop the run
        sys.stdout.reconfigure(errors="replace")
    out: Path = args.out.resolve()
    shutil.rmtree(out, ignore_errors=True)
    (out / "shots").mkdir(parents=True)

    if args.stable_temp:
        tmp = Path(tempfile.gettempdir()) / "penpath check ñ 写真"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir()
    else:
        tmp = Path(tempfile.mkdtemp(prefix="penpath check ñ 写真 "))
    os.environ["PENPATH_RECOVERY_DIR"] = str(tmp / "recovery")

    from PySide6.QtCore import QSettings, QTimer, qVersion
    from PySide6.QtGui import QFontDatabase, QGuiApplication
    from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox, QWidget

    from penpath import __version__
    from penpath.core.session import Vary
    from penpath.gui.app import application
    from penpath.gui.crop_dialog import CropDialog
    from penpath.gui.main_window import MainWindow
    from penpath.gui.mask_editor import MaskEditor
    from penpath.gui.variations import VariationsDialog

    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp / "qt"))
    app = application(["penpath"])
    steps: list[Step] = []

    def pump(seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.02)

    def wait(done: Callable[[], bool], seconds: float, what: str) -> None:
        end = time.monotonic() + seconds
        while not done():
            if time.monotonic() > end:
                raise TimeoutError(f"{what}: not done after {seconds:.0f} s")
            app.processEvents()
            time.sleep(0.05)

    def shot(widget: QWidget, name: str, step: Step, *, screen: bool = False) -> None:
        """Save the widget (or the whole screen, for native dialogs) as a PNG."""
        pump(0.8)
        path = out / "shots" / f"{len(steps) + 1:02d}_{name}.png"
        if screen:
            target = widget.screen() or QGuiApplication.primaryScreen()
            target.grabWindow(0).save(str(path))
        else:
            widget.grab().save(str(path))
        step.shots.append(path.name)

    def run(name: str, body: Callable[[Step], str | None]) -> bool:
        step = Step(name)
        start = time.monotonic()
        try:
            step.detail = body(step) or ""
            step.ok = True
        except Exception as error:  # ruff: ignore[blind-except] (every failure goes in the report)
            step.detail = f"{type(error).__name__}: {error}\n{traceback.format_exc()}"
        step.seconds = round(time.monotonic() - start, 1)
        steps.append(step)
        print(f"[{'ok' if step.ok else 'FAIL'}] {name} ({step.seconds} s)", flush=True)
        return step.ok

    dialogs: list[QDialog] = []
    popups: list[str] = []

    def close_popups() -> None:
        """Record, screenshot and close message boxes: one would block the walkthrough."""
        for widget in app.topLevelWidgets():
            if isinstance(widget, QMessageBox) and widget.isVisible():
                name = f"popup_{len(popups) + 1}.png"
                widget.grab().save(str(out / "shots" / name))
                popups.append(f"{widget.windowTitle()}: {widget.text()} ({name})")
                widget.done(0)

    watchdog = QTimer()
    watchdog.timeout.connect(close_popups)
    watchdog.start(1000)

    def run_dialog(dialog: QDialog) -> bool:
        """Show a modal dialog without blocking, let the current step act on it."""
        dialog.show()
        pump(0.5)
        dialogs.append(dialog)
        return handlers.pop(0)(dialog)

    handlers: list[Callable[[QDialog], bool]] = []
    window = MainWindow()
    window.run_dialog = run_dialog
    window.ask_leave = lambda: "discard"
    window.ask_download = lambda _models: False
    window.ask_many = lambda _count: True
    window.resize(1280, 800)
    screen = QGuiApplication.primaryScreen()
    families = set(  # after the window: the theme registers the bundled fonts
        QFontDatabase.families()
    )
    env: dict[str, Any] = {
        "penpath": __version__,
        "python": sys.version.split()[0],
        "os": platform.platform(),
        "qt": qVersion(),
        "platform_plugin": QGuiApplication.platformName(),
        "screen": f"{screen.size().width()}x{screen.size().height()}",
        "device_pixel_ratio": screen.devicePixelRatio(),
        "logical_dpi": round(screen.logicalDotsPerInch(), 1),
        "QT_SCALE_FACTOR": os.environ.get("QT_SCALE_FACTOR", ""),
        "cpus": os.cpu_count(),
        "fonts_bundled": {name: name in families for name in ("Inter", "Hanken Grotesk")},
        "temp_folder": str(tmp),
    }

    holder: dict[str, Any] = {}

    def start(step: Step) -> str:
        window.show()
        wait(window.isVisible, 10, "window shown")
        shot(window, "empty_window", step)
        return f"plugin {QGuiApplication.platformName()}"

    def open_photo(step: Step) -> str:
        folder = tmp / "fotos ñ 写真"
        folder.mkdir()
        photo = folder / "búho 写真.jpg"
        shutil.copyfile(PHOTO, photo)
        window.open_photo(photo)
        assert window.session is not None, "no session after open_photo"
        shot(window, "photo", step)
        return str(photo)

    def crop(step: Step) -> str:
        session = window.session
        assert session is not None
        before = session.active_id

        def act(dialog: QDialog) -> bool:
            assert isinstance(dialog, CropDialog)
            dialog.set_aspect("4:3")
            shot(dialog, "crop_dialog", step)
            dialog.accept()
            return True

        handlers.append(act)
        window.open_editor("crop")
        wait(
            lambda: (
                session.active_id != before and (window.task is None or not window.task.running)
            ),
            120,
            "crop step",
        )
        return f"active step {session.active_id}"

    def save_as(step: Step) -> str:
        folder = window.save_session_as(tmp / "sesiones ñ" / "búho 写真")
        holder["folder"] = folder
        assert (folder / "session.json").is_file(), "no session.json"
        assert (folder / "open.lock").is_file(), "no open.lock while open"
        shot(window, "saved", step)
        return str(folder)

    def draw(step: Step) -> str:
        node = window.use_style("flow_hatch")
        assert node is not None, "use_style refused flow_hatch"
        session = window.session
        assert session is not None
        holder["node"] = node.id
        wait(
            lambda: session.node(node.id).status in ("ready", "failed"),
            DRAW_SECONDS,
            "flow_hatch drawing",
        )
        status = session.node(node.id)
        assert status.status == "ready", f"drawing {status.status}: {status.reason}"
        window.canvas.fit()
        shot(window, "drawing_fit", step)
        window.canvas.actual_size()
        shot(window, "drawing_100", step)
        return f"node {node.id}"

    def variants(step: Step) -> str:
        session = window.session
        assert session is not None
        nodes = window.make_variations([Vary("pfm", ["contour", "edge_sketch"])], name="styles")
        assert len(nodes) == 2, f"{len(nodes)} variants made"
        holder["group"] = nodes[0].group
        wait(
            lambda: all(session.node(n.id).status in ("ready", "failed") for n in nodes),
            DRAW_SECONDS,
            "variants",
        )
        failed = [n.id for n in nodes if session.node(n.id).status != "ready"]
        assert not failed, f"variants failed: {failed}"
        shot(window, "variants", step)
        return ", ".join(n.id for n in nodes)

    def variations_dialog(step: Step) -> str:
        session = window.session
        assert session is not None
        base = session.node(holder["node"])
        dialog = VariationsDialog(
            window.inspector.field_specs(), base, keys=("pfm.settings.spacing",), parent=window
        )
        dialog.show()
        shot(dialog, "variations_dialog", step)
        dialog.close()
        return ""

    def gallery(step: Step) -> str:
        view = window.show_gallery()
        assert view is not None
        wait(lambda: sum(c.state == "ready" for c in view.cards.values()) >= 4, 600, "gallery")
        shot(view, "style_gallery", step)
        view.close()
        return f"{sum(c.state == 'ready' for c in view.cards.values())} cards drawn"

    def suggestions(step: Step) -> str:
        view = window.show_suggestions()
        assert view is not None
        wait(lambda: len(view.cards) > 0, 120, "suggestions")
        wait(lambda: all(c.state in ("ready", "failed") for c in view.cards), 600, "previews")
        failed = [c.suggestion.pfm for c in view.cards if c.state == "failed"]
        shot(view, "suggestions", step)
        view.close()
        assert not failed, failed
        return f"{len(view.cards)} suggestions drawn"

    def compare(step: Step) -> str:
        view = window.show_compare(holder["group"])
        assert view is not None
        wait(lambda: all(view.stats[i].numbers is not None for i in view.tiles), 300, "numbers")
        shot(view, "compare", step)
        view.close()
        return f"{len(view.tiles)} tiles"

    def export(step: Step) -> str:
        folder = tmp / "exportar ñ 写真"
        result = window.export_node(
            holder["node"], folder, formats=("svg", "gcode", "project"), profile="aquila"
        )
        empty = [p.name for p in result.files if not p.is_file() or p.stat().st_size == 0]
        assert len(result.files) == 3, f"{len(result.files)} files written"
        assert not empty, f"empty or missing: {empty}"
        dialog = window.ask_export(holder["node"])
        shot(dialog, "export_dialog", step)
        dialog.close()
        return ", ".join(p.name for p in result.files)

    def mask_editors(step: Step) -> str:
        for mode in ("cutout", "erase"):

            def act(dialog: QDialog, mode: str = mode) -> bool:
                assert isinstance(dialog, MaskEditor), type(dialog).__name__
                if mode == "cutout":
                    width, height = dialog.image.size
                    dialog.add_point(width / 2, height / 2)
                shot(dialog, f"{mode}_editor", step)
                dialog.reject()
                return False

            handlers.append(act)
            window.open_editor(mode)
        return ""

    def parts_window(step: Step) -> str:
        from penpath.core.resolve import resolve_pen
        from penpath.gui.parts_dialog import PartsDialog

        found: list[int] = []

        def act(dialog: QDialog) -> bool:
            assert isinstance(dialog, PartsDialog), type(dialog).__name__
            dialog.done(0)  # stop a search by the model, if it is downloaded
            wait(lambda: dialog.task is None or not dialog.task.running, 60, "stopping")
            dialog.method_box.setCurrentIndex(dialog.method_box.findData("colour"))
            task = dialog.suggest()
            assert task is not None
            wait(lambda: not task.running, 60, "the parts")
            pump(0.2)
            assert dialog.groups, dialog.status.text()
            found.append(len(dialog.groups))
            dialog.group_button.click()
            dialog.styles_button.click()
            dialog.select([0])
            dialog.set_blank()
            width, height = dialog.image.size
            dialog.set_target("new")
            dialog.set_tool("rect")
            dialog.mark_region({"kind": "rect", "box": (width // 4, 0, width // 2, height // 4)})
            assert dialog.groups[0].own
            dialog.set_pen(resolve_pen("red_fine"))
            shot(dialog, "parts_window", step)
            dialog.reject()
            return False

        handlers.append(act)
        window.open_parts()
        return f"{found[0]} parts"

    def native_file_dialog(step: Step) -> str:
        dialog = QFileDialog(window, "Open photo", str(tmp))
        dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
        closed: list[bool] = []
        dialog.finished.connect(lambda _code: closed.append(True))
        dialog.open()
        pump(2.0)
        shot(window, "native_file_dialog_screen", step, screen=True)
        QTimer.singleShot(0, dialog.reject)
        wait(lambda: bool(closed), 15, "native file dialog closing")
        return "native" if not dialog.testOption(QFileDialog.Option.DontUseNativeDialog) else ""

    def dark_theme(step: Step) -> str:
        window.set_theme("dark")
        shot(window, "dark_theme", step)
        window.set_theme("light")
        return ""

    def close_and_reopen(step: Step) -> str:
        folder: Path = holder["folder"]
        window.close()
        pump(1.0)
        assert not (folder / "open.lock").exists(), "open.lock left after closing"
        again = MainWindow()
        again.ask_leave = lambda: "discard"
        again.resize(1280, 800)
        again.show()
        problems = again.open_session(folder)
        assert not problems, f"snapshot problems: {problems}"
        session = again.session
        assert session is not None
        statuses = {n.id: n.status for n in session}
        assert statuses.get(holder["node"]) == "ready", f"statuses after reopen: {statuses}"
        again.show_node(holder["node"])
        shot(again, "reopened", step)
        holder["again"] = again
        again.close()
        pump(1.0)
        return f"{len(statuses)} steps"

    def installed(_step: Step) -> str:
        import penpath

        package = Path(penpath.__file__).resolve().parent
        assert not package.is_relative_to(ROOT / "src"), f"penpath runs from {package}"
        missing = [name for name, found in env["fonts_bundled"].items() if not found]
        assert not missing, f"bundled fonts not loaded: {missing}"
        assert not window.windowIcon().isNull(), "no window icon"
        return str(package)

    checks: list[tuple[str, Callable[[Step], str | None]]] = [
        *([("penpath is the installed wheel", installed)] if args.installed else []),
        ("start the window", start),
        ("open a photo from a non-ASCII path", open_photo),
        ("crop dialog makes a step", crop),
        ("save as into a non-ASCII folder", save_as),
        ("draw flow_hatch in a spawn worker", draw),
        ("make and draw a variant group", variants),
        ("variations dialog", variations_dialog),
        ("suggestions with previews", suggestions),
        ("style gallery drafts", gallery),
        ("compare view with plot numbers", compare),
        ("export SVG, G-code and project", export),
        ("cut-out and erase editors open", mask_editors),
        ("parts window finds parts by colour", parts_window),
        ("native file dialog opens and closes", native_file_dialog),
        ("dark theme", dark_theme),
        ("close, then reopen from the cache", close_and_reopen),
    ]
    for name, body in checks:
        if not run(name, body) and name in (
            "start the window",
            "open a photo from a non-ASCII path",
        ):
            break

    failed = [s for s in steps if not s.ok]
    report = {
        "environment": env,
        "steps": [asdict(s) for s in steps],
        "popups": popups,
        "failed": len(failed),
    }
    (out / "report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    scale = f", scale {env['QT_SCALE_FACTOR']}" if env["QT_SCALE_FACTOR"] else ""
    title = f"# penpath GUI check: {env['os']}, plugin `{env['platform_plugin']}`{scale}"
    lines = [
        title,
        "",
        f"**{len(steps) - len(failed)} of {len(steps)} steps passed.**",
        "",
        "| Step | Result | Seconds | Detail |",
        "|---|---|---|---|",
    ]
    for s in steps:
        detail = s.detail.splitlines()[0] if s.detail else ""
        lines.append(f"| {s.name} | {'ok' if s.ok else '**FAIL**'} | {s.seconds} | {detail} |")
    lines += ["", "## Environment", "", "| | |", "|---|---|"]
    lines += [f"| {key} | {value} |" for key, value in env.items()]
    if popups:
        lines += ["", "## Message boxes closed by the check", ""]
        lines += [f"- {text}" for text in popups]
    for s in failed:
        lines += ["", f"## {s.name}", "", "```", s.detail, "```"]
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"report: {out / 'report.md'}")
    app.processEvents()
    if not args.keep:
        shutil.rmtree(tmp, ignore_errors=True)
    return 1 if failed or popups else 0


if __name__ == "__main__":
    sys.exit(main())
