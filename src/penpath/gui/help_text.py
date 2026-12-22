"""The settings' help in plain words, read from ``help_text.yaml`` (no Qt here, #427).

The models' docstrings are written for developers; the desktop app shows these
texts instead. A setting without one falls back to its docstring, with the
markup taken out (:func:`plain`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import yaml

HELP_FILE = Path(__file__).with_name("help_text.yaml")
COMMON = "common"
"""Group whose entries serve every group without its own."""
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
    """

    short: str
    more: str = ""
    label: str = ""


@cache
def all_help() -> dict[str, dict[str, HelpText]]:
    """Return every text, by group and setting."""
    data = yaml.safe_load(HELP_FILE.read_text(encoding="utf-8"))
    return {
        group: {name: HelpText(**entry) for name, entry in entries.items()}
        for group, entries in data.items()
    }


def help_for(group: str, name: str) -> HelpText | None:
    """Return the text of a setting of a style or model (``None``: not written yet)."""
    texts = all_help()
    return texts.get(group, {}).get(name) or texts[COMMON].get(name)


def term(name: str) -> HelpText:
    """Return the explanation of a word of the app (``Style``, ``Draft``...)."""
    return all_help()[TERMS][name]


def plain(docstring: str) -> str:
    """Take the markup out of a docstring's text: roles, module paths and backticks."""
    text = re.sub(r":\w+:`~?(?:[\w.]*\.)?(\w+)`", r"\1", docstring)
    return text.replace("``", "").replace("`", "").strip()


__all__ = ["HELP_FILE", "HelpText", "all_help", "help_for", "plain", "term"]
