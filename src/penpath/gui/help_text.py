"""The settings' help in plain words, read from ``help_text.yaml`` (no Qt here, #427).

The models' docstrings are written for developers; the desktop app shows these
texts instead. A setting without one falls back to its docstring, with the
markup taken out (:func:`plain`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path

import yaml

from penpath.gui.language import ENGLISH, current

HELP_FILE = Path(__file__).with_name("help_text.yaml")
PICTURES = HELP_FILE.with_name("assets") / "help"
COMMON = "common"
"""Group whose entries serve every group without its own."""
FILTERS = "filter"
"""Group of the image filters."""
TERMS = "terms"
"""Group of the words explained in Help > Words used here."""


@dataclass(frozen=True)
class HelpText:
    """What the app says about one setting or word.

    Attributes
    ----------
    short : str
        One sentence: what it does (also the tool tip).
    more : str
        What changes in the drawing, when to change it and what it costs.
    label : str
        A clearer name for the setting (empty: made from the setting's name).
    args : Mapping[str, str]
        Filters only: what each value that can be typed does.
    compare : Sequence[float | bool]
        The two values shown in the setting's before/after picture (empty: no
        picture). ``scripts/help_pictures.py`` draws it.
    """

    short: str
    more: str = ""
    label: str = ""
    args: Mapping[str, str] = field(default_factory=dict)
    compare: Sequence[float | bool] = ()


@cache
def load_help(code: str) -> dict[str, dict[str, HelpText]]:
    """Return every text in a language; one that isn't translated stays in English."""
    texts = {
        group: {name: HelpText(**entry) for name, entry in entries.items()}
        for group, entries in yaml.safe_load(HELP_FILE.read_text(encoding="utf-8")).items()
    }
    if code != ENGLISH:
        file = HELP_FILE.with_name(f"help_text.{code}.yaml")
        for group, entries in yaml.safe_load(file.read_text(encoding="utf-8")).items():
            for name, entry in entries.items():
                texts[group][name] = replace(texts[group][name], **entry)
    return texts


def all_help() -> dict[str, dict[str, HelpText]]:
    """Return every text in the app's language, by group and setting."""
    return load_help(current())


def help_for(group: str, name: str) -> HelpText | None:
    """Return the text of a setting of a style or model (``None``: not written yet)."""
    texts = all_help()
    return texts.get(group, {}).get(name) or texts[COMMON].get(name)


def filter_help(name: str) -> HelpText:
    """Return the text of an image filter (empty for one without a text)."""
    return all_help()[FILTERS].get(name, HelpText(""))


def picture_file(name: str) -> Path:
    """Return where the before/after picture of a setting (``hatch.spacing``) is kept."""
    return PICTURES / f"{name}.png"


def term(name: str) -> HelpText:
    """Return the explanation of a word of the app (``Style``, ``Draft``...)."""
    return all_help()[TERMS][name]


def plain(docstring: str) -> str:
    """Take the markup out of a docstring's text: roles, module paths and backticks."""
    text = re.sub(r":\w+:`~?(?:[\w.]*\.)?(\w+)`", r"\1", docstring)
    return text.replace("``", "").replace("`", "").strip()


__all__ = [
    "HELP_FILE",
    "HelpText",
    "all_help",
    "filter_help",
    "help_for",
    "load_help",
    "picture_file",
    "plain",
    "term",
]
