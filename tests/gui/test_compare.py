"""Compare view: grid, numbers, sort, likeness, two at a time, export, sheet, resolve (#349)."""

from __future__ import annotations

import importlib
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from PySide6.QtCore import QSettings
from pytestqt.qtbot import QtBot

from penpath.core.session import Vary, create_session, save_session, with_values
from penpath.core.session.export import ExportError, PlotNumbers
from penpath.gui.compare import BatchExportDialog, CompareView, TileStats, sort_ids
from penpath.gui.export import PROFILE_KEY
from penpath.gui.main_window import MainWindow

CIRCLE = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference" / "circle.png"
SEED = "pfm.settings.seed"


@pytest.fixture(autouse=True)
def _no_profile() -> None:
    QSettings().remove(PROFILE_KEY)  # plot numbers without a machine: no G-code to make


@pytest.fixture
def window(qtbot: QtBot, tmp_path: Path) -> MainWindow:
    folder = tmp_path / "s.penpath"
    session = create_session(folder, CIRCLE)
    project = with_values(session.active.draft(), {"pfm": "stipple", SEED: 7})
    session.apply("draw", project, {"pfm": "stipple"}, label="stipple")
    save_session(session, folder)
    win = MainWindow(workers=2, use_vpype=False)
    qtbot.addWidget(win)
    win.open_session(folder)
    win.ask_leave = lambda: "discard"
    return win


def _group(window: MainWindow, qtbot: QtBot, seeds: list[int]) -> tuple[str, list[str]]:
    nodes = window.make_variations([Vary(SEED, seeds)], name="seeds")
    session = window.session
    assert session is not None
    qtbot.waitUntil(
        lambda: all(session.node(n.id).status == "ready" for n in nodes), timeout=120_000
    )
    return nodes[0].group or "", [n.id for n in nodes]


def _view(window: MainWindow, source: str) -> CompareView:
    view = window.show_compare(source)
    assert view is not None
    return view


def _numbers_in(view: CompareView, qtbot: QtBot) -> None:
    qtbot.waitUntil(
        lambda: all(view.stats[i].numbers is not None for i in view.tiles), timeout=60_000
    )


def test_sort_keys() -> None:
    stats = {
        "a": TileStats(PlotNumbers(300, 0, 5, 9, ("black",)), 0.2),
        "b": TileStats(PlotNumbers(100, 0, 7, 3, ("black",)), 0.6),
        "c": TileStats(),
    }
    labels = {"a": "Zed", "b": "alpha", "c": "mid"}
    ids = ["a", "b", "c"]
    assert sort_ids(ids, labels, stats, "order") == ids
    assert sort_ids(ids, labels, stats, "label") == ["b", "c", "a"]
    assert sort_ids(ids, labels, stats, "ink") == ["b", "a", "c"]  # unknown last
    assert sort_ids(ids, labels, stats, "lifts") == ["a", "b", "c"]
    assert sort_ids(ids, labels, stats, "likeness") == ["b", "a", "c"]  # best first
    assert sort_ids(ids, labels, stats, "time") == ids  # no profile: nothing known


def test_group_tiles_show_numbers_and_sort(window: MainWindow, qtbot: QtBot) -> None:
    group, ids = _group(window, qtbot, [1, 2, 3])
    view = _view(window, f"group:{group}")
    assert view.source.currentText() == "Group: seeds"
    assert list(view.tiles) == ids and view.resolve_button.isEnabled()
    _numbers_in(view, qtbot)
    for node_id in ids:
        tile = view.tiles[node_id]
        assert "lifts" in tile.info.text() and not tile.view.item.pixmap().isNull()
        assert not tile.buttons["cancel"].isVisibleTo(tile)
    view.sort.setCurrentIndex(view.sort.findData("strokes"))
    strokes = [view.stats[i].numbers.strokes for i in view.ordered_ids()]  # type: ignore[union-attr]
    assert strokes == sorted(strokes)
    view.zoom.setValue(200)
    assert {tile.view.zoom for tile in view.tiles.values()} == {2.0}


def test_sources_pinned_and_everything(window: MainWindow, qtbot: QtBot) -> None:
    session = window.session
    assert session is not None
    _group(window, qtbot, [1, 2])
    view = _view(window, "pinned")
    assert view.tiles == {}
    assert view.empty.isVisibleTo(view)
    window.toggle_pin(session.active_id)
    view.refresh()
    assert list(view.tiles) == [session.active_id]
    view.show_source("all")
    assert len(view.tiles) == 3  # stipple + 2 variants (the photo is not a drawing)
    assert not view.resolve_button.isEnabled()


