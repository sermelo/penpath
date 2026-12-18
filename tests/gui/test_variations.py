"""Variations dialog, "Vary..." buttons and the Options tray (#348)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from penpath.core.session import (
    PlanCost,
    Session,
    VariantError,
    create_session,
    save_session,
    with_values,
)
from penpath.gui.fields import FieldSpec
from penpath.gui.history import PIN_MARK
from penpath.gui.inspector import Inspector
from penpath.gui.main_window import MainWindow
from penpath.gui.tray import EMPTY_TEXT, tray_nodes
from penpath.gui.variations import (
    VariationsDialog,
    default_choices,
    default_range,
    default_values,
    format_values,
    modes_for,
    parse_values,
)

CIRCLE = Path(__file__).resolve().parents[1] / "fixtures" / "images" / "reference" / "circle.png"
SEED = "pfm.settings.seed"
DENSITY = "pfm.settings.dot_density"


@pytest.fixture
def session(tmp_path: Path) -> Session:
    """A saved session: root -> n2 (stipple, seed 7)."""
    folder = tmp_path / "s.penpath"
    session = create_session(folder, CIRCLE)
    project = with_values(session.active.draft(), {"pfm": "stipple", SEED: 7})
    session.apply("draw", project, {"pfm": "stipple"}, label="stipple")
    save_session(session, folder)
    return session


@pytest.fixture
def window(qtbot: QtBot, session: Session, tmp_path: Path) -> MainWindow:
    win = MainWindow(workers=1, use_vpype=False)
    qtbot.addWidget(win)
    win.open_session(tmp_path / "s.penpath")
    win.ask_leave = lambda: "discard"
    return win


@pytest.fixture
def specs(qtbot: QtBot, session: Session) -> dict[str, FieldSpec]:
    inspector = Inspector()
    qtbot.addWidget(inspector)
    inspector.set_base(session.active)
    return inspector.field_specs()


# -- defaults from the field specs ---------------------------------------------------


def test_defaults_follow_the_spec() -> None:
    number = FieldSpec("a.b", "B", "float", minimum=0.2, maximum=1.0)
    assert modes_for(number) == ("range", "values")
    assert default_range(number, 0.8) == (0.4, 1.0, 3)  # clamped to the maximum
    assert default_range(number, 0) == (0.2, 1.0, 3)
    whole = FieldSpec("a.n", "N", "int")
    assert default_range(whole, 5) == (2, 8, 3)
    seed = FieldSpec("a.seed", "Seed", "seed")
    assert modes_for(seed) == ("values",)
    assert default_values(seed, 7) == [7, 8, 9]
    assert default_values(seed, None) == [1, 2, 3]
    switch = FieldSpec("a.on", "On", "bool")
    assert modes_for(switch) == ("choices", "values")
    assert default_choices(switch, True) == [True, False]
    many = FieldSpec("a.c", "C", "choice", choices=("a", "b", "c", "d", "e", "f"))
    assert default_choices(many, "e") == ["e", "f", "a"]


def test_values_text_round_trips() -> None:
    values = [0.5, 2, "mix", None, True, [1, 2]]
    assert parse_values("k", format_values(values)) == values
    with pytest.raises(VariantError, match="give at least one value"):
        parse_values("k", "")
    with pytest.raises(VariantError, match="cannot read"):
        parse_values("k", "[1, 2")


def test_inspector_lists_every_setting_and_the_style(specs: dict[str, FieldSpec]) -> None:
    assert specs["pfm"].kind == "choice" and "stipple" in specs["pfm"].choices
    assert specs[SEED].kind == "seed"
    assert DENSITY in specs and "image.auto_levels_clip" in specs


def test_vary_buttons_ask_for_their_setting(qtbot: QtBot, session: Session) -> None:
    inspector = Inspector()
    qtbot.addWidget(inspector)
    inspector.set_base(session.active)
    with qtbot.waitSignal(inspector.varyRequested) as signal:
        inspector.forms["style"].rows[DENSITY].vary.click()
    assert signal.args == [DENSITY]
    with qtbot.waitSignal(inspector.varyRequested) as signal:
        inspector.vary_style.click()
    assert signal.args == ["pfm"]


# -- the dialog -------------------------------------------------------------------------------


def test_dialog_counts_and_estimates(
    qtbot: QtBot, session: Session, specs: dict[str, FieldSpec]
) -> None:
    asked: list[int] = []

    def cost(projects: object) -> PlanCost:
        asked.append(len(projects))  # type: ignore[arg-type]
        return PlanCost(len(projects), 1, 90.0)  # type: ignore[arg-type]

    dialog = VariationsDialog(specs, session.active, cost=cost, keys=[SEED])
    qtbot.addWidget(dialog)
    assert dialog.count == 3 and asked[-1] == 3
    assert dialog.summary.text() == "3 variants: 1 already drawn, 2 to draw, about 2 min."
    assert dialog.make_button.isEnabled()
    assert dialog.name() == "vary seed"
    row = dialog.add_axis(DENSITY)
    assert row.mode == "range"
    row.count_box.setValue(5)
    assert dialog.count == 15
    assert "more than 12" in dialog.summary.text()
    assert dialog.add_axis(SEED) is dialog.rows[0]  # one row per setting
    dialog.name_edit.setText("my sweep")
    assert dialog.name() == "my sweep"


def test_bad_values_disable_make(
    qtbot: QtBot, session: Session, specs: dict[str, FieldSpec]
) -> None:
    dialog = VariationsDialog(specs, session.active)
    qtbot.addWidget(dialog)
    assert not dialog.make_button.isEnabled() and "Add a setting" in dialog.error.text()
    row = dialog.add_axis(SEED)
    row.values_edit.setText("1, [2")
    assert not dialog.make_button.isEnabled() and "cannot read" in dialog.error.text()
    row.values_edit.setText("1, 1, 2")
    assert dialog.count == 2 and "1 duplicate" in dialog.summary.text()
    row.values_edit.setText("not a number")  # a seed is a whole number: does not validate
    assert not dialog.make_button.isEnabled() and dialog.error.text()
    dialog.remove_axis(row)
    assert dialog.rows == []


def test_choices_and_mixed_kinds(
    qtbot: QtBot, session: Session, specs: dict[str, FieldSpec]
) -> None:
    dialog = VariationsDialog(specs, session.active, keys=["pfm"])
    qtbot.addWidget(dialog)
    row = dialog.rows[0]
    assert row.mode == "choices"
    ticked = [
        row.choices_list.item(i).data(Qt.ItemDataRole.UserRole)
        for i in range(row.choices_list.count())
        if row.choices_list.item(i).checkState() == Qt.CheckState.Checked
    ]
    assert ticked[0] == "stipple" or "stipple" in ticked
    for i in range(row.choices_list.count()):
        row.choices_list.item(i).setCheckState(Qt.CheckState.Unchecked)
    assert "tick at least one" in dialog.error.text()
    row.set_values(["stipple", "hatch"])
    assert row.mode == "values" and dialog.count == 2
    dialog.add_axis("image.auto_levels_clip").set_values([0.0, 1.0])
    assert dialog.count == 4
    assert "chain of steps: image, then draw" in dialog.summary.text()


def test_typed_setting_names_are_found(
    qtbot: QtBot, session: Session, specs: dict[str, FieldSpec]
) -> None:
    dialog = VariationsDialog(specs, session.active)
    qtbot.addWidget(dialog)
    dialog.add_box.setEditText("dot density")
    dialog.add_button.click()
    assert [row.spec.key for row in dialog.rows] == [DENSITY]


# -- in the window ---------------------------------------------------------------------------


def test_variations_make_a_group_and_keep_the_step(window: MainWindow, qtbot: QtBot) -> None:
    session = window.session
    assert session is not None
    base = session.active_id

    def accept(dialog: object) -> bool:
        assert isinstance(dialog, VariationsDialog)
        assert [row.spec.key for row in dialog.rows] == [SEED]
        assert "variants" in dialog.summary.text()
        dialog.rows[0].set_values([1, 2])
        dialog.name_edit.setText("seeds")
        return True

    window.run_dialog = accept  # type: ignore[assignment]
    window.inspector.forms["style"].rows[SEED].vary.click()
    group = session.groups[-1]
    members = [n for n in session if n.group == group.id]
    assert group.name == "seeds" and len(members) == 2
    assert {n.parent for n in members} == {base} and session.active_id == base
    assert window.options.node_ids() == [n.id for n in members]
    qtbot.waitUntil(lambda: all(n.status == "ready" for n in members), timeout=120_000)
    qtbot.waitUntil(
        lambda: all(not window.options.tile(n.id).icon().isNull() for n in members),  # type: ignore[union-attr]
        timeout=10_000,
    )
    # With results timed, the next dialog estimates and counts the reused ones.
    cost = window.variation_cost([n.draft() for n in members], session.active)
    assert cost.reused == 2 and cost.to_draw == 0


def test_cancelled_dialog_makes_nothing(window: MainWindow) -> None:
    window.run_dialog = lambda dialog: False  # type: ignore[assignment]
    assert window.open_variations(keys=[SEED]) == []
    assert len(window.session) == 2  # type: ignore[arg-type]


def test_more_than_twelve_asks_first(window: MainWindow) -> None:
    from penpath.core.session import Vary

    asked: list[int] = []
    window.ask_many = lambda count: asked.append(count) or False  # type: ignore[assignment,func-returns-value]
    assert window.make_variations([Vary(SEED, list(range(13)))]) == []
    assert asked == [13] and len(window.session) == 2  # type: ignore[arg-type]
    window.ask_many = lambda count: True
    assert len(window.make_variations([Vary(SEED, list(range(13)))])) == 13


def test_node_menu_tries_variations_on_that_step(window: MainWindow) -> None:
    session = window.session
    assert session is not None
    root = session.root.id
    seen: list[str] = []

    def accept(dialog: object) -> bool:
        assert isinstance(dialog, VariationsDialog)
        seen.append(dialog.base.id)
        dialog.add_axis("image.auto_levels_clip").set_values([0.0, 1.0])
        return True

    window.run_dialog = accept  # type: ignore[assignment]
    menu = window.node_actions(root)
    action = next(a for a in menu.actions() if a.text() == "Try variations...")
    action.trigger()
    assert seen == [root]
    assert session.active_id != root  # the active step (n2) did not move
    group = session.groups[-1]
    assert {session.node(n.parent or "").id for n in session if n.group == group.id} == {root}


# -- the tray ---------------------------------------------------------------------------------


def test_tray_shows_groups_then_pinned(window: MainWindow) -> None:
    session = window.session
    assert session is not None
    assert window.options.empty.text() == EMPTY_TEXT and window.options.node_ids() == []
    window.toggle_pin(session.root.id)
    assert window.options.node_ids() == [session.root.id]
    assert window.options.tile(session.root.id).text().startswith(PIN_MARK)  # type: ignore[union-attr]
    from penpath.core.session import Vary

    nodes = window.make_variations([Vary(SEED, [1, 2])], name="g")
    window.toggle_pin(nodes[0].id)
    assert tray_nodes(session)[0][0] == "g"
    assert window.options.node_ids() == [nodes[0].id, nodes[1].id, session.root.id]
    window.options.nodeClicked.emit(nodes[1].id)
    assert session.active_id == nodes[1].id
