"""The GUI keeps a session's cache/ within its limit (#377)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from penpath.gui.main_window import MainWindow

CIRCLE = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference" / "circle.png"


def _dispose(win: MainWindow) -> None:
    """Close and delete a window now, so later tests don't find it among the top levels."""
    win.close()
    win.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture
def window(qapp: QApplication, tmp_path: Path) -> Iterator[MainWindow]:
    win = MainWindow()
    win.open_photo(CIRCLE)
    win.save_session_as(tmp_path / "circle")
    yield win
    _dispose(win)


def _fill(window: MainWindow) -> str:
    """Two old results of deleted nodes, then one of the active node; returns its id."""
    assert window.queue is not None and window.session is not None
    cache = window.queue.cache
    cache.put("svg", "old", b"x" * 1000, suffix=".svg", node="gone1")
    cache.put("svg", "newer", b"x" * 1000, suffix=".svg", node="gone2")
    active = window.session.active_id
    cache.put("svg", "active", b"x" * 1000, suffix=".svg", node=active)
    return active


def _wait(window: MainWindow) -> None:
    if window._cleaning is not None:
        window._cleaning.join(10)


def test_saving_brings_the_cache_down_to_its_limit(window: MainWindow) -> None:
    _fill(window)
    assert window.queue is not None
    cache = window.queue.cache
    cache.limit_bytes = 2500
    window.save()
    _wait(window)
    assert "old" not in cache
    assert "newer" in cache and "active" in cache
    assert not (cache.folder / "svg" / "old.svg").exists()


def test_protected_results_survive_even_above_the_limit(window: MainWindow) -> None:
    _fill(window)
    assert window.queue is not None
    window.queue.cache.limit_bytes = 0
    window.save()
    _wait(window)
    assert list(window.queue.cache._entries) == ["active"]


def test_closing_cleans_and_keeps_the_protected_results(window: MainWindow) -> None:
    _fill(window)
    assert window.queue is not None and window.session_folder is not None
    folder = window.session_folder
    window.queue.cache.limit_bytes = 1500
    window.close()
    files = sorted(p.name for p in (folder / "cache" / "svg").iterdir())
    assert files == ["active.svg"]


def test_clear_cache_asks_with_the_size_then_keeps_only_protected(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fill(window)
    asked: list[int] = []
    monkeypatch.setattr(MainWindow, "_ask_clear", lambda self, size: asked.append(size) or False)
    assert window.ask_clear_cache() is None
    assert asked == [2000]
    assert window.queue is not None and len(window.queue.cache) == 3

    monkeypatch.setattr(MainWindow, "_ask_clear", lambda self, size: True)
    thread = window.ask_clear_cache()
    assert thread is not None
    thread.join(10)
    assert list(window.queue.cache._entries) == ["active"]
    assert "Clearing 2.0 kB" in window.statusBar().currentMessage()
    # Nothing left to free: no question.
    monkeypatch.setattr(MainWindow, "_ask_clear", lambda self, size: pytest.fail("asked"))
    assert window.ask_clear_cache() is None


def test_deleting_a_branch_cleans_too(window: MainWindow, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int | None] = []
    monkeypatch.setattr(
        MainWindow, "clean_cache", lambda self, **kw: calls.append(kw.get("limit_bytes"))
    )
    session = window.session
    assert session is not None
    child = session.apply("draw", session.active.project)
    window.delete_branch(child.id)
    assert calls == [None]  # through the autosave


def test_file_menu_has_clear_cache(window: MainWindow) -> None:
    file_menu = window.menuBar().actions()[0].menu()
    texts = [a.text().replace("&", "") for a in file_menu.actions()]
    assert "Clear cache..." in texts


def test_an_unsaved_session_is_cleaned_on_autosave(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    win = MainWindow()
    win.open_photo(CIRCLE)
    assert win.session is not None and win.queue is not None
    calls: list[int | None] = []
    monkeypatch.setattr(
        MainWindow, "clean_cache", lambda self, **kw: calls.append(kw.get("limit_bytes"))
    )
    win.session.apply("draw", win.session.active.project)
    try:
        assert win.autosave() is not None
        assert calls == [None]
    finally:
        _dispose(win)
