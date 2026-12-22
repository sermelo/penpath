"""What the Inspector's forms show, read from the project models (no Qt here).

A :class:`FieldSpec` describes one editable value: its dotted key into the
project's JSON dump (the keys :func:`penpath.core.session.with_values` takes),
the kind of editor it needs, its limits and its help text (``help_text.yaml``,
else the models' numpydoc sections). :func:`model_specs` builds them for a whole model, so a
new setting in a PFM shows up in the GUI without GUI code.
"""

from __future__ import annotations

import math
import types
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import starmap
from typing import Any, Literal, Union, get_args, get_origin

import annotated_types
from pydantic import BaseModel

from penpath.core.drawing.settings_help import field_help
from penpath.core.frame import frame_styles
from penpath.core.session.variants import FRAME_KEY, PFM_KEY, short_value, step_kind, step_label
from penpath.gui.help_text import help_for, plain, term
from penpath.gui.language import mark, say, tr

FieldKind = Literal["float", "int", "bool", "choice", "colour", "seed", "text", "floats"]

COLOUR_NAMES = frozenset({"color", "background_color"})
"""Field names edited with a colour picker (``regions``' ``colour`` is a photo path)."""

OFF = mark("off")
AUTO = "auto"


@dataclass(frozen=True)
class FieldSpec:
    """One value in a form.

    Attributes
    ----------
    key : str
        Dotted key into the project dump (``pfm.settings.spacing``).
    label : str
        Shown before the editor.
    kind : FieldKind
        Editor: number, switch, drop-down, colour, seed (+ dice), text, or a
        comma-separated list of numbers.
    help : str
        One sentence, also the tool tip: from ``help_text.yaml``, else the
        model's docstring without its markup.
    details : str
        The rest of the "?" panel: when to change it and what it costs.
    picture : str
        Name of its before/after picture, such as ``hatch.spacing`` (empty: none).
    minimum, maximum : float | None
        Limits from the model's constraints (``None`` = open).
    choices : tuple[object, ...]
        Values of a drop-down; ``None`` among them is shown as ``off``/``auto``.
    none_label : str
        How ``None`` is shown in a drop-down.
    advanced : bool
        Folded under "Advanced" until opened (or found by search).
    pair : bool
        A ``floats`` field that takes exactly two numbers.
    nullable : bool
        A number or text that may also be ``None`` (an "auto" switch; empty text).
    """

    key: str
    label: str
    kind: FieldKind
    help: str = ""
    details: str = ""
    picture: str = ""
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[object, ...] = ()
    none_label: str = OFF
    advanced: bool = False
    pair: bool = False
    nullable: bool = False

    @property
    def name(self) -> str:
        """Last part of the key."""
        return self.key.rsplit(".", 1)[-1]

    def matches(self, text: str) -> bool:
        """Whether a search text appears in the label, key or help (case ignored).

        The name in project files counts too, written with spaces (``dot density``).
        """
        needle = text.strip().lower()
        return not needle or any(
            needle in s.lower()
            for s in (self.label, label_for(self.name), self.key, self.help, self.details)
        )

    def choice_text(self, value: object) -> str:
        """How a drop-down shows one of its values."""
        if value is None:
            return say(self.none_label)
        if value is True:
            return tr("on")
        if value is False:
            return tr("off")
        return str(value).replace("_", " ")


def style_spec() -> FieldSpec:
    """Return the spec of the style type (``pfm``): a drop-down of every PFM id."""
    from penpath.core.drawing.registry import list_pfms

    return FieldSpec(
        "pfm",
        tr("Style"),
        "choice",
        help=term("Style").short,
        details=term("Style").more,
        choices=tuple(list_pfms()),
    )


def frame_spec() -> FieldSpec:
    """Return the drop-down of frame styles, ``None`` (no frame) first."""
    return FieldSpec(
        FRAME_KEY,
        tr("Frame"),
        "choice",
        term("Frame").short,
        term("Frame").more,
        choices=(None, *frame_styles()),
        none_label=tr("no frame"),
    )


