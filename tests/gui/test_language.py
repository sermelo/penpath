"""The desktop app in Spanish: complete, consistent and easy to switch (#428)."""

from __future__ import annotations

import ast
import re
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from PIL import Image
from PySide6.QtCore import QLocale, QSettings
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QComboBox,
    QDialogButtonBox,
    QLabel,
    QPushButton,
    QTabWidget,
    QTreeWidget,
    QWidget,
)
from pytestqt.qtbot import QtBot

from penpath.core import machine, machine_report
from penpath.core.drawing.registry import get_pfm, get_pfm_description, list_pfms
from penpath.core.suggest import RULES, PhotoFacts, advise
from penpath.gui import language
from penpath.gui.app import set_language
from penpath.gui.compare import BatchExportDialog, CompareView
from penpath.gui.crop_dialog import CropDialog
from penpath.gui.export import ExportDialog
from penpath.gui.fields import model_specs
from penpath.gui.gallery import StyleGallery
from penpath.gui.help_panel import WordsDialog
from penpath.gui.help_text import HELP_FILE, all_help, load_help
from penpath.gui.machine_dialog import PAGES, MachineDialog
from penpath.gui.main_window import MainWindow
from penpath.gui.mask_editor import MaskEditor
from penpath.gui.parts_dialog import PartsDialog
from penpath.gui.suggestions import SuggestDialog
from penpath.gui.variations import VariationsDialog

GUI = HELP_FILE.parent
TRANSLATIONS = [code for code in language.LANGUAGES if code != language.ENGLISH]
FACTS = PhotoFacts(
    width=300,
    height=200,
    noise=0.5,
    tone_range=0.3,
    dark=0.2,
    colour=60.0,
    flat_colour=0.1,
    edges=0.08,
    straight=0.05,
    upright=0.2,
    skin=0.0,
    subject=0.4,
)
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


