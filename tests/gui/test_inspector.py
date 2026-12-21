"""The Inspector: generated forms, draft, Apply, leaving a draft, image steps (#344)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from pytestqt.qtbot import QtBot

from penpath.core.session import Session, create_session, save_session, with_values
from penpath.gui import form as form_module
from penpath.gui.form import ColourEditor, NumberEditor, SeedEditor
from penpath.gui.inspector import (
    FilterChain,
    Inspector,
    format_kwargs,
    hershey_fonts,
    parse_kwargs,
)
from penpath.gui.main_window import DRAFT_ID, MainWindow

CIRCLE = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference" / "circle.png"
SPACING = "pfm.settings.spacing"


@pytest.fixture
def session(tmp_path: Path) -> Session:
    """A saved session: root -> n2 (flow_hatch)."""
    folder = tmp_path / "s.penpath"
    session = create_session(folder, CIRCLE)
    project = with_values(session.active.draft(), {"pfm": "flow_hatch"})
    session.apply("draw", project, {"pfm": "flow_hatch"}, label="flow_hatch")
    save_session(session, folder)
    return session


@pytest.fixture
def inspector(qtbot: QtBot, session: Session) -> Inspector:
    widget = Inspector()
    qtbot.addWidget(widget)
    widget.set_base(session.active)
    return widget


@pytest.fixture
def window(qtbot: QtBot, session: Session, tmp_path: Path) -> MainWindow:
    win = MainWindow(workers=1, use_vpype=False)
    qtbot.addWidget(win)
    win.show()
    win.open_session(tmp_path / "s.penpath")
    win.ask_leave = lambda: "discard"  # closing at teardown must not open a dialog
    return win


def test_tabs_and_forms_follow_the_step(inspector: Inspector) -> None:
    assert [inspector.tabs.tabText(i) for i in range(inspector.tabs.count())] == list(
        Inspector.TABS
    )
    style = inspector.forms["style"]
    assert SPACING in style.rows
    assert inspector.pfm_combo.currentData() == "flow_hatch"
    assert not inspector.has_draft and not inspector.apply_button.isEnabled()


def test_editing_marks_the_field_and_makes_a_draft(inspector: Inspector, qtbot: QtBot) -> None:
    row = inspector.forms["style"].rows[SPACING]
    editor = row.editor
    assert isinstance(editor, NumberEditor)
    with qtbot.waitSignal(inspector.draftChanged, timeout=3000) as signal:
        editor.box.setValue(editor.box.value() + 0.5)
    assert row.changed and not row.reset.isHidden()
    assert inspector.has_draft and inspector.apply_button.isEnabled()
    assert inspector.tabs.tabText(1) == "Style \u2022"
    project = signal.args[0]
    assert project.pfm.settings.spacing == pytest.approx(inspector.values[SPACING])
    assert inspector.step_kind() == "draw"
    assert "1 change (draw step)" in inspector.summary.text()
    inspector.reset(SPACING)
    assert not inspector.has_draft and not row.changed


def test_setting_back_the_base_value_drops_the_edit(inspector: Inspector) -> None:
    base = inspector.forms["style"].rows[SPACING].editor.value()
    inspector.edit(SPACING, float(base) + 1)  # type: ignore[arg-type]
    inspector.edit(SPACING, base)
    assert not inspector.has_draft


def test_changing_the_style_rebuilds_its_settings(inspector: Inspector) -> None:
    inspector.edit(SPACING, 2.0)
    inspector.pfm_combo.setCurrentIndex(inspector.pfm_combo.findData("stipple"))
    assert inspector.values == {"pfm": "stipple"}
    assert SPACING not in inspector.forms["style"].rows
    assert inspector.draft_project().pfm.pfm_type == "stipple"  # type: ignore[union-attr]
    inspector.pfm_combo.setCurrentIndex(inspector.pfm_combo.findData("flow_hatch"))
    assert not inspector.has_draft


def test_invalid_value_shows_the_error_and_blocks_apply(inspector: Inspector) -> None:
    inspector.edit("paper.margin_mm", -5.0)
    assert inspector.invalid and "margin" in inspector.error.text()
    assert not inspector.apply_button.isEnabled()
    inspector.reset("paper.margin_mm")
    assert not inspector.invalid and inspector.error.isHidden()


def test_style_errors_name_the_real_problem(inspector: Inspector) -> None:
    inspector.edit(SPACING, 50.0)  # above flow_hatch's max_spacing
    assert inspector.invalid
    assert inspector.error.text() == "max_spacing must be at least spacing"


def test_search_shows_matching_fields_and_opens_advanced(inspector: Inspector) -> None:
    style = inspector.forms["style"]
    advanced = next(r for r in style.rows.values() if r.spec.advanced)
    inspector.search.setText(advanced.spec.name)
    assert style.advanced_button.isChecked()
    assert not advanced.label.isHidden()
    hidden = [r for r in style.rows.values() if not r.spec.matches(advanced.spec.name)]
    assert hidden and all(r.label.isHidden() for r in hidden)
    assert inspector.tabs.tabText(1).startswith("Style (")
    inspector.search.clear()
    assert all(not r.label.isHidden() for r in style.rows.values() if not r.spec.advanced)


def test_filter_chain_add_move_toggle_arguments_delete(inspector: Inspector) -> None:
    chain = inspector.filters
    start = [s["name"] for s in chain.steps]
    chain.add("gamma")
    chain.move_step(-1)
    names = [s["name"] for s in inspector.values["image.filters"]["steps"]]  # type: ignore[index]
    assert names == [*start[:-1], "gamma", *start[-1:]] if start else ["gamma"]
    row = names.index("gamma")
    chain.set_arguments(row, "gamma=0.7")
    chain.list.item(row).setCheckState(Qt.CheckState.Unchecked)
    step = inspector.values["image.filters"]["steps"][row]  # type: ignore[index]
    assert step == {"name": "gamma", "kwargs": {"gamma": 0.7}, "enabled": False}
    assert inspector.step_kind() == "image"
    chain.list.setCurrentRow(row)
    chain.delete()
    assert not inspector.has_draft  # back to the step's own chain


def test_filter_arguments_text() -> None:
    assert parse_kwargs("a=1, b=[1, 2]") == {"a": 1, "b": [1, 2]}
    assert parse_kwargs(" ") == {}
    with pytest.raises(ValueError, match="key=value"):
        parse_kwargs("oops")
    assert format_kwargs({"a": 0.5, "method": "luminance"}) == "a=0.5, method=luminance"


def test_bad_filter_arguments_are_marked(qtbot: QtBot) -> None:
    chain = FilterChain()
    qtbot.addWidget(chain)
    chain.set_steps([{"name": "gamma", "kwargs": {}, "enabled": True}])
    chain.list.setCurrentRow(0)
    chain.args.setText("nonsense")
    chain.args.editingFinished.emit()
    assert chain.args.property("hasError") is True
    assert chain.steps[0]["kwargs"] == {}


def test_palette_and_single_pen(inspector: Inspector) -> None:
    combo = inspector.palette_combo
    combo.setCurrentIndex(combo.findData("stabilo_88"))
    project = inspector.draft_project()
    assert len(project.pens) == 12 and project.palette_name == "stabilo_88"
    pens = inspector.pen_list
    pens._set(0, "width_mm", 0.8)
    assert inspector.draft_project().pens[0].width_mm == 0.8
    inspector.palette_combo.setCurrentIndex(inspector.palette_combo.findData(None))
    project = inspector.draft_project()
    assert project.pens == [] and project.pen is not None


def test_palette_turns_paper_masking_on_like_the_cli(inspector: Inspector) -> None:
    def choose(name: str | None) -> None:  # the tab is rebuilt after each choice
        inspector.palette_combo.setCurrentIndex(inspector.palette_combo.findData(name))

    choose("stabilo_88")
    assert inspector.draft_project().image.background is True  # convert --palette's default
    choose(None)
    assert inspector.draft_project().image.background is False  # one pen: off

    inspector.edit("image.background", True)  # set by hand: the pens choice keeps it
    choose("stabilo_88")
    choose(None)
    assert inspector.draft_project().image.background is True


def test_texts_add_edit_remove(inspector: Inspector) -> None:
    texts = inspector.text_list
    texts.add()
    assert inspector.step_kind() == "finish"
    texts._edited("text.0.text", "Feliz Navidad")
    assert inspector.draft_project().text[0].text == "Feliz Navidad"
    form = texts.forms[0]
    assert form.rows["text.0.font"].spec.choices == hershey_fonts()
    texts.remove(0)
    assert not inspector.has_draft


def test_colour_and_seed_editors(inspector: Inspector, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(form_module, "pick_colour", lambda _c, _p: QColor("#123456"))
    monkeypatch.setattr(form_module, "roll_seed", lambda: 4242)
    colour = inspector.forms["page"].rows["paper.background_color"].editor
    assert isinstance(colour, ColourEditor)
    colour.button.click()
    assert inspector.values["paper.background_color"] == "#123456"
    seed = inspector.forms["style"].rows["pfm.settings.seed"].editor
    assert isinstance(seed, SeedEditor)
    seed.dice.click()
    assert inspector.values["pfm.settings.seed"] == 4242
    seed.auto.setChecked(True)
    assert seed.value() is None


def test_image_step_buttons_wait_for_the_draft(inspector: Inspector, qtbot: QtBot) -> None:
    with qtbot.waitSignal(inspector.editorRequested) as signal:
        inspector.step_buttons[0].click()
    assert signal.args == ["crop"]
    texts = [b.text() for b in inspector.step_buttons]
    assert texts[:4] == ["Crop / rotate...", "Cut out...", "Erase...", "Upscale 4x"]
    with qtbot.waitSignal(inspector.imageStepRequested) as signal:
        inspector.step_buttons[3].click()
    assert signal.args == ["upscale", {}]
    inspector.edit(SPACING, 1.5)
    assert not any(b.isEnabled() for b in inspector.step_buttons)


# -- in the window ------------------------------------------------------------------------


def test_draft_preview_then_apply_makes_one_child(window: MainWindow, qtbot: QtBot) -> None:
    session = window.session
    assert session is not None
    parent = session.active_id
    window.inspector.edit(SPACING, 1.5)
    window.inspector.emit_draft()
    qtbot.waitUntil(lambda: window._shown == (DRAFT_ID, True), timeout=60_000)
    node = window.apply_draft()
    assert node is not None and node.parent == parent and session.active_id == node.id
    assert node.kind == "draw" and node.label == "spacing=1.5"
    assert node.params == {"set": {SPACING: 1.5}}
    assert node.project is not None and node.project.pfm.settings.spacing == 1.5  # type: ignore[union-attr]
    assert not window.inspector.has_draft and window.inspector.base is node
    assert window.history.item(node.id) is not None


def test_an_auto_seed_draft_previews_the_seed_apply_stores(
    window: MainWindow, qtbot: QtBot
) -> None:
    """A draft with seed "auto" is previewed with the seed its step gets (#408)."""
    window.inspector.edit("pfm.settings.seed", None)
    window.inspector.emit_draft()
    draft = window._draft
    assert draft is not None and draft.project is not None
    previewed = draft.project.pfm.settings.seed  # type: ignore[union-attr]
    assert previewed is not None
    node = window.apply_draft()
    assert node is not None and node.project is not None
    assert node.project.pfm.settings.seed == previewed  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("answer", "moved", "children"),
    [
        ("stay", False, 0),
        ("discard", True, 0),
        ("apply", True, 1),
    ],
)
def test_leaving_a_draft_asks(window: MainWindow, answer: str, moved: bool, children: int) -> None:
    session = window.session
    assert session is not None
    start = session.active_id
    asked: list[bool] = []
    window.ask_leave = lambda: asked.append(True) or answer  # type: ignore[func-returns-value]
    window.inspector.edit(SPACING, 1.5)
    window.checkout(session.root_id)
    assert asked == [True]
    assert (session.active_id != start) is moved
    assert len(session.children(start)) == children
    assert window.inspector.has_draft is (answer == "stay")
    window.ask_leave = lambda: "discard"  # so the window can close at teardown


