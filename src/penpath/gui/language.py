"""The language of the desktop app (no Qt here, #428).

English is written in the code and in ``help_text.yaml``; a translation is a set
of files with the language's code in their name: ``help_text.es.yaml`` for the
settings and ``messages.es.yaml`` for everything passed through :func:`tr`.
The app picks the language once, when it starts (:func:`use`).
"""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Final

import yaml

ENGLISH: Final = "en"
LANGUAGES: Final = {ENGLISH: "English", "es": "Español"}
"""The languages on offer, by code, each under its own name."""
SYSTEM: Final = "system"
"""The choice that follows the computer's language."""

LANGUAGE_KEY: Final = "appearance/language"
"""Where the app keeps the choice (``QSettings``)."""

_current = ENGLISH


def resolve(choice: str, system: str) -> str:
    """Return the language to use for a saved choice.

    Parameters
    ----------
    choice : str
        A language code, or ``system``. Anything unknown counts as ``system``.
    system : str
        The computer's language, such as ``es_ES``.

    Returns
    -------
    str
        A code of :data:`LANGUAGES`; English when the computer's isn't there.
    """
    code = choice if choice in LANGUAGES else system.replace("-", "_").split("_")[0].lower()
    return code if code in LANGUAGES else ENGLISH


def use(code: str) -> None:
    """Show every text made from now on in this language."""
    global _current  # ruff: ignore[global-statement]  # one app, one language
    if code not in LANGUAGES:
        raise ValueError(f"unknown language {code!r}: use one of {', '.join(LANGUAGES)}")
    _current = code


@cache
def _messages(code: str) -> dict[str, str]:
    file = Path(__file__).with_name(f"messages.{code}.yaml")
    messages: dict[str, str] = yaml.safe_load(file.read_text(encoding="utf-8"))
    return messages


def tr(text: str, /, **values: object) -> str:
    """Return one of the app's texts in its language, with ``{name}`` values filled in.

    ``text`` is the English one, written out in the call: the tests collect these
    calls and fail when ``messages.es.yaml`` has no entry for one.
    """
    shown = _show(text)
    return shown.format(**values) if values else shown


def trn(count: int, one: str, many: str, /, **values: object) -> str:
    """Return ``one`` or ``many`` translated, for ``count`` things (``{count}`` in the text)."""
    return _show(one if count == 1 else many).format(count=count, **values)


def mark(text: str) -> str:
    """Mark a text kept in a table for translation; :func:`say` shows it."""
    return text


def say(text: str) -> str:
    """Return the translation of a marked text (or of one the core made)."""
    return _show(text)


def _show(text: str) -> str:
    return text if _current == ENGLISH else _messages(_current).get(text, text)


def current() -> str:
    """Return the code of the language in use."""
    return _current


__all__ = [
    "ENGLISH",
    "LANGUAGES",
    "LANGUAGE_KEY",
    "SYSTEM",
    "current",
    "mark",
    "resolve",
    "say",
    "tr",
    "trn",
    "use",
]
