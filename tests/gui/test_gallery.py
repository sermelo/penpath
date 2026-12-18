"""The style gallery (#347): cards drawn lazily, filters, Use, Use & edit, Try in parallel."""

from __future__ import annotations

from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from penpath.core.drawing.registry import list_pfms
from penpath.core.session import JobEvent
from penpath.gui.gallery import (
    ALL_FAMILIES,
    FAMILIES,
    GALLERY_PREFIX,
    StyleGallery,
    families,
    style_entries,
    trimmed,
)
from penpath.gui.main_window import MainWindow
from penpath.presets import list_sheet_entries

CIRCLE = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference" / "circle.png"


@pytest.fixture
def window(qtbot: QtBot) -> MainWindow:
    win = MainWindow(workers=2, use_vpype=False)
    qtbot.addWidget(win)
    win.show()
    win.open_photo(CIRCLE)
    return win


@pytest.fixture
def gallery(window: MainWindow, qtbot: QtBot) -> StyleGallery:
    found = window.show_gallery()
    assert found is not None
    found.resize(560, 420)  # a few cards in view, the rest below
    qtbot.waitExposed(found)
    return found


def test_entries_cover_every_style_and_preset() -> None:
    entries = style_entries()
    assert [e.id for e in entries] == [e.preset or e.pfm for e in list_sheet_entries()]
    assert set(list_pfms()) <= set(FAMILIES), "give every new style a family in FAMILIES"
    assert families()[0] == ALL_FAMILIES and "One line" in families()
    by_id = {e.id: e for e in entries}
    assert by_id["flow_hatch:single"].title == "flow_hatch · single"
    assert by_id["contour_portrait"].title == "contour · portrait"
    assert by_id["tsp"].matches("", "One line") and by_id["tsp"].matches("", "Dots and meshes")
    assert by_id["stipple"].matches("POISSON", ALL_FAMILIES)  # the description is searched
    assert not by_id["stipple"].matches("", "Hatching")


def test_visible_cards_are_drawn_first(gallery: StyleGallery, qtbot: QtBot) -> None:
    qtbot.waitUntil(lambda: bool(gallery._requested), timeout=5_000)
    shown = [c for c in gallery.cards.values() if c.is_visible_in_view()]
    hidden = [c for c in gallery.cards.values() if not c.is_visible_in_view()]
    assert shown and hidden
    assert {c.entry.id for c in shown} == gallery._requested
    assert all(c.state == "waiting" for c in hidden)
    first = shown[0]
    qtbot.waitUntil(lambda: first.state == "ready", timeout=120_000)
    assert first.preview is not None and not first.image.pixmap().isNull()

    gallery.scroll_area.verticalScrollBar().setValue(
        gallery.scroll_area.verticalScrollBar().maximum()
    )
    qtbot.waitUntil(lambda: any(c.entry.id in gallery._requested for c in hidden), timeout=5_000)

    gallery.select(first.entry)
    assert gallery.detail_title.text() == first.entry.title
    assert not gallery.detail_image.pixmap().isNull()

    old = gallery.node_id(first.entry)
    gallery.job_event(JobEvent(0, f"{GALLERY_PREFIX}0:{first.entry.id}", True, "failed", "x"))
    assert first.state == "ready"  # an event of another picture is ignored
    assert old.startswith(GALLERY_PREFIX)
    gallery.close()


def test_search_and_family_filters(gallery: StyleGallery) -> None:
    gallery.search.setText("stipple")
    assert [e.id for e in gallery.visible_entries()] == ["stipple", "stipple_fine"]
    assert not gallery.cards["hatch"].isVisible()
    gallery.search.clear()
    gallery.family.setCurrentText("One line")
    assert [e.id for e in gallery.visible_entries()] == [
        "spiral_sawtooth",
        "squiggle",
        "tsp",
        "tsp:fine",
    ]
    gallery.close()


def test_use_use_and_edit_and_try_in_parallel(window: MainWindow, gallery: StyleGallery) -> None:
    session = window.session
    assert session is not None
    root = session.root_id
    generation = gallery._generation

    node = gallery.use(gallery.cards["stipple"].entry)
    assert node is not None and session.active_id == node.id
    assert node.project is not None and node.project.pfm.pfm_type == "stipple"
    assert gallery.base is node and gallery._generation != generation  # redrawn on the new step

    window.checkout(root)
    gallery.use_and_edit(gallery.cards["flow_hatch:single"].entry)
    assert window.inspector.has_draft and window.inspector.values["pfm"] == "flow_hatch:single"
    assert window.inspector.tabs.tabText(window.inspector.tabs.currentIndex()).startswith("Style")
    window.inspector.discard()

    assert not gallery.parallel_button.isEnabled()
    gallery.cards["hatch"].tick.setChecked(True)
    gallery.cards["tsp"].tick.setChecked(True)
    assert gallery.parallel_button.text() == "Try in parallel (2)"
    nodes = gallery.try_in_parallel()
    assert len(nodes) == 2 and len({n.group for n in nodes}) == 1
    assert [n.project.pfm.pfm_type for n in nodes if n.project] == ["hatch", "tsp"]
    assert session.active_id == root and not gallery.ticked()

    window.ask_many = lambda _count: False
    assert window.try_styles([e.id for e in style_entries()]) == []  # 23 > 12: asked, declined
    gallery.close()
    assert window.gallery is None


def test_gallery_needs_a_session(qtbot: QtBot, tmp_path: Path) -> None:
    window = MainWindow(workers=1, use_vpype=False)
    qtbot.addWidget(window)
    assert window.show_gallery() is None
    assert "&View" in [a.text() for a in window.menuBar().actions()]
    view = next(a.menu() for a in window.menuBar().actions() if a.text() == "&View")
    assert "Style &gallery..." in [a.text() for a in view.actions()]
    preview = tmp_path / "p.png"
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (200, 100), "white")
    ImageDraw.Draw(image).rectangle((50, 40, 70, 60), fill="black")
    image.save(preview)
    pixmap = trimmed(preview, 100)
    assert pixmap.width() == pixmap.height() == 100  # 29 x 29 crop (20 px + 2 x 4 pad), scaled