def test_likeness_on_demand(
    window: MainWindow, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    evaluate_module = importlib.import_module("penpath.core.evaluate")
    scores = iter([0.3, 0.7])
    monkeypatch.setattr(
        evaluate_module, "evaluate", lambda *a, **k: SimpleNamespace(likeness=next(scores))
    )
    group, ids = _group(window, qtbot, [1, 2])
    view = _view(window, f"group:{group}")
    _numbers_in(view, qtbot)
    assert view.score_likeness() == 2
    qtbot.waitUntil(lambda: all(view.stats[i].likeness is not None for i in ids), timeout=30_000)
    assert {view.stats[i].likeness for i in ids} == {0.3, 0.7}
    assert "likeness 0." in view.tiles[ids[0]].info.text()
    view.sort.setCurrentIndex(view.sort.findData("likeness"))
    assert view.stats[view.ordered_ids()[0]].likeness == 0.7
    assert view.score_likeness() == 0  # cached


def test_two_at_a_time(window: MainWindow, qtbot: QtBot) -> None:
    group, ids = _group(window, qtbot, [1, 2])
    view = _view(window, f"group:{group}")
    assert not view.two_button.isEnabled()
    for node_id in ids:
        view.tiles[node_id].check.setChecked(True)
    assert view.two_button.isEnabled() and view.selected() == ids
    two = view.compare_two()
    assert two is not None
    assert not two.picture.pictures[0].isNull() and not two.picture.pictures[1].isNull()
    two.slider.setValue(30)
    assert two.picture.split == pytest.approx(0.3)
    two.flicker.setChecked(True)
    assert two.picture.split == 1.0 and two.timer.isActive()
    two._swap()
    assert two.picture.split == 0.0
    two.flicker.setChecked(False)
    assert two.picture.split == pytest.approx(0.3)


def test_export_selected_with_a_pattern(window: MainWindow, qtbot: QtBot, tmp_path: Path) -> None:
    group, ids = _group(window, qtbot, [1, 2])
    view = _view(window, f"group:{group}")
    view.select_all.setChecked(True)
    out = tmp_path / "out"

    def accept(dialog: object) -> bool:
        assert isinstance(dialog, BatchExportDialog)
        assert dialog.names.text() == "01_seed=1, 02_seed=2"
        dialog.pattern.setText("{nope}")
        assert not dialog.ok.isEnabled()
        dialog.pattern.setText("{group}_{n}")
        dialog.formats["project"].setChecked(True)
        dialog.folder.setText(str(out))
        return True

    view.run_dialog = accept  # type: ignore[assignment]
    results = view.ask_export_selected()
    assert sorted(p.name for p in out.iterdir()) == [
        "seeds_1.svg",
        "seeds_1.yaml",
        "seeds_2.svg",
        "seeds_2.yaml",
    ]
    assert len(results) == 2 and "wrote 4 file(s)" in view.status.text()
    assert view.export_selected(ids, out, pattern="{group}_{n}") == []  # names taken now
    assert "exists" in view.status.text()


def test_contact_sheet(window: MainWindow, qtbot: QtBot, tmp_path: Path) -> None:
    group, _ids = _group(window, qtbot, [1, 2, 3, 4])
    view = _view(window, f"group:{group}")
    _numbers_in(view, qtbot)
    target = tmp_path / "sheet.png"
    view.ask_sheet_path = lambda: target
    assert view.ask_contact_sheet() == target
    with Image.open(target) as sheet:
        assert sheet.width > sheet.height  # 3 columns, 2 rows of square tiles


def test_resolve_group_keeps_pinned(window: MainWindow, qtbot: QtBot) -> None:
    session = window.session
    assert session is not None
    group, ids = _group(window, qtbot, [1, 2, 3])
    view = _view(window, f"group:{group}")
    view.tiles[ids[1]].buttons["pin"].click()
    assert session.node(ids[1]).pinned
    asked: list[tuple[int, int]] = []
    view.ask_resolve = lambda kept, deleted: asked.append((kept, deleted)) or False  # type: ignore[assignment,func-returns-value]
    assert view.resolve() == [] and len(session) == 5
    view.ask_resolve = lambda kept, deleted: True
    deleted = view.resolve()
    assert asked == [(1, 2)] and sorted(deleted) == sorted([ids[0], ids[2]])
    assert [n.id for n in session if n.group == group] == [ids[1]]
    assert view.source.currentText() == "Group: seeds (resolved)"
    assert not view.resolve_button.isEnabled()


def test_tile_actions(window: MainWindow, qtbot: QtBot) -> None:
    session = window.session
    assert session is not None
    group, ids = _group(window, qtbot, [1, 2])
    view = _view(window, f"group:{group}")
    view.tiles[ids[1]].buttons["focus"].click()
    assert session.active_id == ids[1]
    exported = []
    window.ask_export = lambda node_id=None: exported.append(node_id)  # type: ignore[assignment,method-assign,misc]
    view.tiles[ids[0]].buttons["export"].click()
    assert exported == [ids[0]]
    window.run_dialog = lambda dialog: False  # type: ignore[assignment]
    view.tiles[ids[0]].buttons["vary"].click()  # opens the variations dialog (cancelled)
    window.retry_node = lambda node_id: exported.append(f"retry {node_id}")  # type: ignore[method-assign]
    view.tiles[ids[0]].buttons["retry"].click()
    assert exported[-1] == f"retry {ids[0]}"


def test_node_menu_and_view_menu_open_it(window: MainWindow, qtbot: QtBot) -> None:
    group, ids = _group(window, qtbot, [1, 2])
    menu = window.node_actions(ids[0])
    next(a for a in menu.actions() if a.text() == "Compare group...").trigger()
    assert window.compare is not None and window.compare.group_id() == group
    window.compare.close()
    assert window.compare is None
    window.compare_action.trigger()
    assert window.compare is not None


def test_closing_the_window_stops_the_compare_view_first(
    window: MainWindow, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window waits for a likeness being scored: it reads files in the cache (#430)."""
    group, _ = _group(window, qtbot, [1])
    view = _view(window, f"group:{group}")
    _numbers_in(view, qtbot)
    reading, finished = threading.Event(), threading.Event()

    def slow_likeness(*args: object, **kwargs: object) -> None:
        reading.set()
        time.sleep(0.5)
        finished.set()
        raise ExportError("not scored")

    monkeypatch.setattr("penpath.gui.compare.likeness_of", slow_likeness)
    assert view.score_likeness() == 1
    assert reading.wait(30)
    window.close()
    assert finished.is_set()
    assert window.compare is None