def label_for(name: str) -> str:
    """Turn a field name into a label: ``width_mm`` -> ``Width (mm)``."""
    unit = ""
    for suffix, shown in (("_mm", "mm"), ("_deg", "deg"), ("_px", "px")):
        if name.endswith(suffix):
            name, unit = name[: -len(suffix)], shown
    text = name.replace("_", " ").strip().capitalize()
    return f"{text} ({unit})" if unit else text


def _limits(metadata: Iterable[object]) -> tuple[float | None, float | None]:
    low: float | None = None
    high: float | None = None
    for item in metadata:
        if isinstance(item, (annotated_types.Ge, annotated_types.Gt)):
            low = float(getattr(item, "ge", getattr(item, "gt", 0.0)))
        elif isinstance(item, (annotated_types.Le, annotated_types.Lt)):
            high = float(getattr(item, "le", getattr(item, "lt", 0.0)))
    return low, high


def _split_optional(annotation: object) -> tuple[object, bool]:
    """Return the annotation without ``None`` and whether ``None`` was allowed."""
    origin = get_origin(annotation)
    if origin in (Union, types.UnionType):
        args = [a for a in get_args(annotation) if a is not type(None)]
        optional = len(args) < len(get_args(annotation))
        if len(args) == 1:
            return args[0], optional
        return Union[tuple(args)], optional  # ruff: ignore[non-pep604-annotation-union] (rebuilding a runtime union)
    return annotation, False


def _number_kind(annotation: object) -> FieldKind | None:
    """``float``/``int`` (also inside ``Annotated``) or a float-or-numbers union."""
    if annotation is bool:
        return None
    if annotation in (float, int):
        return "float" if annotation is float else "int"
    if get_origin(annotation) is not None and hasattr(annotation, "__metadata__"):
        return _number_kind(get_args(annotation)[0])
    return None


def spec_for(
    key: str,
    annotation: object,
    metadata: Sequence[object] = (),
    *,
    label: str = "",
    help_text: str = "",
    details: str = "",
    picture: str = "",
    advanced: bool = False,
) -> FieldSpec | None:
    """Return the spec for one model field, or ``None`` if no form editor fits it.

    Paths, nested models and mappings are left to dedicated editors (filter
    chain, pens, texts) or out of the form.
    """
    name = key.rsplit(".", 1)[-1]
    label = label or label_for(name)

    def make(kind: FieldKind, **extra: Any) -> FieldSpec:
        return FieldSpec(
            key=key,
            label=label,
            kind=kind,
            help=help_text,
            details=details,
            picture=picture,
            advanced=advanced,
            **extra,
        )

    inner, optional = _split_optional(annotation)
    low, high = _limits(metadata)
    if get_origin(inner) is Literal:
        values = get_args(inner)
        return make("choice", choices=((None,) if optional else ()) + values)
    if inner is bool:
        if optional:
            return make("choice", choices=(None, True, False), none_label=AUTO)
        return make("bool")
    if name == "seed" and inner is int:
        return make("seed")
    number = _number_kind(inner)
    if number is not None:
        return make(number, minimum=low, maximum=high, nullable=optional, none_label=AUTO)
    if get_origin(inner) is tuple:
        args = get_args(inner)
        if all(_number_kind(a) == "float" for a in args if a is not Ellipsis):
            pair = Ellipsis not in args and len(args) == 2
            return make("floats", pair=pair, nullable=optional, none_label=AUTO)
    # e.g. a margin given as one number or four: edit as a list of numbers.
    if get_origin(inner) in (Union, types.UnionType) and any(
        _number_kind(a) == "float" for a in get_args(inner)
    ):
        return make("floats", minimum=0.0)
    if inner is str:
        kind: FieldKind = "colour" if name in COLOUR_NAMES and not optional else "text"
        return make(kind, nullable=optional)
    return None


