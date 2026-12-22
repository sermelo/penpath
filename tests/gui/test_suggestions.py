"""The Suggest dialog (#254): measure, draw the cards, Use, Try in parallel."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from threading import Event

import pytest
from pytestqt.qtbot import QtBot

from penpath.core.session import JobEvent, Node
from penpath.core.suggest import RULES, Advice, PhotoFacts, advise
from penpath.gui import main_window as module
from penpath.gui.main_window import MainWindow
from penpath.gui.suggestions import (
    KIND_TEXT,
    NEED_TEXT,
    SUGGEST_PREFIX,
    SuggestDialog,
    advice_text,
    draft_project,
    suggestion_title,
)

CIRCLE = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference" / "circle.png"
FACTS = PhotoFacts(
    width=1600,
    height=1200,
    noise=0.5,
    tone_range=0.7,
    dark=0.2,
    colour=20.0,
    flat_colour=0.97,
    edges=0.08,
    straight=0.05,
    upright=0.2,
    skin=0.0,
)
"""A graphic: its suggestions draw without the subject models."""


@pytest.fixture
def window(qtbot: QtBot) -> MainWindow:
    win = MainWindow(workers=2, use_vpype=False)
    qtbot.addWidget(win)
    win.show()
    win.ask_download = lambda _models: False  # never download in a test
    win.open_photo(CIRCLE)
    return win


def _root(window: MainWindow) -> Node:
    assert window.session is not None
    return window.session.node(window.session.root_id)


@pytest.fixture
def dialog(window: MainWindow, monkeypatch: pytest.MonkeyPatch, qtbot: QtBot) -> SuggestDialog:
    monkeypatch.setattr(module, "suggest", lambda *_a, **_k: advise(FACTS))
    found = window.show_suggestions()
    assert found is not None and not found.cards
    qtbot.waitUntil(lambda: len(found.cards) == 5, timeout=10_000)
    return found


def test_measures_and_draws_five_cards(window: MainWindow, qtbot: QtBot) -> None:
    """The real thing, without the subject models (the download is declined)."""
    window.ask_download = lambda _models: False
    found = window.show_suggestions()
    assert found is not None
    assert window.show_suggestions() is found  # one at a time
    qtbot.waitUntil(lambda: len(found.cards) == 5, timeout=30_000)
    assert found.advice is not None and found.advice.kind == "graphic"
    assert found.summary.text().startswith("This looks like a picture in flat colours")
    qtbot.waitUntil(lambda: found.cards[0].state == "ready", timeout=60_000)
    assert not found.cards[0].image.pixmap().isNull()
    found.close()
    assert window.suggestions is None


def test_use_keeps_the_page_and_branches_from_the_same_step(
    window: MainWindow, dialog: SuggestDialog
) -> None:
    session = window.session
    assert session is not None
    first = dialog.use(dialog.cards[0])
    second = dialog.use(dialog.cards[1])
    assert first is not None and second is not None
    assert first.parent == second.parent == session.root_id == dialog.base.id
    assert session.active_id == second.id and second.label == "hatch"
    assert second.project is not None and second.project.pfm.pfm_type == "hatch"
    root = _root(window).project
    assert root is not None
    assert (second.project.paper, second.project.pen) == (root.paper, root.pen)
    dialog.close()


def test_try_in_parallel(window: MainWindow, dialog: SuggestDialog) -> None:
    assert not dialog.parallel_button.isEnabled()
    dialog.cards[1].tick.setChecked(True)
    dialog.cards[3].tick.setChecked(True)
    assert dialog.parallel_button.text() == "Try in parallel (2)"
    nodes = dialog.try_in_parallel()
    assert [n.label for n in nodes] == ["hatch", "edge_sketch"]
    assert len({n.group for n in nodes}) == 1 and nodes[0].group is not None
    assert not dialog.ticked()
    assert window.session is not None and window.session.active_id == dialog.base.id
    dialog.close()


def test_nothing_is_added_when_the_draft_is_kept_or_the_step_is_gone(
    window: MainWindow, dialog: SuggestDialog
) -> None:
    window.ask_leave = lambda: "stay"
    window.inspector.edit("image.saturation", 1.5)
    assert dialog.use(dialog.cards[0]) is None
    window.inspector.discard()
    suggestion = dialog.cards[0].suggestion
    assert window.use_suggestions("gone", [suggestion]) == []
    assert "gone" in window.statusBar().currentMessage()
    dialog.close()


def test_a_failed_draft_says_why(dialog: SuggestDialog) -> None:
    dialog.job_event(JobEvent(0, f"{SUGGEST_PREFIX}2", True, "failed", "no memory"))
    assert dialog.cards[1].state == "failed" and "no memory" in dialog.cards[1].image.text()
    dialog.job_event(JobEvent(0, f"{SUGGEST_PREFIX}9", True, "failed", "x"))  # no such card
    dialog.close()


def test_closing_while_measuring_stops_it(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, qtbot: QtBot
) -> None:
    release = Event()

    def slow(*_args: object, **_kwargs: object) -> Advice:
        release.wait(20)
        return advise(FACTS)

    monkeypatch.setattr(module, "suggest", slow)
    found = window.show_suggestions()
    assert found is not None and window.task is not None
    task = window.task
    with qtbot.waitSignal(task.cancelled, timeout=10_000):
        found.close()
        release.set()
    assert window.suggestions is None and not found.cards


def test_a_photo_that_cannot_be_measured(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch, qtbot: QtBot
) -> None:
    def broken(*_args: object, **_kwargs: object) -> Advice:
        raise OSError("the photo is gone")

    shown: list[object] = []
    monkeypatch.setattr(module, "suggest", broken)
    monkeypatch.setattr(module.QMessageBox, "warning", lambda *args: shown.append(args[-1]))
    found = window.show_suggestions()
    assert found is not None
    qtbot.waitUntil(lambda: shown == ["the photo is gone"], timeout=10_000)
    assert found.summary.text() == "the photo is gone"
    found.close()


def test_opening_another_photo_closes_it(window: MainWindow, dialog: SuggestDialog) -> None:
    window.open_photo(CIRCLE)
    assert window.suggestions is None and not dialog.isVisible()


def test_needs_a_photo(qtbot: QtBot) -> None:
    window = MainWindow(workers=1, use_vpype=False)
    qtbot.addWidget(window)
    assert window.show_suggestions() is None


def test_cards_are_drawn_on_smaller_paper(window: MainWindow) -> None:
    base = _root(window).draft()
    base.paper = base.paper.model_copy(update={"margin_mm": (10.0, 20.0, 10.0, 0.0)})
    small = draft_project(base)
    assert small.paper.width_mm == pytest.approx(base.paper.width_mm * 0.707)
    assert small.paper.margins_mm == pytest.approx((7.07, 14.14, 7.07, 0.0))
    assert small.pfm == base.pfm and small.image == base.image


def test_texts() -> None:
    assert set(KIND_TEXT) == set(RULES)
    needy = replace(FACTS, width=300, height=200, noise=9.0, tone_range=0.2, dark=0.9, colour=60.0)
    advice = advise(needy)
    assert set(advice.needs) == set(NEED_TEXT)
    assert "It is small: it is enlarged first." in advice_text(advice)
    general = advice_text(advise(needy, models=False))
    assert "more general" in general and "enlarged" not in general
    subject = advise(replace(FACTS, flat_colour=0.1, subject=0.4, background_edges=0.09))
    assert suggestion_title(subject.suggestions[-1]) == "flow_hatch + stipple"