def machine_texts() -> set[str]:
    """Collect the questions about a machine, their choices and the notes on the answers."""
    texts = {firmware.label for firmware in machine._FIRMWARE.values()}
    for ask in machine._ASKS:
        texts |= {
            ask.question.text,
            ask.question.help,
            *(label for _, label in ask.question.choices),
        }
    for module in (machine, machine_report):
        for node in ast.walk(ast.parse(Path(module.__file__).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Note":
                where = f"{module.__name__}:{node.lineno}"
                assert isinstance(node.args[0], ast.Constant), f"{where}: write it out"
                texts.add(str(node.args[0].value))
    return texts - {""}


def _translatable() -> set[str]:
    """Collect the English texts passed to ``tr``, ``trn`` and ``mark`` in the app's code."""
    texts = {get_pfm_description(name) for name in list_pfms()}
    for ink in (0.0, 0.5):  # with the background kept, and cut away
        texts |= {
            s.reason for rule in RULES.values() for s in rule(replace(FACTS, background_ink=ink))
        }
    texts |= machine_texts()
    for path in sorted(Path(GUI).glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            name = getattr(node.func, "id", "") if isinstance(node, ast.Call) else ""
            if isinstance(node, ast.Call) and name in ("tr", "trn", "mark"):
                for text in node.args[1:3] if name == "trn" else node.args[:1]:
                    where = f"{path.name}:{node.lineno}: write it out"
                    assert isinstance(text, ast.Constant), where
                    texts.add(str(text.value))
    return texts


@pytest.mark.parametrize("code", TRANSLATIONS)
def test_every_message_is_translated(code: str) -> None:
    messages = yaml.safe_load((GUI / f"messages.{code}.yaml").read_text(encoding="utf-8"))
    assert set(messages) == _translatable()
    for text, translated in messages.items():
        fields = re.findall(r"{[^}]*}", text)
        assert sorted(fields) == sorted(re.findall(r"{[^}]*}", translated)), text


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


def test_system_language_is_the_default(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(QLocale, "system", lambda: QLocale("de_DE"))
    assert set_language(qapp) == []
    assert language.current() == "en"


def _shown(root: QWidget) -> set[str]:
    """Return every text of a window: labels, buttons, menus, tips, lists, tabs, suffixes."""
    texts: set[str] = set()
    for widget in [root, *root.findChildren(QWidget)]:
        texts |= {widget.windowTitle(), widget.toolTip(), widget.whatsThis()}
        for name in ("text", "title", "placeholderText", "prefix", "suffix"):
            value = getattr(widget, name, None)
            if callable(value):
                texts.add(str(value()))
        if isinstance(widget, QComboBox):
            texts |= {widget.itemText(i) for i in range(widget.count())}
        elif isinstance(widget, QTabWidget):
            texts |= {widget.tabText(i).split(" \u2022")[0] for i in range(widget.count())}
        elif isinstance(widget, QTreeWidget):
            texts |= {widget.headerItem().text(i) for i in range(widget.columnCount())}
    for action in root.findChildren(QAction):
        texts |= {action.text(), action.toolTip()}
    return texts - {""}


def test_no_english_left_in_the_windows(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A translated text that a window still shows in English was not passed through ``say``."""
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    QSettings().setValue(language.LANGUAGE_KEY, "es")
    translators = set_language(app)  # with Qt's own buttons
    spanish = yaml.safe_load((GUI / "messages.es.yaml").read_text(encoding="utf-8"))
    english = {text for text, translated in spanish.items() if text != translated}
    # Also the name of a value to type, or a word of both languages.
    english -= {"image", "draw", "none", "Original", "Inspector"}
    photo = tmp_path / "foto.png"
    picture = Image.radial_gradient("L").resize((60, 60)).convert("RGB")
    picture.save(photo)
    window = MainWindow(workers=1, use_vpype=False)
    qtbot.addWidget(window)
    window.ask_save = lambda: "discard"
    window.ask_leave = lambda: "discard"
    window.open_photo(photo)
    node = window.use_style("hatch")
    assert node is not None
    window.inspector.edit_many({"frame": "band", "pfm.settings.spacing": 2.0})
    windows: list[QWidget] = [window, window.node_actions(node.id)]
    windows.append(CropDialog(picture, window))
    windows.extend(MaskEditor(picture, mode, parent=window) for mode in ("cutout", "erase"))
    windows.append(PartsDialog(picture, "hatch", parent=window))
    batch = BatchExportDialog(window._session(), [node.id], window)
    windows.extend((ExportDialog(window, node.id), batch, CompareView(window)))
    windows.append(StyleGallery(window))
    for facts in (FACTS, replace(FACTS, person=True, background_ink=0.5, noise=9.0, dark=0.9)):
        suggestions = SuggestDialog(window, node)
        advice = advise(facts, models=not facts.person)
        suggestions.show_advice(advice, ["failed"] * len(advice.suggestions))
        windows.append(suggestions)
    for answers in (
        {},
        {"type": "printer", "name": "m", "firmware": "klipper", "bed": "220x220"},
        {"type": "plotter", "name": "m", "firmware": "grbl", "origin": "back-left"},
        {"type": "vplotter", "name": "m", "firmware": "marlin", "motor_distance": "900"},
    ):
        for page in range(len(PAGES)):
            questions = MachineDialog(window)
            questions.answers, questions.page = dict(answers), page
            questions._show_page()
            windows.append(questions)
    dialog = VariationsDialog(
        window.inspector.field_specs(), node, keys=["pfm.settings.spacing"], parent=window
    )
    windows.append(dialog)
    try:
        for shown in windows:
            left = sorted(_shown(shown) & english)
            assert left == [], type(shown).__name__
        assert "Aplicar" in _shown(window)
        assert {b.text() for b in dialog.findChildren(QPushButton)} >= {"Crear variantes"}
    finally:
        for shown in reversed(windows):
            shown.close()
        for translator in translators:
            app.removeTranslator(translator)


@pytest.mark.parametrize("code", list(language.LANGUAGES))
def test_image_editors_fit_their_texts(qtbot: QtBot, code: str) -> None:
    """The side panels are as wide as their buttons and labels need."""
    language.use(code)
    picture = Image.new("RGB", (60, 60), "white")
    for dialog in (
        CropDialog(picture),
        MaskEditor(picture, "cutout"),
        MaskEditor(picture, "erase"),
        PartsDialog(picture, "hatch"),
    ):
        qtbot.addWidget(dialog)
        dialog.show()
        qtbot.waitExposed(dialog)
        for button in dialog.findChildren(QAbstractButton):
            if button.isVisible() and button.text():
                assert button.width() >= button.sizeHint().width(), button.text()
        for label in dialog.findChildren(QLabel):
            if label.isVisible() and label.text() and not label.wordWrap():
                assert label.width() >= label.sizeHint().width(), label.text()
