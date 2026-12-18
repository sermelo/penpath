"""Variants: axes, cross product, duplicates, cap, sub-chains, copying steps (#339)."""

from __future__ import annotations

from pathlib import Path

import pytest

from penpath.core.resolve import build_project
from penpath.core.session import (
    DEFAULT_CAP,
    Session,
    Step,
    VariantCapError,
    VariantError,
    Vary,
    apply_chains,
    apply_variants,
    copy_steps,
    make_variations,
    plan_variants,
    vary_range,
    with_values,
)
from penpath.core.session.variants import variant_count

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
CIRCLE = FIXTURES / "images" / "reference" / "circle.png"
SEED = "pfm.settings.seed"


def _session() -> Session:
    project = build_project(CIRCLE, pfm="stipple", settings={"seed": 7})
    return Session(project)


def _seed(session: Session, node_id: str) -> object:
    return session.node(node_id).draft().pfm.settings.seed  # type: ignore[union-attr]


# -- axes --------------------------------------------------------------------------


def test_vary_needs_values() -> None:
    """An axis with nothing to try is refused."""
    with pytest.raises(VariantError, match="at least one value"):
        Vary(SEED, [])


@pytest.mark.parametrize(
    ("start", "stop", "count", "expected"),
    [
        (1, 5, 5, (1, 2, 3, 4, 5)),
        (0.3, 0.7, 3, (0.3, 0.5, 0.7)),
        (0.1, 0.3, 3, (0.1, 0.2, 0.3)),
        (2, 2, 1, (2,)),
        (0, 1, 3, (0.0, 0.5, 1.0)),
    ],
)
def test_vary_range(start: float, stop: float, count: int, expected: tuple[object, ...]) -> None:
    """Evenly spaced values, ends included, whole numbers kept whole, no float noise."""
    assert vary_range("x", start, stop, count).values == expected


def test_vary_range_needs_a_count() -> None:
    """Zero values is refused."""
    with pytest.raises(VariantError, match="count"):
        vary_range("x", 0, 1, 0)


# -- with_values ---------------------------------------------------------------------


def test_with_values_sets_dotted_keys_without_changing_the_input() -> None:
    """Dotted keys reach nested settings; the original project is untouched."""
    base = build_project(CIRCLE, pfm="stipple", settings={"seed": 7})
    changed = with_values(base, {SEED: 3, "image.palette_split": "nearest"})

    assert changed.pfm.settings.seed == 3  # type: ignore[union-attr]
    assert changed.image.palette_split == "nearest"
    assert base.pfm.settings.seed == 7  # type: ignore[union-attr]


def test_switching_pfm_keeps_the_seed_and_applies_settings_after() -> None:
    """``pfm`` swaps the style first, keeps the seed, then other keys apply to it."""
    base = build_project(CIRCLE, pfm="stipple", settings={"seed": 7})
    changed = with_values(base, {"pfm.settings.max_spacing": 5.0, "pfm": "flow_hatch"})

    assert changed.pfm.pfm_type == "flow_hatch"
    assert changed.pfm.settings.seed == 7  # type: ignore[union-attr]
    assert changed.pfm.settings.max_spacing == 5.0  # type: ignore[union-attr]
    assert changed.style is None


def test_pfm_preset_ids_work() -> None:
    """``NAME:PRESET`` ids pick the preset's settings."""
    changed = with_values(build_project(CIRCLE), {"pfm": "pen_and_ink:bold"})
    assert changed.pfm.pfm_type == "pen_and_ink"


def test_palette_name_is_kept() -> None:
    """The built-in palette's name survives a variation."""
    base = build_project(CIRCLE, palette="stabilo_88")
    assert with_values(base, {SEED: 1}).palette_name == "stabilo_88"


@pytest.mark.parametrize(
    ("values", "match"),
    [
        ({"nope.seed": 1}, "unknown key"),
        ({"pfm.settings.no_such_setting": 1}, "unknown key"),
        ({SEED: "abc"}, "seed=abc"),
        ({"pfm": "no_such_style"}, "pfm=no_such_style"),
    ],
)
def test_with_values_errors(values: dict[str, object], match: str) -> None:
    """Unknown keys, bad values and unknown PFMs name what was wrong."""
    with pytest.raises(VariantError, match=match):
        with_values(build_project(CIRCLE, pfm="stipple"), values)


# -- plans -----------------------------------------------------------------------------


