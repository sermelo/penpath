"""The Inspector's frame settings and frame variations (#332)."""

from __future__ import annotations

from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from penpath.core.frame import frame_styles
from penpath.core.session import (
    Session,
    VariantError,
    Vary,
    create_session,
    edit_step,
    make_variations,
    with_values,
)
from penpath.gui.inspector import Inspector
from penpath.gui.variations import VariationsDialog

CIRCLE = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference" / "circle.png"


@pytest.fixture
def session(tmp_path: Path) -> Session:
    session = create_session(tmp_path / "s.penpath", CIRCLE)
    session.apply("draw", with_values(session.active.draft(), {"pfm": "hatch"}), {"pfm": "hatch"})
    return session


@pytest.fixture
def inspector(qtbot: QtBot, session: Session) -> Inspector:
    widget = Inspector()
    qtbot.addWidget(widget)
    widget.set_base(session.active)
    return widget


def _choose(inspector: Inspector, style: str | None) -> None:
    inspector.frame_combo.setCurrentIndex(inspector.frame_combo.findData(style))


def test_choosing_a_frame_shows_its_settings(inspector: Inspector) -> None:
    combo = inspector.frame_combo
    assert [combo.itemData(i) for i in range(combo.count())] == [None, *frame_styles()]
    assert all(not combo.itemIcon(i).isNull() for i in range(1, combo.count()))
    assert "frame" not in inspector.forms
    _choose(inspector, "oval")
    assert "frame.lines" in inspector.forms["frame"].rows
    assert inspector.tabs.tabText(Inspector.TABS.index("Page")) == "Page \u2022"
    assert inspector.step_kind() == "finish"
    inspector.edit("frame.lines", 3)
    frame = inspector.draft_project().frame
    assert frame is not None and (frame.style, frame.lines) == ("oval", 3)


def test_another_style_keeps_the_settings_but_not_the_size(inspector: Inspector) -> None:
    _choose(inspector, "band")
    inspector.edit_many({"frame.size_mm": 9.0, "frame.lines": 2})
    _choose(inspector, "cut")
    frame = inspector.draft_project().frame
    assert frame is not None and (frame.style, frame.lines, frame.size_mm) == ("cut", 2, None)
    _choose(inspector, None)
    assert not inspector.has_draft
    assert inspector.draft_project().frame is None


def test_the_seed_shows_only_for_the_sketch_style(inspector: Inspector) -> None:
    _choose(inspector, "plain")
    assert "frame.seed" not in inspector.forms["frame"].rows
    _choose(inspector, "sketch")
    assert "frame.seed" in inspector.forms["frame"].rows


def test_a_frame_of_the_step_can_be_taken_off(inspector: Inspector, session: Session) -> None:
    framed = with_values(session.active.draft(), {"frame": "arch", "frame.lines": 2})
    inspector.set_base(session.apply("finish", framed, {"set": {"frame": "arch"}}))
    assert inspector.frame_combo.currentData() == "arch"
    _choose(inspector, "plain")
    frame = inspector.draft_project().frame
    assert frame is not None and (frame.style, frame.lines) == ("plain", 2)
    _choose(inspector, "arch")
    assert not inspector.has_draft
    _choose(inspector, None)
    assert inspector.draft_project().frame is None


def test_a_frame_survives_changing_an_earlier_step(session: Session) -> None:
    draw = session.active
    framed = with_values(draw.draft(), {"frame": "cut", "frame.lines": 2})
    session.apply("finish", framed, {"set": {"frame": "cut", "frame.lines": 2}})
    edit_step(session, draw.id, {"pfm.settings.spacing": 2.5})
    project = session.active.project
    assert project is not None and project.frame is not None
    assert (project.frame.style, project.frame.lines) == ("cut", 2)
    assert project.pfm.settings.spacing == 2.5  # type: ignore[union-attr]


def test_frames_vary_with_and_without_a_frame(session: Session) -> None:
    axes = [Vary("frame", [None, "plain", "oval"]), Vary("frame.lines", [1, 2])]
    _group, nodes = make_variations(session, axes)
    found = [n.project.frame for n in nodes if n.project is not None]
    assert [(f.style, f.lines) if f else None for f in found] == [
        None,
        ("plain", 1),
        ("plain", 2),
        ("oval", 1),
        ("oval", 2),
    ]


def test_frame_settings_need_a_frame(session: Session) -> None:
    with pytest.raises(VariantError, match="frame"):
        with_values(session.active.draft(), {"frame.lines": 2})
    with pytest.raises(VariantError, match="nope"):
        with_values(session.active.draft(), {"frame": "nope"})


def test_the_variations_dialog_offers_frame_styles(
    qtbot: QtBot, inspector: Inspector, session: Session
) -> None:
    dialog = VariationsDialog(inspector.field_specs(), session.active, keys=("frame",))
    qtbot.addWidget(dialog)
    values = dialog.axes()[0].values
    assert values[0] is None and len(values) > 1
