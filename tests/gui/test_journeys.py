"""Whole journeys through the window, as a person makes them (#398).

The other GUI tests check one widget or one action. These chain them: open a
photo, choose a style, try variations, compare, export, save, reopen and
export again; or undo, redo and disable a step, then export. Each journey ends
by checking the files a person would plot.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from pytestqt.qtbot import QtBot

from penpath.core import load_profile
from penpath.core.session import Vary
from penpath.gui.main_window import MainWindow

CIRCLE = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference" / "circle.png"
DRAW_MS = 180_000
FORMATS = ("svg", "gcode", "project")


def _window(qtbot: QtBot) -> MainWindow:
    win = MainWindow(workers=1, use_vpype=False)
    qtbot.addWidget(win)
    win.ask_leave = lambda: "discard"
    win.show()
    return win


def _drawn(window: MainWindow, qtbot: QtBot, node_id: str) -> Path:
    """Wait for a node's full drawing; return its SVG."""
    window.want_full_result(node_id)
    try:
        qtbot.waitUntil(lambda: window.full_svg(node_id) is not None, timeout=DRAW_MS)
    except Exception as error:  # say where the node got stuck
        session = window.session
        status = session.node(node_id).status if session is not None else "no session"
        message = window.statusBar().currentMessage()
        shown = f"{node_id} not drawn: status {status!r}, status bar {message!r}"
        raise AssertionError(shown) from error
    svg = window.full_svg(node_id)
    assert svg is not None
    return svg


def _export(window: MainWindow, qtbot: QtBot, node_id: str, folder: Path) -> dict[str, bytes]:
    _drawn(window, qtbot, node_id)
    result = window.export_node(node_id, folder, name="plot", formats=FORMATS, profile="aquila")
    assert len(result.files) == 3
    return {p.suffix: p.read_bytes() for p in result.files}


def test_photo_style_variations_compare_export_save_reopen_export(
    qtbot: QtBot, tmp_path: Path
) -> None:
    window = _window(qtbot)
    window.open_photo(CIRCLE)
    node = window.use_style("stipple")
    assert node is not None
    _drawn(window, qtbot, node.id)

    variants = window.make_variations([Vary("pfm.settings.seed", [1, 2])], name="seeds")
    assert len(variants) == 2
    session = window.session
    assert session is not None
    assert session.active_id == node.id  # variations don't move the active step
    qtbot.waitUntil(
        lambda: all(session.node(v.id).status == "ready" for v in variants), timeout=DRAW_MS
    )

    compare = window.show_compare(f"group:{variants[0].group}")
    assert compare is not None
    assert set(compare.tiles) == {v.id for v in variants}
    qtbot.waitUntil(
        lambda: all(compare.stats[i].numbers is not None for i in compare.tiles), timeout=60_000
    )
    inks = {compare.stats[i].numbers.ink_mm for i in compare.tiles}  # type: ignore[union-attr]
    assert len(inks) == 2  # two seeds, two drawings
    compare.close()

    first = _export(window, qtbot, node.id, tmp_path / "first")
    folder = window.save_session_as(tmp_path / "session ñ")
    window.close()
    assert not (folder / "open.lock").exists()

    again = _window(qtbot)
    assert again.open_session(folder) == []
    reopened = again.session
    assert reopened is not None
    assert reopened.active_id == node.id
    assert {v.id for v in variants} <= {n.id for n in reopened}
    # The drawing comes from the session's cache: the same files as before.
    second = _export(again, qtbot, node.id, tmp_path / "second")
    # The project file records when it was written and the photo's new place.
    assert second[".svg"] == first[".svg"]
    assert second[".gcode"] == first[".gcode"]
    again.close()


def test_undo_redo_disable_then_export_matches_a_direct_drawing(
    qtbot: QtBot, tmp_path: Path
) -> None:
    window = _window(qtbot)
    window.open_photo(CIRCLE)
    session = window.session
    assert session is not None
    root = session.root_id
    dots = window.use_style("stipple")
    assert dots is not None
    lines = window.use_style("hatch")
    assert lines is not None
    assert lines.parent == dots.id

    window.undo()
    assert session.active_id == dots.id
    window.undo()
    assert session.active_id == root
    window.redo()
    window.redo()
    assert session.active_id == lines.id

    replayed = window.disable(dots.id)
    assert replayed.parent == root
    assert replayed.project is not None and replayed.project.pfm.pfm_type == "hatch"
    assert session.node(lines.id).id == lines.id  # the original branch is kept
    via_disable = _export(window, qtbot, replayed.id, tmp_path / "disabled")
    window.close()

    direct = _window(qtbot)
    direct.open_photo(CIRCLE)
    straight = direct.use_style("hatch")
    assert straight is not None
    plain = _export(direct, qtbot, straight.id, tmp_path / "direct")
    # The project files name their own steps; the drawing and G-code must match.
    assert plain[".svg"] == via_disable[".svg"]
    assert plain[".gcode"] == via_disable[".gcode"]
    direct.close()


def test_a_step_draws_the_same_after_its_cache_is_gone(qtbot: QtBot, tmp_path: Path) -> None:
    """A style button's step (seed left at "auto") is drawn again identically (#408).

    The session is saved and closed, its cache folder deleted (another
    computer, a cleared cache), then reopened: the step is drawn from scratch.
    """
    window = _window(qtbot)
    window.open_photo(CIRCLE)
    node = window.use_style("stipple")
    assert node is not None and node.project is not None
    assert node.project.pfm.settings.seed is not None  # type: ignore[union-attr]
    first = _export(window, qtbot, node.id, tmp_path / "first")
    folder = window.save_session_as(tmp_path / "session")
    window.close()
    shutil.rmtree(folder / "cache")

    again = _window(qtbot)
    assert again.open_session(folder) == []
    assert again.full_svg(node.id) is None  # nothing cached: drawn again
    second = _export(again, qtbot, node.id, tmp_path / "second")
    assert second[".svg"] == first[".svg"]
    assert second[".gcode"] == first[".gcode"]
    again.close()


def test_a_journey_export_is_safe_to_plot(qtbot: QtBot, tmp_path: Path) -> None:
    """The exported G-code passes the safety replay: inside the bed, pen up at the end."""
    from gcode_safety import check_plot

    window = _window(qtbot)
    window.open_photo(CIRCLE)
    node = window.use_style("contour")
    assert node is not None
    files = _export(window, qtbot, node.id, tmp_path / "out")
    assert check_plot(files[".gcode"].decode("utf-8"), load_profile("aquila")) == []
    window.close()