def test_cross_product_in_order() -> None:
    """Two axes give every combination, the first axis slowest."""
    plan = plan_variants(
        build_project(CIRCLE, pfm="stipple"),
        [Vary(SEED, [1, 2]), Vary("image.palette_split", ["mix", "nearest"])],
    )

    assert plan.count == 4
    assert [v.values for v in plan.variants] == [
        {SEED: 1, "image.palette_split": "mix"},
        {SEED: 1, "image.palette_split": "nearest"},
        {SEED: 2, "image.palette_split": "mix"},
        {SEED: 2, "image.palette_split": "nearest"},
    ]
    assert plan.variants[1].label == "seed=1, palette_split=nearest"
    assert variant_count([Vary(SEED, [1, 2, 3]), Vary("x", [1, 2])]) == 6


def test_duplicates_are_removed() -> None:
    """Repeated values, or combinations giving the same project, are made once."""
    plan = plan_variants(build_project(CIRCLE, pfm="stipple"), [Vary(SEED, [1, 2, 1, 2, 3])])

    assert [v.values[SEED] for v in plan.variants] == [1, 2, 3]
    assert plan.duplicates == 2


@pytest.mark.parametrize(
    ("axes", "match"),
    [([], "at least one setting"), ([Vary(SEED, [1]), Vary(SEED, [2])], "only once")],
)
def test_plan_errors(axes: list[Vary], match: str) -> None:
    """No axes, or the same key twice, is refused."""
    with pytest.raises(VariantError, match=match):
        plan_variants(build_project(CIRCLE), axes)


def test_seed_stays_the_same_when_not_varied() -> None:
    """Varying the style keeps every variant on the base seed."""
    plan = plan_variants(
        build_project(CIRCLE, pfm="stipple", settings={"seed": 7}),
        [Vary("pfm", ["stipple", "flow_hatch", "hatch"])],
    )
    seeds = {getattr(v.project.pfm.settings, "seed", 7) for v in plan.variants}
    assert seeds == {7}


# -- making nodes -----------------------------------------------------------------------


def test_apply_variants_makes_a_group_of_siblings_and_stays_put() -> None:
    """Variants are siblings under the active node, in one group; active does not move."""
    session = _session()
    group, nodes = apply_variants(session, "draw", [Vary(SEED, [1, 2, 3])], name="seeds")

    assert session.active_id == "n1"
    assert group.name == "seeds"
    assert [n.parent for n in nodes] == ["n1"] * 3
    assert [n.id for n in session.members(group.id)] == [n.id for n in nodes]
    assert [_seed(session, n.id) for n in nodes] == [1, 2, 3]
    assert nodes[0].params == {"vary": {SEED: 1}}
    assert nodes[0].label == "seed=1"
    assert all(n.kind == "draw" for n in nodes)


def test_default_group_name_lists_the_keys() -> None:
    """Without a name the group says what was varied."""
    group, _ = apply_variants(_session(), "draw", [Vary(SEED, [1, 2])])
    assert group.name == f"vary {SEED}"


def test_cap_needs_confirmation() -> None:
    """Above the cap nothing is made until the caller confirms."""
    session = _session()
    axis = vary_range(SEED, 1, DEFAULT_CAP + 1, DEFAULT_CAP + 1)

    with pytest.raises(VariantCapError) as info:
        apply_variants(session, "draw", [axis])
    assert (info.value.count, info.value.cap) == (DEFAULT_CAP + 1, DEFAULT_CAP)
    assert len(session) == 1
    assert session.groups == []

    _, nodes = apply_variants(session, "draw", [axis], confirm=True)
    assert len(nodes) == DEFAULT_CAP + 1


def test_cap_counts_after_duplicates() -> None:
    """Duplicates don't count against the cap."""
    session = _session()
    _, nodes = apply_variants(session, "draw", [Vary(SEED, [1, 2] * 10)], cap=2)
    assert len(nodes) == 2


def test_a_bad_combination_makes_nothing() -> None:
    """One invalid value stops the whole variation before any node is made."""
    session = _session()
    with pytest.raises(VariantError):
        apply_variants(session, "draw", [Vary(SEED, [1, "x"])])
    assert len(session) == 1
    assert session.groups == []


# -- chains -------------------------------------------------------------------------------


def test_apply_chains_makes_one_branch_per_chain() -> None:
    """Each chain is its own branch; the chain ends form the group."""
    session = _session()
    chains = [
        [Step("image", {"image.palette_split": "nearest"}), Step("draw", {"pfm": "hatch"})],
        [Step("image", {"image.auto_equalize": False}), Step("draw", {"pfm": "pen_and_ink"})],
    ]

    group, ends = apply_chains(session, chains, name="two ways")

    assert session.active_id == "n1"
    assert [[n.kind for n in session.path(end.id)] for end in ends] == [
        ["open", "image", "draw"],
        ["open", "image", "draw"],
    ]
    assert [n.id for n in session.members(group.id)] == [e.id for e in ends]
    first = session.path(ends[0].id)[1]
    assert first.group is None
    assert first.label == "palette_split=nearest"
    assert ends[1].draft().pfm.pfm_type == "pen_and_ink"
    assert not ends[1].draft().image.auto_equalize


