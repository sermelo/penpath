"""History, undo/redo, node actions and jobs in the window (#343)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from penpath.core.drawing.pfm_stipple import StippleSettings
from penpath.core.models import make_pfm_settings
from penpath.core.session import Session, SessionError, create_session, save_session
from penpath.gui.history import PIN_MARK, diff_lines, status_text
from penpath.gui.main_window import MainWindow, parse_values

CIRCLE = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference" / "circle.png"


def _draw(session: Session, seed: int, label: str) -> str:
    project = session.active.draft()
    project.pfm = make_pfm_settings("stipple", StippleSettings(seed=seed))
    return session.apply("draw", project, {"seed": seed}, label=label).id


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """A session: root -> a (seed 1) -> b (seed 2); root -> c (seed 3)."""
    path = tmp_path / "s.penpath"
    session = create_session(path, CIRCLE)
    _draw(session, 1, "a")
    _draw(session, 2, "b")
    session.checkout(session.root_id)
    _draw(session, 3, "c")
    session.checkout("n2")
    save_session(session, path)
    return path


@pytest.fixture
def window(qtbot: QtBot) -> MainWindow:
    win = MainWindow(workers=1, use_vpype=False)
    qtbot.addWidget(win)
    win.show()
    return win


def _labels(window: MainWindow) -> dict[str, str]:
    """Node id -> (label, status) as shown."""
    out = {}
    for node_id in [n.id for n in window.session or []]:
        item = window.history.item(node_id)
        assert item is not None
        out[node_id] = f"{item.text(0)}|{item.text(1)}"
    return out


def test_selecting_a_drawing_step_computes_draft_then_full_and_shows_it(
    window: MainWindow, folder: Path, qtbot: QtBot
) -> None:
    window.open_session(folder)
    assert window.session is not None and window.session.active.label == "a"
    qtbot.waitUntil(lambda: window.session.active.status == "ready", timeout=120_000)
    qtbot.waitUntil(lambda: window._shown == ("n2", False), timeout=10_000)
    assert window.canvas.source is not None and window.canvas.source.suffix == ".svg"
    assert window.canvas.layers  # a drawing, not the photo
    assert _labels(window)["n2"] == "a|ready"
    tooltip = window.history.item("n2").toolTip(0)
    assert "<img" in tooltip and "pfm.pfm_type" in tooltip and "more" in tooltip

    window.checkout("n1")  # the photo: nothing to compute
    assert window.canvas.source is None
    window.redo()
    assert window.session.active_id == "n2"
    assert window._shown == ("n2", False)  # cached: shown at once
    window.close()


def test_undo_redo_and_breadcrumb(window: MainWindow, folder: Path) -> None:
    window.open_session(folder)
    window.checkout("n3")
    crumb = window.history.breadcrumb.text()
    assert crumb.count("<a href") == 2 and "<b>b</b>" in crumb
    window.undo()
    assert window.session is not None and window.session.active_id == "n2"
    window.undo()
    window.undo()  # at the root: stays
    assert window.session.active_id == "n1"
    window.redo()
    window.redo()
    assert window.session.active_id == "n3"
    window.history.breadcrumb.linkActivated.emit("n1")
    assert window.session.active_id == "n1"
    assert window.history.tree.currentItem().text(0) == "circle.png"
    window.close()


def test_rename_note_pin_and_the_menu(window: MainWindow, folder: Path) -> None:
    window.open_session(folder)
    window.rename_node("n2", "first try")
    window.set_note("n2", "too dark")
    window.toggle_pin("n2")
    assert _labels(window)["n2"].startswith(PIN_MARK + "first try|")
    assert "too dark" in window.history.item("n2").toolTip(0)
    texts = [a.text() for a in window.node_actions("n2").actions() if a.text()]
    assert texts[:3] == ["Rename...", "Note...", "Unpin"]
    assert "Delete branch (2 steps)..." in texts
    root_menu = {a.text(): a.isEnabled() for a in window.node_actions("n1").actions()}
    assert root_menu["Delete branch (4 steps)..."] is False
    assert root_menu["Disable step"] is False
    window.close()


def test_edit_as_branch_disable_and_delete(window: MainWindow, folder: Path) -> None:
    window.open_session(folder)
    session = window.session
    assert session is not None
    base = window.edit_as_branch("n2", {"pfm.settings.seed": 9})
    assert base.parent == "n1"
    assert len(session) == 6  # sibling of a, and b replayed under it
    assert window.history.tree.topLevelItem(0).childCount() == 3

    with pytest.raises(SessionError):
        window.edit_as_branch("n2", {"pfm.settings.no_such_thing": 1})

    window.disable("n2")
    assert len(session) == 7  # b replayed onto the root

    window.toggle_pin("n3")
    with pytest.raises(SessionError, match="pinned"):
        window.delete_branch("n2")
    deleted = window.delete_branch("n2", force=True)
    assert deleted == ["n2", "n3"]
    assert window.history.item("n2") is None
    window.close()


def test_jobs_menu_cancel_and_retry(window: MainWindow, folder: Path, qtbot: QtBot) -> None:
    window.open_session(folder)
    window.checkout("n4")
    window._fill_jobs()
    texts = [a.text() for a in window.jobs_menu.actions()]
    assert any(t.startswith("Cancel c") for t in texts), texts
    assert window.jobs_button.text().startswith("Jobs (")
    window.cancel_node("n1")  # everything below the root
    qtbot.waitUntil(lambda: window.queue is not None and not window.queue.pending(), timeout=30_000)
    session = window.session
    assert session is not None
    stopped = [n.id for n in session if n.status == "cancelled"]
    assert stopped
    window._fill_jobs()
    menus = [a.text() for a in window.jobs_menu.actions()]
    assert any(m.endswith(": cancelled") for m in menus)
    window.retry_node(stopped[0])
    qtbot.waitUntil(lambda: session.node(stopped[0]).status == "ready", timeout=120_000)
    assert session.node(stopped[0]).reason is None
    assert window.history.item(stopped[0]).text(1) == "ready"
    window.close()


def test_closing_saves_and_stops_the_workers(window: MainWindow, folder: Path) -> None:
    window.open_session(folder)
    window.rename_node("n4", "renamed")
    queue = window.queue
    window.close()
    assert window.queue is None and queue is not None
    from penpath.core.session import load_session

    assert load_session(folder).session.node("n4").label == "renamed"
    QApplication.processEvents()


def test_helpers() -> None:
    assert parse_values("pfm.settings.seed = 3\n# note\n\nimage.levels = [1, 2]\nx = true") == {
        "pfm.settings.seed": 3,
        "image.levels": [1, 2],
        "x": True,
    }
    with pytest.raises(SessionError, match="line 1"):
        parse_values("no equals sign")
    session = Session.__new__(Session)
    del session
    from penpath.core.resolve import build_project

    s = Session(build_project(CIRCLE))
    node = s.apply("draw", s.active.draft(), {}, label="x")
    node.status = "running"
    assert status_text(node, "Drawing") == "running: Drawing"
    assert status_text(node) == "running"
    assert diff_lines(s, node.id) == []
