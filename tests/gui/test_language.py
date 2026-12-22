"""The desktop app in Spanish: complete, consistent and easy to switch (#428)."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
import yaml
from PySide6.QtCore import QLocale, QSettings
from PySide6.QtWidgets import QApplication, QDialogButtonBox
from pytestqt.qtbot import QtBot

from penpath.core.drawing.registry import get_pfm
from penpath.gui import language
from penpath.gui.app import set_language
from penpath.gui.fields import model_specs
from penpath.gui.help_panel import WordsDialog
from penpath.gui.help_text import HELP_FILE, all_help, load_help
from penpath.gui.main_window import MainWindow

GUI = HELP_FILE.parent
TRANSLATIONS = [code for code in language.LANGUAGES if code != language.ENGLISH]
NUMBER = re.compile(r"\d+(?:\.\d+)?")


def _raw(file: str) -> dict[str, dict[str, dict[str, object]]]:
    data: dict[str, dict[str, dict[str, object]]] = yaml.safe_load(
        (GUI / file).read_text(encoding="utf-8")
    )
    return data


@pytest.mark.parametrize("code", TRANSLATIONS)
def test_every_help_text_is_translated(code: str) -> None:
    """A text added to help_text.yaml needs its entry in every translation, and no other."""
    english, translated = _raw("help_text.yaml"), _raw(f"help_text.{code}.yaml")
    assert {f"{g}.{n}" for g, entries in english.items() for n in entries} == {
        f"{g}.{n}" for g, entries in translated.items() for n in entries
    }
    for group, entries in english.items():
        for name, entry in entries.items():
            other = translated[group][name]
            wanted = (set(entry) | ({"label"} if group != "filter" else set())) - {"compare"}
            assert set(other) == wanted, f"{group}.{name}"
            assert dict(entry.get("args") or {}).keys() == dict(other.get("args") or {}).keys()


@pytest.mark.parametrize("code", TRANSLATIONS)
def test_translated_help_gives_the_same_values(code: str) -> None:
    """The numbers to type are the same ones as in English."""
    spanish = load_help(code)
    for group, entries in load_help(language.ENGLISH).items():
        for name, text in entries.items():
            other = spanish[group][name]
            for a, b in ((text.short, other.short), (text.more, other.more)):
                assert sorted(NUMBER.findall(a)) == sorted(NUMBER.findall(b)), f"{group}.{name}"
            for value, what in text.args.items():
                assert NUMBER.findall(what) == NUMBER.findall(other.args[value]), f"{name}.{value}"


def _translatable() -> set[str]:
    """Collect the English texts passed to ``tr`` in the app's code."""
    texts = set()
    for path in sorted(Path(GUI).glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "tr":
                text = node.args[0]
                assert isinstance(text, ast.Constant), f"{path.name}:{node.lineno}: write it out"
                texts.add(str(text.value))
    return texts


@pytest.mark.parametrize("code", TRANSLATIONS)
def test_every_message_is_translated(code: str) -> None:
    messages = yaml.safe_load((GUI / f"messages.{code}.yaml").read_text(encoding="utf-8"))
    assert set(messages) == _translatable()
    for text, translated in messages.items():
        fields = re.findall(r"{\w*}", text)
        assert sorted(fields) == sorted(re.findall(r"{\w*}", translated)), text


@pytest.mark.parametrize(
    ("choice", "system", "expected"),
    [
        ("system", "es_ES", "es"),
        ("system", "es-MX", "es"),
        ("system", "de_DE", "en"),
        ("system", "C", "en"),
        ("en", "es_ES", "en"),
        ("es", "en_GB", "es"),
        ("xx", "es_ES", "es"),
    ],
)
def test_language_for_a_choice(choice: str, system: str, expected: str) -> None:
    assert language.resolve(choice, system) == expected


def test_unknown_language_is_refused() -> None:
    with pytest.raises(ValueError, match="use one of en, es"):
        language.use("xx")


def test_settings_and_words_in_spanish(qtbot: QtBot) -> None:
    language.use("es")
    specs = {s.name: s for s in model_specs(get_pfm("hatch")[1], "pfm.settings", group="hatch")}
    assert specs["spacing"].label == "Espacio entre líneas"
    assert specs["spacing"].matches("spacing")  # the name in project files still finds it
    assert all_help()["hatch"]["spacing"].compare  # the pictures need no translation
    dialog = WordsDialog()
    qtbot.addWidget(dialog)
    assert dialog.windowTitle() == "Palabras que se usan aquí"


def test_choosing_a_language(qtbot: QtBot) -> None:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    QSettings().setValue(language.LANGUAGE_KEY, "en")
    window = MainWindow(workers=1)
    qtbot.addWidget(window)
    assert window.language_actions["en"].isChecked()
    window.language_actions["es"].trigger()
    assert "Español" in window.statusBar().currentMessage()
    assert language.current() == "en"  # until the next start
    window.language_actions["en"].trigger()
    assert not window.statusBar().currentMessage()
    window.language_actions["es"].trigger()
    window.close()

    translators = set_language(app)
    try:
        assert language.current() == "es"
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        qtbot.addWidget(box)
        assert box.buttons()[0].text().replace("&", "") == "Cancelar"  # Qt's own texts
    finally:
        for translator in translators:
            app.removeTranslator(translator)


def test_system_language_is_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    monkeypatch.setattr(QLocale, "system", lambda: QLocale("de_DE"))
    assert set_language(app) == []
    assert language.current() == "en"