def test_closing_with_a_draft_can_be_refused(window: MainWindow) -> None:
    window.inspector.edit(SPACING, 1.5)
    window.ask_leave = lambda: "stay"
    assert not window.close()
    assert window.queue is not None
    window.ask_leave = lambda: "discard"
    assert window.close()


def test_no_question_without_a_draft(window: MainWindow) -> None:
    window.ask_leave = lambda: pytest.fail("asked")  # type: ignore[assignment,return-value]
    assert window.session is not None
    window.checkout(window.session.root_id)
    window.redo()


def test_image_step_runs_in_the_background(window: MainWindow, qtbot: QtBot) -> None:
    session = window.session
    assert session is not None
    task = window.start_image_step({"step": "denoise", "strength": 0.5})
    assert task is not None
    assert window.task_bar.isVisible()
    with qtbot.waitSignal(task.finished, timeout=60_000):
        pass
    node = session.active
    assert node.kind == "image" and node.params["strength"] == 0.5
    assert node.project is not None and node.project.image.path.exists()
    qtbot.waitUntil(lambda: not window.task_bar.isVisible())


def test_image_step_on_an_unsaved_session_uses_its_recovery_folder(qtbot: QtBot) -> None:
    win = MainWindow(workers=1, use_vpype=False)
    qtbot.addWidget(win)
    win.open_photo(CIRCLE)
    win.ask_leave = lambda: "discard"
    task = win.start_image_step({"step": "denoise"})
    assert task is not None
    with qtbot.waitSignal(task.finished, timeout=60_000):
        pass
    assert win.recovery_folder is not None and win.session_folder is None
    node = win.session.active  # type: ignore[union-attr]
    assert node.project is not None
    assert node.project.image.path.parent == (win.recovery_folder / "assets").resolve()
