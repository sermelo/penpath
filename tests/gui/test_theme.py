"""The app's look: tokens, light/dark stylesheets, theme switching."""

from __future__ import annotations

import re
from dataclasses import fields
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QFontDatabase
from PySide6.QtWidgets import QApplication

from penpath.gui import theme as theme_module
from penpath.gui.main_window import MainWindow
from penpath.gui.theme import (
    DARK,
    LIGHT,
    THEMES,
    Palette,
    ThemeManager,
    icon_file,
    load_fonts,
    stylesheet,
)

_HEX = re.compile(r"#[0-9a-fA-F]{6}\b")


@pytest.fixture
def settings(tmp_path: Path) -> QSettings:
    return QSettings(str(tmp_path / "penpath.ini"), QSettings.Format.IniFormat)


def _manager(qapp: QApplication, settings: QSettings) -> ThemeManager:
    return ThemeManager(qapp, settings)


def test_every_palette_role_is_a_valid_colour() -> None:
    for palette in (LIGHT, DARK):
        for role in fields(Palette):
            assert QColor(getattr(palette, role.name)).isValid(), role.name


def test_stylesheet_uses_only_palette_colours() -> None:
    for palette in (LIGHT, DARK):
        qss = stylesheet(palette)
        allowed = {getattr(palette, f.name).lower() for f in fields(Palette)}
        used = {colour.lower() for colour in _HEX.findall(qss)}
        assert used <= allowed, used - allowed


def test_light_and_dark_stylesheets_differ_only_in_colours() -> None:
    light, dark = stylesheet(LIGHT), stylesheet(DARK)
    assert light != dark
    strip = re.compile(r"#[0-9a-fA-F]{6}|url\([^)]*\)")
    assert strip.sub("", light) == strip.sub("", dark)


def test_bundled_fonts_load(qapp: QApplication) -> None:
    families = load_fonts()
    assert "Inter" in families
    assert "Hanken Grotesk" in families
    assert "Inter" in QFontDatabase.families()


def test_font_licences_ship_with_the_fonts() -> None:
    fonts = Path(theme_module.__file__).parent / "assets" / "fonts"
    for name in ("Inter", "HankenGrotesk"):
        assert (fonts / f"{name}.ttf").is_file()
        assert "Open Font License" in (fonts / f"OFL-{name}.txt").read_text(encoding="utf-8")


def test_icons_are_svg_in_the_given_colour() -> None:
    path = icon_file("undo", LIGHT.primary)
    text = path.read_text(encoding="utf-8")
    assert text.startswith("<svg") and LIGHT.primary in text
    assert icon_file("undo", LIGHT.primary) == path


def test_manager_applies_and_remembers(qapp: QApplication, settings: QSettings) -> None:
    manager = _manager(qapp, settings)
    seen: list[Palette] = []
    manager.changed.connect(seen.append)
    manager.apply("dark")
    assert manager.is_dark and manager.palette is DARK
    assert qapp.styleSheet() == stylesheet(DARK)
    assert settings.value(ThemeManager.SETTING) == "dark"
    manager.apply("light")
    assert manager.name == "light" and seen == [DARK, LIGHT]
    assert _manager(qapp, settings).name == "light"


def test_manager_follows_the_system(
    qapp: QApplication, settings: QSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(theme_module, "system_is_dark", lambda: True)
    manager = _manager(qapp, settings)
    assert manager.name == "system" and manager.is_dark


def test_unknown_saved_theme_falls_back_to_system(qapp: QApplication, settings: QSettings) -> None:
    settings.setValue(ThemeManager.SETTING, "purple")
    assert _manager(qapp, settings).name == "system"
    with pytest.raises(ValueError, match="unknown theme"):
        _manager(qapp, settings).apply("purple")  # type: ignore[arg-type]


def test_window_theme_menu_switches_everything(
    qtbot: object, qapp: QApplication, settings: QSettings
) -> None:
    manager = _manager(qapp, settings)
    manager.apply("light")
    window = MainWindow(theme=manager, workers=1)
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    assert [a.data() for a in window.theme_menu.actions()] == list(THEMES)
    assert window.theme_actions["light"].isChecked()
    window.theme_actions["dark"].trigger()
    assert manager.is_dark and window.theme_actions["dark"].isChecked()
    assert window.canvas.backgroundBrush().color() == QColor(DARK.canvas)
    assert window.history.palette_ is DARK
    assert not window.undo_action.icon().isNull()


def test_group_tints_never_look_selected() -> None:
    for palette in (LIGHT, DARK):
        tints = palette.group_colours()
        assert palette.primary_fixed not in tints
        assert len(set(tints)) >= 3
