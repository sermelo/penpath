"""Autosave, the save prompt, crash recovery and the upgrade report in the window (#346)."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from pytestqt.qtbot import QtBot

from penpath.core.drawing.pfm_stipple import StippleSettings
from penpath.core.models import make_pfm_settings
from penpath.core.session import Session, StageCache, create_session, load_session, save_session
from penpath.core.session.recovery import LOCK_FILE, recovery_root
from penpath.gui.main_window import OPEN_KEY, MainWindow

CIRCLE = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference" / "circle.png"


def _draw(session: Session, seed: int) -> str:
    project = session.active.draft()
    project.pfm = make_pfm_settings("stipple", StippleSettings(seed=seed))
    return session.apply("draw", project, {"seed": seed}, label=f"seed {seed}").id


def _crash_lock(folder: Path) -> None:
    """Leave an open-mark of a process that has ended (as a crash would)."""
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    info = {"pid": process.pid, "host": socket.gethostname(), "since": "x", "version": "0"}
    (folder / LOCK_FILE).write_text(json.dumps(info), encoding="utf-8")


@pytest.fixture
def window(qtbot: QtBot) -> MainWindow:
    win = MainWindow(workers=1, use_vpype=False)
    qtbot.addWidget(win)
    win.show()
    return win


def _add_step(window: MainWindow, seed: int = 1) -> str:
    assert window.session is not None
    node = _draw(window.session, seed)
    window._tree_changed()  # what Apply does after adding a step
    return node


def test_an_unsaved_session_autosaves_into_a_recovery_folder(window: MainWindow) -> None:
    window.open_photo(CIRCLE)
    assert window.recovery_folder is None and not window.unsaved  # only the photo
    node = _add_step(window)
    folder = window.recovery_folder
    assert folder is not None and folder.parent == recovery_root()
    assert load_session(folder).session.node(node).label == "seed 1"
    assert (folder / LOCK_FILE).is_file() and QSettings().value(OPEN_KEY) == str(folder)
    assert window.unsaved and window.windowTitle().startswith("*circle.png (not saved)")

    window.rename_node(node, "renamed")  # every change is written at once
    assert load_session(folder).session.node(node).label == "renamed"
    window._pending = True  # a job status changed: the timer writes it
    window.session.node(node).note = "from the timer"
    window._autosave_tick()
    assert load_session(folder).session.node(node).note == "from the timer"

    window.ask_save = lambda: "cancel"
    assert not window.close()
    window.ask_save = lambda: "discard"
    assert window.close()
    assert not folder.exists() and QSettings().value(OPEN_KEY) is None


def test_save_on_close_keeps_every_step(window: MainWindow, tmp_path: Path) -> None:
    window.open_photo(CIRCLE)
    _add_step(window, 1)
    _add_step(window, 2)
    recovery = window.recovery_folder
    assert recovery is not None
    window.ask_save = lambda: "save"
    window._ask_save_as = lambda: window.save_session_as(tmp_path / "kept")  # type: ignore[method-assign]
    assert window.close()
    kept = tmp_path / "kept.penpath"
    session = load_session(kept).session
    assert [n.label for n in session] == ["circle.png", "seed 1", "seed 2"]
    assert all(
        Path(n.project.image.path).is_relative_to(kept.resolve()) for n in session if n.project
    )
    assert not recovery.exists() and not (kept / LOCK_FILE).exists()


def test_save_as_of_a_saved_session_copies_it(window: MainWindow, tmp_path: Path) -> None:
    folder = tmp_path / "a.penpath"
    session = create_session(folder, CIRCLE)
    _draw(session, 1)
    save_session(session, folder)
    window.open_session(folder)
    assert (folder / LOCK_FILE).is_file()
    copy = window.save_session_as(tmp_path / "b")
    assert len(load_session(copy).session) == 2
    assert not (folder / LOCK_FILE).exists() and (copy / LOCK_FILE).is_file()
    window.close()
    assert not (copy / LOCK_FILE).exists()


def test_restore_after_a_crash_queues_unfinished_jobs_again(
    window: MainWindow, tmp_path: Path, qtbot: QtBot
) -> None:
    folder = tmp_path / "s.penpath"
    session = create_session(folder, CIRCLE)
    node = _draw(session, 1)
    session.set_status(node, "running")
    save_session(session, folder)
    _crash_lock(folder)
    QSettings().setValue(OPEN_KEY, str(folder))

    asked: list[Path] = []
    window.ask_restore = lambda f: asked.append(f) or "restore"  # type: ignore[func-returns-value]
    assert window.offer_recovery() == folder and asked == [folder]
    assert window.recovered == [node] and window.session_folder == folder
    assert "restored after a crash; 1 job queued again" in window.statusBar().currentMessage()
    qtbot.waitUntil(lambda: window.session.node(node).status == "ready", timeout=120_000)
    window.close()
    assert window.offer_recovery() is None  # closed cleanly: nothing to restore


def test_restore_or_discard_an_unsaved_session(window: MainWindow, tmp_path: Path) -> None:
    def crashed_unsaved() -> Path:
        other = MainWindow(workers=1, use_vpype=False)
        other.open_photo(CIRCLE)
        assert other.session is not None
        _draw(other.session, 1)
        other._tree_changed()
        folder = other.recovery_folder
        assert folder is not None
        other._stop_queue()  # "crash": no clean close
        _crash_lock(folder)
        return folder

    folder = crashed_unsaved()
    window.ask_restore = lambda _f: "later"
    assert window.offer_recovery() is None and folder.exists()
    window.ask_restore = lambda _f: "restore"
    assert window.offer_recovery() == folder
    assert window.session_folder is None and window.recovery_folder == folder
    assert window.unsaved and len(window.session or []) == 2
    window.ask_save = lambda: "discard"
    window.close()

    folder = crashed_unsaved()
    window.ask_restore = lambda _f: "discard"
    assert window.offer_recovery() is None and not folder.exists()


def test_a_session_open_in_another_penpath_is_refused_unless_forced(
    window: MainWindow, tmp_path: Path
) -> None:
    from penpath.core.session import SessionError

    folder = tmp_path / "s.penpath"
    create_session(folder, CIRCLE)
    info = {"pid": 1, "host": "another-machine", "since": "x", "version": "0"}
    (folder / LOCK_FILE).write_text(json.dumps(info), encoding="utf-8")
    with pytest.raises(SessionError, match="open in another penpath"):
        window.open_session(folder)
    window.open_session(folder, force=True)
    assert window.session_folder == folder
    window.close()


def test_upgrade_report_old_results_edit_and_revert(window: MainWindow, tmp_path: Path) -> None:
    folder = tmp_path / "s.penpath"
    session = create_session(folder, CIRCLE)
    good = _draw(session, 1)
    session.checkout(session.root_id)
    bad = _draw(session, 2)
    session.checkout(session.root_id)
    other_bad = _draw(session, 3)
    session.checkout(good)
    save_session(session, folder)
    data = json.loads((folder / "session.json").read_text(encoding="utf-8"))
    data["penpath"] = "0.0.1"
    for item in data["nodes"]:
        if item["id"] in (bad, other_bad):
            item["project"]["pfm"]["settings"]["seed"] = "no longer a number"
    (folder / "session.json").write_text(json.dumps(data), encoding="utf-8")
    old_svg = tmp_path / "old.svg"
    old_svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="40mm" height="30mm" viewBox="0 0 40 30">'
        '<path d="M 5 5 L 35 5" stroke="#000" fill="none"/></svg>',
        encoding="utf-8",
    )
    cache = StageCache(folder / "cache")
    cache.put("svg", "oldkey", old_svg, suffix=".svg", node=good)
    index = json.loads((folder / "cache" / "index.json").read_text(encoding="utf-8"))
    index["entries"]["oldkey"]["version"] = "0.0.1"
    (folder / "cache" / "index.json").write_text(json.dumps(index), encoding="utf-8")

    problems = window.open_session(folder)
    assert len(problems) == 2
    assert window.canvas.source == folder / "cache" / "svg" / "oldkey.svg"  # old, shown at once
    assert window._shown == (good, True)  # replaced when the new drawing arrives
    assert "Saved with penpath 0.0.1" in window.statusBar().currentMessage()

    report = window.show_upgrade_report()
    assert report is not None and set(report.rows) == {bad, other_bad}
    assert "pfm.settings.seed" in report.rows[bad][0].text()
    report.ask_values = lambda _p: 'pfm.settings.seed = "still text"'
    assert not report.edit(window.problem(bad))  # still invalid: says why, nothing made
    assert "still not valid" in report.status.text()
    report.ask_values = lambda _p: "pfm.settings.seed = 9"
    assert report.edit(window.problem(bad))
    assert window.session.active.label == "seed 2 (repaired)"
    assert window.session.active.project.pfm.settings.seed == 9  # type: ignore[union-attr]
    assert not report.rows[bad][1].isEnabled()

    report.revert(window.problem(other_bad))
    assert window.session.active_id == window.session.root_id
    report.close()
    window.close()
