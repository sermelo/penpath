"""Form specs read from the project models (#344): no Qt needed for these."""

from __future__ import annotations

from typing import Literal

import pytest
from pydantic import BaseModel, Field

from penpath.core.drawing.registry import get_pfm, list_pfms
from penpath.core.models import ImageRef, Paper, Pen, TextItem
from penpath.gui.fields import (
    FieldSpec,
    format_floats,
    get_key,
    label_for,
    model_specs,
    parse_floats,
    same_value,
    step_kind,
    step_label,
)


class Sample(BaseModel):
    """A model with one field of each kind.

    Parameters
    ----------
    spacing_mm : float
        Gap between lines.
    count : int
        How many.
    on : bool
        Switch.
    mode : Literal
        Drop-down.
    maybe : bool | None
        Auto, on or off.
    seed : int | None
        Seed.
    levels : tuple[float, ...]
        Numbers.
    color : str
        A colour.
    limit : int | None
        Optional number.
    lookup : dict
        Not in a form.
    """

    spacing_mm: float = Field(1.0, gt=0.0, le=5.0)
    count: int = Field(3, ge=1, le=10)
    on: bool = True
    mode: Literal["a", "b"] = "a"
    maybe: bool | None = None
    seed: int | None = None
    levels: tuple[float, ...] = (0.5,)
    color: str = "#000000"
    limit: int | None = None
    lookup: dict[str, str] = Field(default_factory=dict)


def test_every_field_kind_gets_its_editor() -> None:
    specs = {s.name: s for s in model_specs(Sample, "pfm.settings")}
    kinds = {name: spec.kind for name, spec in specs.items()}
    assert kinds == {
        "spacing_mm": "float",
        "count": "int",
        "on": "bool",
        "mode": "choice",
        "maybe": "choice",
        "seed": "seed",
        "levels": "floats",
        "color": "colour",
        "limit": "int",
    }
    assert (specs["spacing_mm"].minimum, specs["spacing_mm"].maximum) == (0.0, 5.0)
    assert specs["spacing_mm"].key == "pfm.settings.spacing_mm"
    assert specs["spacing_mm"].label == "Spacing (mm)"
    assert specs["spacing_mm"].help == "Gap between lines."
    assert specs["maybe"].choices == (None, True, False)
    assert specs["maybe"].choice_text(None) == "auto"
    assert specs["limit"].nullable


def test_advanced_fields_by_count_or_name() -> None:
    by_count = model_specs(Sample, "x", basic=2)
    assert [s.advanced for s in by_count[:3]] == [False, False, True]
    by_name = {s.name: s.advanced for s in model_specs(Sample, "x", basic=("mode",))}
    assert not by_name["mode"] and by_name["spacing_mm"]


@pytest.mark.parametrize("pfm", list_pfms())
def test_every_pfm_setting_has_an_editor_except_mappings(pfm: str) -> None:
    _fn, model = get_pfm(pfm)
    shown = {s.name for s in model_specs(model, "pfm.settings")}
    left = {name for name in model.model_fields if name not in shown}
    assert left <= {"treatments"}  # regions' per-kind map: edited on the CLI for now


def test_core_models_have_help_and_editors() -> None:
    image = {s.name: s for s in model_specs(ImageRef, "image", skip=("path", "filters", "points"))}
    assert image["saturation"].help  # read from the Attributes section
    assert image["remove_background"].choices == (None, "people", "any")
    paper = {s.name: s for s in model_specs(Paper, "paper")}
    assert paper["margin_mm"].kind == "floats"
    assert paper["background_color"].kind == "colour"
    assert {s.name for s in model_specs(Pen, "pen")} == set(Pen.model_fields)
    assert {s.name for s in model_specs(TextItem, "text.0")} == set(TextItem.model_fields)


def test_search_matches_label_key_and_help() -> None:
    spec = FieldSpec("pfm.settings.spacing_mm", "Spacing (mm)", "float", help="Gap between lines")
    assert spec.matches("spac") and spec.matches("GAP") and spec.matches("")
    assert not spec.matches("angle")


def test_values_helpers() -> None:
    assert label_for("rotation_deg") == "Rotation (deg)"
    assert get_key({"a": {"b": 1}}, "a.b") == 1
    assert get_key({"a": {}}, "a.c", "none") == "none"
    assert same_value(0.1 + 0.2, 0.3) and same_value((1.0, 2.0), [1.0, 2.0])
    assert not same_value(True, 1.0) and not same_value(1, 2)
    assert parse_floats("0.5, 0.25;1") == (0.5, 0.25, 1.0)
    with pytest.raises(ValueError, match="two numbers"):
        parse_floats("1", pair=True)
    with pytest.raises(ValueError):
        parse_floats("a, 1")
    assert format_floats([0.5, 0.25]) == "0.5, 0.25" and format_floats(10.0) == "10"


def test_step_kind_and_label() -> None:
    assert step_kind(["image.saturation", "image.filters"]) == "image"
    assert step_kind(["text"]) == "finish"
    assert step_kind(["image.saturation", "pfm.settings.spacing"]) == "draw"
    assert step_kind([]) == "draw"
    label = step_label({"pfm.settings.spacing": 0.8, "pfm.settings.angle": 30.0, "pens": []})
    assert label == "spacing=0.8, angle=30 +1"
    assert step_label({"pfm": "flow_hatch"}) == "flow_hatch"
    filters = {"steps": [{"name": "gamma", "enabled": True}, {"name": "blur", "enabled": False}]}
    assert step_label({"image.filters": filters}) == "filters=gamma"