def test_chains_with_the_same_result_are_made_once_and_capped() -> None:
    """Same end result, one branch; the cap counts chains."""
    session = _session()
    same = [Step("draw", {SEED: 1})]
    _, ends = apply_chains(session, [same, same, [Step("draw", {SEED: 2})]])
    assert len(ends) == 2

    with pytest.raises(VariantCapError):
        apply_chains(session, [[Step("draw", {SEED: s})] for s in range(5)], cap=3)
    with pytest.raises(VariantError, match="at least one step"):
        apply_chains(session, [[]])


# -- copying steps ----------------------------------------------------------------------


def test_copy_steps_onto_other_branches() -> None:
    """A step's change is replayed under other branch ends; others keep their own values."""
    session = _session()
    _, (one, two) = apply_variants(session, "draw", [Vary(SEED, [1, 2])])
    session.checkout(one.id)
    split = session.apply(
        "image", with_values(one.draft(), {"image.palette_split": "nearest"}), {"x": 1}
    )
    session.checkout("n1")

    [end] = copy_steps(session, [split.id], [two.id])

    assert session.active_id == "n1"
    assert end.parent == two.id
    assert end.draft().image.palette_split == "nearest"
    assert _seed(session, end.id) == 2  # the target's own seed stays
    assert end.params == {"x": 1, "copied_from": split.id}
    assert end.kind == "image"


def test_copy_a_pfm_switch_and_chain_of_steps() -> None:
    """Copying a PFM switch brings the new settings; several steps apply in order."""
    session = _session()
    base = session.active
    a = session.apply("draw", with_values(base.draft(), {"pfm": "hatch"}))
    b = session.apply("draw", with_values(a.draft(), {"image.palette_split": "nearest"}))
    session.checkout("n1")
    other = session.apply("image", with_values(base.draft(), {"image.auto_equalize": False}))

    [end] = copy_steps(session, [a.id, b.id], [other.id])

    project = end.draft()
    assert project.pfm.pfm_type == "hatch"
    assert project.image.palette_split == "nearest"
    assert not project.image.auto_equalize
    assert [n.id for n in session.path(end.id)][:3] == ["n1", other.id, end.parent]


def test_copying_the_root_is_refused() -> None:
    """The root is not a step."""
    with pytest.raises(VariantError, match="root"):
        copy_steps(_session(), ["n1"], ["n1"])


# -- make_variations (#348) --------------------------------------------------------


def test_make_variations_of_one_kind_are_siblings() -> None:
    session = _session()
    group, nodes = make_variations(session, [Vary(SEED, [1, 2])])
    assert [n.parent for n in nodes] == [session.root.id] * 2
    assert {n.kind for n in nodes} == {"draw"}
    assert group.name == f"vary {SEED}"
    assert session.active_id == session.root.id


def test_make_variations_of_several_kinds_are_chains() -> None:
    session = _session()
    axes = [Vary("image.auto_levels_clip", [0.0, 1.0]), Vary(SEED, [1, 2])]
    group, ends = make_variations(session, axes, name="mixed")
    assert group.name == "mixed" and len(ends) == 4
    for end in ends:
        parent = session.node(end.parent or "")
        assert end.kind == "draw" and end.group == group.id
        assert parent.kind == "image" and parent.group is None
        assert parent.parent == session.root.id
    assert {(_seed(session, e.id), e.draft().image.auto_levels_clip) for e in ends} == {
        (1, 0.0),
        (2, 0.0),
        (1, 1.0),
        (2, 1.0),
    }


def test_make_variations_on_another_step_keeps_the_active_one() -> None:
    session = _session()
    first = session.apply("draw", with_values(session.active.draft(), {SEED: 3}), label="3")
    session.checkout(session.root.id)
    _group, nodes = make_variations(session, [Vary(SEED, [4, 5])], base=first.id)
    assert {n.parent for n in nodes} == {first.id}
    assert session.active_id == session.root.id


def test_make_variations_keeps_the_cap() -> None:
    session = _session()
    with pytest.raises(VariantCapError):
        make_variations(session, [Vary(SEED, list(range(13)))])
    assert len(session) == 1 and session.active_id == session.root.id
    _group, nodes = make_variations(session, [Vary(SEED, list(range(13)))], confirm=True)
    assert len(nodes) == 13
