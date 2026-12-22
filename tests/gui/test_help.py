"""The settings' help in plain words: complete, readable, reachable (#427)."""

from __future__ import annotations

import inspect
import re

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel
from pytestqt.qtbot import QtBot

from penpath.core.drawing.registry import get_pfm, list_pfms
from penpath.core.image.pipeline import get_filter, list_filters
from penpath.core.models import Frame, ImageRef, Paper, Pen, TextItem
from penpath.gui.fields import FieldSpec, model_specs
from penpath.gui.form import Form
from penpath.gui.help_panel import WordsDialog
from penpath.gui.help_text import COMMON, FILTERS, PICTURES, TERMS, all_help, help_for, plain
from penpath.gui.inspector import FRAME_BASIC, IMAGE_BASIC, STYLE_BASIC, TEXT_BASIC, FilterChain

IMAGE_SKIPPED = ("path", "filters", "points", "dpi")
PAPER_BASIC = ("name", "width_mm", "height_mm", "margin_mm", "fit")
MARKUP = re.compile(r"`|:\w+:|\bNone\b|\bTrue\b|\bFalse\b|\w_\w|\bluminance\b|\bPFM\b")


def _groups() -> dict[str, list[FieldSpec]]:
    """Every form of the Inspector."""
    groups = {
        "image": model_specs(ImageRef, "image", skip=IMAGE_SKIPPED, basic=IMAGE_BASIC),
        "pen": model_specs(Pen, "pen"),
        "paper": model_specs(Paper, "paper", basic=PAPER_BASIC),
        "text": model_specs(TextItem, "text.0", basic=TEXT_BASIC),
        "frame": model_specs(Frame, "frame", skip=("style",), basic=FRAME_BASIC),
    }
    for style in list_pfms():
        groups[style] = model_specs(
            get_pfm(style)[1], "pfm.settings", basic=STYLE_BASIC, group=style
        )
    return groups


def test_every_setting_has_a_plain_explanation() -> None:
    """Add a text to help_text.yaml when a setting is added."""
    missing = [
        f"{group}.{spec.name}"
        for group, specs in _groups().items()
        for spec in specs
        if help_for(group, spec.name) is None
    ]
    assert missing == []


def test_every_filter_and_its_values_are_explained() -> None:
    texts = all_help()[FILTERS]
    assert sorted(texts) == list_filters()
    hidden = {
        "pixels_per_mm",
        "skin_mask",
        "aliases",
        "image",
        "palette_mode",
    }  # not typed by the user
    renamed = {"from_hue": "from", "to_hue": "to"}
    advanced = {"protect_mm", "smooth_mm", "protect_px", "smooth_px"}  # in docs/CLI.md only
    for name, text in texts.items():
        parameters = {renamed.get(p, p) for p in inspect.signature(get_filter(name)).parameters}
        assert parameters - hidden - advanced == set(text.args), name


def test_every_picture_is_drawn_and_shown(qtbot: QtBot) -> None:
    compared = {
        f"{group}.{name}"
        for group, entries in all_help().items()
        for name, text in entries.items()
        if text.compare
    }
    assert compared == {path.stem for path in PICTURES.glob("*.png")}  # none missing, none left
    form = Form(model_specs(get_pfm("hatch")[1], "pfm.settings", group="hatch"))
    qtbot.addWidget(form)
    panel = form.rows["pfm.settings.join_runs"].panel
    assert not panel.picture.pixmap().isNull()
    assert panel.picture.accessibleName() == "The same drawing with Off and with On"
    assert not hasattr(form.rows["pfm.settings.jitter"].panel, "picture")


def test_every_text_belongs_to_a_setting() -> None:
    groups = _groups()
    stale = [
        f"{group}.{name}"
        for group, entries in all_help().items()
        if group not in {COMMON, TERMS, FILTERS}
        for name in entries
        if name not in {spec.name for spec in groups.get(group, [])}
    ]
    assert stale == []


@pytest.mark.parametrize("group", sorted(all_help()))
def test_texts_have_no_code_names_or_markup(group: str) -> None:
    for name, text in all_help()[group].items():
        for part in (text.label, text.short, text.more):
            assert not MARKUP.search(part), f"{group}.{name}: {part}"
        assert text.short.endswith("."), f"{group}.{name}"
        assert text.more, f"{group}.{name}"
        assert len(text.short) <= 110, f"{group}.{name}: one short sentence"


def test_labels_are_unique_within_a_form() -> None:
    for group, specs in _groups().items():
        labels = [spec.label for spec in specs]
        assert len(labels) == len(set(labels)), group


def test_docstrings_lose_their_markup() -> None:
    text = "Uses :func:`penpath.core.x.upscale` and :mod:`~penpath.core.cutout`; ``auto`` is on."
    assert plain(text) == "Uses upscale and cutout; auto is on."


def test_question_mark_and_f1_open_and_close_the_panel(qtbot: QtBot) -> None:
    form = Form(model_specs(get_pfm("hatch")[1], "pfm.settings", basic=2, group="hatch"))
    qtbot.addWidget(form)
    form.show()
    qtbot.waitExposed(form)
    row = form.rows["pfm.settings.spacing"]
    assert row.label.text() == "Space between lines"
    assert row.panel.isHidden()

    qtbot.mouseClick(row.help, Qt.MouseButton.LeftButton)
    assert row.panel.isVisible()
    assert "Lower it for a darker drawing" in row.panel.text()
    assert "pfm.settings.spacing" in row.panel.text()  # for people who use project files too

    form.activateWindow()
    row.editor.setFocus()
    qtbot.waitUntil(form.isActiveWindow)
    row.help.f1.activated.emit()  # F1
    assert row.panel.isHidden()

    row.help.setChecked(True)
    form.search("no such setting")
    assert row.panel.isHidden()
    form.search("darker drawing")  # the explanation is searched too
    assert row.panel.isVisible()


def test_words_dialog_explains_every_term(qtbot: QtBot) -> None:
    dialog = WordsDialog()
    qtbot.addWidget(dialog)
    shown = "\n".join(label.text() for label in dialog.findChildren(QLabel))
    for word in ("Style", "Seed", "Draft", "Variation", "Pen lift"):
        assert word in all_help()[TERMS]
        assert all_help()[TERMS][word].short in shown


def test_a_filter_is_explained_with_its_values(qtbot: QtBot) -> None:
    chain = FilterChain()
    qtbot.addWidget(chain)
    chain.show()
    chain.help.click()
    assert "before it is drawn" in chain.panel.text()  # nothing selected yet
    chain.add("denoise")
    assert chain.panel.isVisible()
    assert "grain" in chain.panel.text() and "strength = 0 to 3" in chain.panel.text()
    chain.add("invert")
    assert "negative" in chain.panel.text() and "grain" not in chain.panel.text()
    assert "Values you can type" not in chain.panel.text()

    def shown() -> list[str]:
        return [label.text() for label in chain.panel.findChildren(QLabel) if label.isVisible()]

    # Nothing left of the filter before (Qt shows new labels from the event loop).
    qtbot.waitUntil(lambda: shown() == chain.panel.text().split("\n"))
    chain.help.click()
    assert chain.panel.isHidden()