def model_specs(
    model: type[BaseModel],
    prefix: str,
    *,
    skip: Collection[str] = (),
    basic: Collection[str] | int | None = None,
    group: str = "",
) -> list[FieldSpec]:
    """Return the form fields of a model, in its field order.

    Parameters
    ----------
    model : type[BaseModel]
        A pydantic model (a PFM's settings, ``ImageRef``, ``Paper``, ``Pen``...).
    prefix : str
        Dotted key of the model inside the project dump (``pfm.settings``).
    skip : Collection[str], optional
        Field names to leave out.
    basic : Collection[str] | int | None, optional
        Fields shown unfolded: these names, or the first ``n`` fields; the rest
        go under "Advanced". ``None`` shows everything.
    group : str, optional
        Where ``help_text.yaml`` explains these settings: a style's id; default
        the first part of ``prefix``.
    """
    helps = field_help(model)
    specs: list[FieldSpec] = []
    for index, (name, info) in enumerate(
        (n, i) for n, i in model.model_fields.items() if n not in skip
    ):
        if basic is None:
            advanced = False
        elif isinstance(basic, int):
            advanced = index >= basic
        else:
            advanced = name not in basic
        topic = group or prefix.split(".", 1)[0]
        text = help_for(topic, name)
        spec = spec_for(
            f"{prefix}.{name}" if prefix else name,
            info.annotation,
            info.metadata,
            label=text.label if text else "",
            help_text=text.short if text else plain(helps.get(name, info.description or "")),
            details=text.more if text else "",
            picture=f"{topic}.{name}" if text and text.compare else "",
            advanced=advanced,
        )
        if spec is not None:
            specs.append(spec)
    return specs


# -- values -------------------------------------------------------------------------------


def current_value(data: Mapping[str, Any], key: str) -> object:
    """Return a setting's value in a dump as its form takes it (``pfm`` and ``frame``: the id)."""
    return get_key(data, {PFM_KEY: "pfm.pfm_type", FRAME_KEY: "frame.style"}.get(key, key))


def get_key(data: Mapping[str, Any], key: str, default: object = None) -> object:
    """Read a dotted key from a project dump (``default`` when a part is missing)."""
    here: Any = data
    for part in key.split("."):
        if not isinstance(here, Mapping) or part not in here:
            return default
        here = here[part]
    return here


def same_value(a: object, b: object) -> bool:
    """Compare dump values, with floats equal to 9 digits and tuples equal to lists."""
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(starmap(same_value, zip(a, b, strict=True)))
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    numbers = isinstance(a, (int, float)) and isinstance(b, (int, float))
    if numbers and (isinstance(a, float) or isinstance(b, float)):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)  # type: ignore[arg-type]
    return a == b


def parse_floats(text: str, *, pair: bool = False) -> tuple[float, ...]:
    """Parse ``"0.5, 0.3"`` into numbers.

    Raises
    ------
    ValueError
        If a part is not a number, or ``pair`` and not exactly two numbers.
    """
    parts = [p for p in text.replace(";", ",").split(",") if p.strip()]
    values = tuple(float(p) for p in parts)
    if pair and len(values) != 2:
        raise ValueError(tr("give two numbers"))
    return values


def format_floats(values: object) -> str:
    """Show numbers as ``"0.5, 0.3"`` (a single number as itself)."""
    if values is None:
        return ""
    if isinstance(values, (int, float)):
        return f"{values:g}"
    return ", ".join(f"{float(v):g}" for v in values)  # type: ignore[attr-defined]


# -- steps ----------------------------------------------------------------------------------


__all__ = [
    "AUTO",
    "OFF",
    "FieldKind",
    "FieldSpec",
    "format_floats",
    "get_key",
    "label_for",
    "model_specs",
    "parse_floats",
    "same_value",
    "short_value",
    "spec_for",
    "step_kind",
    "step_label",
    "style_spec",
]
