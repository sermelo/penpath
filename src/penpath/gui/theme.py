"""Look of the app: design tokens, light and dark stylesheets, fonts and icons.

Built with the ``pyqt6-ui-designer`` design system (Modern Enterprise tokens):
colours, a 4 px spacing grid, radii and type scale are the constants below, and
every colour in the stylesheet, the canvas and the history comes from a
:class:`Palette` (no raw colours elsewhere). Light and dark are two full
palettes, switched wholesale by :class:`ThemeManager`.

Fonts: Inter (body) and Hanken Grotesk (headings) ship with penpath under the
SIL Open Font License (``assets/fonts``); if they cannot be loaded Qt falls back
to the system font. Icons are small SVGs drawn from the palette at run time.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Literal

from PySide6.QtCore import QObject, QSettings, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication

ThemeName = Literal["light", "dark", "system"]
THEMES: tuple[ThemeName, ...] = ("light", "dark", "system")

# -- typography -----------------------------------------------------------------------

FONT_HEADING = "Hanken Grotesk"
FONT_BODY = "Inter"
# (size px, weight, line height px, letter spacing em)
TYPO_HEADLINE_MD = (20, 600, 28, -0.01)
TYPO_HEADLINE_SM = (16, 600, 24, 0.0)
TYPO_BODY_MD = (14, 400, 20, 0.0)
TYPO_BODY_SM = (13, 400, 18, 0.0)
TYPO_LABEL_MD = (12, 600, 16, 0.05)
TYPO_LABEL_SM = (11, 500, 14, 0.0)

# -- spacing (4 px grid) and shape ------------------------------------------------------

SPACING_XS = 4
SPACING_SM = 8
SPACING_MD = 16
SPACING_LG = 24
SPACING_XL = 32
RADIUS_SM = 2
RADIUS_DEFAULT = 4
RADIUS_LG = 8
CONTROL_HEIGHT = 32
"""Height of buttons and single-line inputs (compact row height of the system)."""

FONTS_DIR = Path(__file__).parent / "assets" / "fonts"


@dataclass(frozen=True)
class Palette:
    """Colour roles of one theme (Material-style names, as in the design tokens)."""

    background: str
    surface: str
    surface_lowest: str
    surface_low: str
    surface_high: str
    on_surface: str
    on_surface_variant: str
    outline: str
    outline_variant: str
    primary: str
    on_primary: str
    primary_container: str
    primary_fixed: str
    secondary_container: str
    error: str
    on_error: str
    inverse_surface: str
    inverse_on_surface: str
    success: str
    success_bg: str
    warning: str
    warning_bg: str
    canvas: str
    """Behind the paper or photo in the central canvas."""

    def group_colours(self) -> tuple[str, ...]:
        """Background tints for variant groups in the history, cycled.

        Never the selection colour (``primary_fixed``), so a group member does
        not look selected.
        """
        return (self.success_bg, self.warning_bg, self.secondary_container, self.surface_high)

    def status_colour(self, status: str) -> str | None:
        """Text colour of a node status in the history; ``None`` = normal text."""
        return {
            "ready": self.success,
            "running": self.primary,
            "queued": self.on_surface_variant,
            "failed": self.error,
            "invalid": self.error,
            "cancelled": self.outline,
            "stale": self.warning,
        }.get(status)


LIGHT = Palette(
    background="#faf9ff",
    surface="#e9edff",
    surface_lowest="#ffffff",
    surface_low="#f1f3ff",
    surface_high="#e1e8ff",
    on_surface="#051a3e",
    on_surface_variant="#434654",
    outline="#737685",
    outline_variant="#c3c6d6",
    primary="#003d9b",
    on_primary="#ffffff",
    primary_container="#0052cc",
    primary_fixed="#dae2ff",
    secondary_container="#d4e0f8",
    error="#ba1a1a",
    on_error="#ffffff",
    inverse_surface="#1d3054",
    inverse_on_surface="#edf0ff",
    success="#1e7d4a",
    success_bg="#d1fae5",
    warning="#b45309",
    warning_bg="#fef3c7",
    canvas="#e1e8ff",
)

DARK = Palette(
    background="#0B121F",
    surface="#161C27",
    surface_lowest="#161C27",
    surface_low="#1E2738",
    surface_high="#252D3D",
    on_surface="#edf0ff",
    on_surface_variant="#9ca3b8",
    outline="#3d4560",
    outline_variant="#252D3D",
    primary="#b2c5ff",
    on_primary="#0B121F",
    primary_container="#0040a2",
    primary_fixed="#0040a2",
    secondary_container="#252D3D",
    error="#ffb4ab",
    on_error="#690005",
    inverse_surface="#edf0ff",
    inverse_on_surface="#1d3054",
    success="#6ee7a8",
    success_bg="#12402a",
    warning="#fbbf24",
    warning_bg="#4a3410",
    canvas="#0B121F",
)


# -- icons ------------------------------------------------------------------------------

_ICON_PATHS = {
    "undo": '<path d="M9 14 4 9l5-5"/><path d="M4 9h11a5 5 0 0 1 0 10h-3"/>',
    "redo": '<path d="m15 14 5-5-5-5"/><path d="M20 9H9a5 5 0 0 0 0 10h3"/>',
    "jobs": '<path d="M4 6h16M4 12h16M4 18h10"/>',
    "chevron-down": '<path d="m6 9 6 6 6-6"/>',
    "chevron-right": '<path d="m9 6 6 6-6 6"/>',
    "chevron-up": '<path d="m6 15 6-6 6 6"/>',
    "check": '<path d="m5 12 5 5 9-10"/>',
    "search": '<circle cx="11" cy="11" r="6"/><path d="m20 20-4.5-4.5"/>',
    "reset": '<path d="M4 12a8 8 0 1 0 3-6.2"/><path d="M4 4v5h5"/>',
    "dice": '<rect x="4" y="4" width="16" height="16" rx="3"/>'
    '<circle cx="9" cy="9" r="0.8"/><circle cx="15" cy="15" r="0.8"/>'
    '<circle cx="15" cy="9" r="0.8"/><circle cx="9" cy="15" r="0.8"/>',
    "add": '<path d="M12 5v14M5 12h14"/>',
    "vary": '<rect x="3" y="8" width="8" height="8" rx="1"/><rect x="13" y="4" width="8" '
    'height="8" rx="1"/><rect x="13" y="14" width="8" height="6" rx="1"/>',
    "export": '<path d="M12 4v11M7 9l5-5 5 5"/><path d="M5 15v4h14v-4"/>',
    "suggest": '<path d="M12 3l2 6 6 2-6 2-2 6-2-6-6-2 6-2z"/><path d="M19 16v4M17 18h4"/>',
    "gallery": '<rect x="4" y="4" width="7" height="7" rx="1"/><rect x="13" y="4" width="7" '
    'height="7" rx="1"/><rect x="4" y="13" width="7" height="7" rx="1"/>'
    '<rect x="13" y="13" width="7" height="7" rx="1"/>',
    "help": '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.6 2.2'
    'c-.7.4-1.1.9-1.1 1.8"/>'
    '<circle cx="12" cy="16.8" r="0.6"/>',
    "delete": '<path d="M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12"/>',
}
"""Outline icons (24 px, Material Symbols shapes redrawn as strokes)."""

_icon_dir = tempfile.TemporaryDirectory(prefix="penpath-icons-")


def icon_file(name: str, colour: str) -> Path:
    """Write (once) an icon in a colour and return its SVG file."""
    path = Path(_icon_dir.name) / f"{name}-{colour.lstrip('#').lower()}.svg"
    if not path.exists():
        path.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24" '
            f'fill="none" stroke="{colour}" stroke-width="2" stroke-linecap="round" '
            f'stroke-linejoin="round">{_ICON_PATHS[name]}</svg>\n',
            encoding="utf-8",
        )
    return path


def icon(name: str, palette: Palette) -> QIcon:
    """Return an icon in the palette's muted text colour."""
    return QIcon(str(icon_file(name, palette.on_surface_variant)))


def _url(path: Path) -> str:
    """Return a file path as a QSS ``url()`` (forward slashes on every OS)."""
    return f"url({path.as_posix()})"


# -- stylesheet -------------------------------------------------------------------------


def stylesheet(p: Palette) -> str:
    """Return the application stylesheet for a palette.

    Follows the design system's QSS patterns: tonal surfaces with 1 px borders,
    2 px primary focus ring, every interactive state defined. QSS has no
    ``letter-spacing`` or ``text-transform``, so those token parts are left out.
    """
    check = _url(icon_file("check", p.on_primary))
    down = _url(icon_file("chevron-down", p.on_surface_variant))
    up = _url(icon_file("chevron-up", p.on_surface_variant))
    closed = _url(icon_file("chevron-right", p.on_surface_variant))
    return f"""
QWidget {{
    font-family: '{FONT_BODY}';
    font-size: {TYPO_BODY_MD[0]}px;
    color: {p.on_surface};
}}
QMainWindow, QDialog {{
    background-color: {p.background};
}}
QMainWindow::separator {{
    background: {p.outline_variant};
    width: 1px;
    height: 1px;
}}

/* Scrollbars */
QScrollBar:vertical {{ width: 8px; background: transparent; margin: 0; }}
QScrollBar:horizontal {{ height: 8px; background: transparent; margin: 0; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
    background: {p.outline_variant};
    border-radius: {RADIUS_DEFAULT}px;
    min-height: {SPACING_LG}px;
    min-width: {SPACING_LG}px;
}}
QScrollBar::handle:hover {{ background: {p.outline}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

/* Buttons */
QPushButton {{
    font-size: {TYPO_LABEL_MD[0]}px;
    font-weight: {TYPO_LABEL_MD[1]};
    padding: {SPACING_XS}px {SPACING_MD}px;
    min-height: {CONTROL_HEIGHT - 2 * SPACING_XS - 2}px;
    border-radius: {RADIUS_DEFAULT}px;
    border: 1px solid {p.outline_variant};
    background-color: {p.surface_lowest};
    color: {p.on_surface};
}}
QPushButton:hover {{ background-color: {p.surface_low}; border-color: {p.outline}; }}
QPushButton:pressed {{ background-color: {p.surface}; }}
QPushButton:focus {{ border: 2px solid {p.primary}; }}
QPushButton:disabled {{
    color: {p.outline_variant};
    border-color: {p.outline_variant};
    background-color: {p.surface_low};
}}
QPushButton[class="primary"] {{
    background-color: {p.primary};
    color: {p.on_primary};
    border: 1px solid {p.primary};
}}
QPushButton[class="primary"]:hover {{ background-color: {p.primary_container}; }}
QPushButton[class="primary"]:pressed {{ background-color: {p.primary}; }}
QPushButton[class="primary"]:disabled {{
    background-color: {p.outline_variant};
    border-color: {p.outline_variant};
    color: {p.surface_lowest};
}}
QPushButton[class="ghost"], QToolButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: {RADIUS_DEFAULT}px;
    color: {p.on_surface_variant};
    padding: {SPACING_XS}px {SPACING_SM}px;
}}
QPushButton[class="ghost"]:hover, QToolButton:hover {{
    background-color: {p.surface_high};
    color: {p.on_surface};
}}
QPushButton[class="ghost"]:pressed, QToolButton:pressed, QToolButton:checked {{
    background-color: {p.primary_fixed};
    color: {p.primary};
}}
QToolButton:disabled, QPushButton[class="ghost"]:disabled {{ color: {p.outline_variant}; }}
QToolButton::menu-indicator {{ image: {down}; width: 12px; height: 12px; }}
QPushButton[class="danger"] {{
    background-color: {p.error};
    color: {p.on_error};
    border: 1px solid {p.error};
}}

/* Inputs */
QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background-color: {p.surface_lowest};
    border: 1px solid {p.outline_variant};
    border-radius: {RADIUS_SM}px;
    padding: {SPACING_XS}px {SPACING_SM}px;
    min-height: {CONTROL_HEIGHT - 2 * SPACING_XS - 2}px;
    color: {p.on_surface};
    selection-background-color: {p.primary_fixed};
    selection-color: {p.primary};
}}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{
    border-color: {p.outline};
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QSpinBox:focus,
QDoubleSpinBox:focus, QComboBox:focus {{
    border: 2px solid {p.primary};
    padding: {SPACING_XS - 1}px {SPACING_SM - 1}px;
}}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{
    background-color: {p.surface_low};
    color: {p.outline};
}}
*[hasError="true"] {{ border: 2px solid {p.error}; }}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    border: none;
    background: transparent;
    width: {SPACING_MD}px;
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: {up}; width: 12px; height: 12px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: {down};
    width: 12px;
    height: 12px;
}}
QComboBox::drop-down {{ border: none; width: {SPACING_LG}px; }}
QComboBox::down-arrow {{ image: {down}; width: 14px; height: 14px; }}
QComboBox QAbstractItemView {{
    background-color: {p.surface_lowest};
    border: 1px solid {p.outline_variant};
    border-radius: {RADIUS_LG}px;
    padding: {SPACING_XS}px;
    selection-background-color: {p.primary_fixed};
    selection-color: {p.primary};
    outline: none;
}}

/* Labels */
QLabel[class="headline-md"] {{
    font-family: '{FONT_HEADING}';
    font-size: {TYPO_HEADLINE_MD[0]}px;
    font-weight: {TYPO_HEADLINE_MD[1]};
}}
QLabel[class="headline-sm"] {{
    font-family: '{FONT_HEADING}';
    font-size: {TYPO_HEADLINE_SM[0]}px;
    font-weight: {TYPO_HEADLINE_SM[1]};
}}
QLabel[class="label-md"] {{
    font-size: {TYPO_LABEL_MD[0]}px;
    font-weight: {TYPO_LABEL_MD[1]};
    color: {p.on_surface_variant};
}}
QLabel[class="muted"] {{ color: {p.on_surface_variant}; }}
QToolButton[class="compact"] {{ padding: 4px 2px; }}
QFrame[class="help"] {{
    background: {p.surface_low};
    border: 1px solid {p.outline_variant};
    border-radius: {RADIUS_DEFAULT}px;
}}
QFrame[class="help"] QLabel {{ background: transparent; border: none; }}
QLabel[class="error"] {{ color: {p.error}; font-size: {TYPO_BODY_SM[0]}px; }}
QLabel[class="placeholder"] {{ color: {p.on_surface_variant}; }}
QLabel[changed="true"] {{ color: {p.primary}; font-weight: 600; }}
QLabel a {{ color: {p.primary}; }}

/* Trees and lists (history, filter chain) */
QTreeView, QTreeWidget, QListWidget, QListView {{
    background-color: {p.surface_lowest};
    alternate-background-color: {p.surface_low};
    border: 1px solid {p.outline_variant};
    border-radius: {RADIUS_LG}px;
    padding: {SPACING_XS}px;
    outline: none;
    font-size: {TYPO_BODY_SM[0]}px;
}}
QTreeView::item, QListView::item {{
    min-height: {CONTROL_HEIGHT}px;
    padding: 0 {SPACING_XS}px;
}}
QListView::item {{ border-radius: {RADIUS_DEFAULT}px; }}
QTreeView::item:hover, QListView::item:hover {{ background-color: {p.surface_high}; }}
QTreeView::item:selected, QListView::item:selected {{
    background-color: {p.primary_fixed};
    color: {p.primary};
}}
QTreeView::branch {{ background: transparent; }}
QTreeView::branch:hover {{ background-color: {p.surface_high}; }}
QTreeView::branch:selected {{ background-color: {p.primary_fixed}; }}
QTreeView::branch:has-children:closed {{ image: {closed}; }}
QTreeView::branch:has-children:open {{ image: {down}; }}
QHeaderView {{ background-color: transparent; border: none; }}
QHeaderView::section {{
    background-color: transparent;
    color: {p.on_surface_variant};
    font-size: {TYPO_LABEL_MD[0]}px;
    font-weight: {TYPO_LABEL_MD[1]};
    padding: {SPACING_XS}px {SPACING_SM}px;
    border: none;
    border-bottom: 1px solid {p.outline_variant};
}}

/* Docks, cards, tabs */
QDockWidget {{
    font-family: '{FONT_HEADING}';
    font-size: {TYPO_HEADLINE_SM[0] - 2}px;
    font-weight: {TYPO_HEADLINE_SM[1]};
    color: {p.on_surface};
}}
QDockWidget::title {{
    background: {p.background};
    padding: {SPACING_SM}px {SPACING_MD}px;
    text-align: left;
}}
QDockWidget > QWidget {{ background: {p.background}; }}
QFrame[class="card"] {{
    background-color: {p.surface_lowest};
    border: 1px solid {p.outline_variant};
    border-radius: {RADIUS_LG}px;
}}
QFrame[class="divider"] {{ background-color: {p.outline_variant}; max-height: 1px; border: none; }}
QTabWidget::pane {{
    border: 1px solid {p.outline_variant};
    border-radius: {RADIUS_LG}px;
    background: {p.surface_lowest};
    top: -1px;
}}
QTabWidget[documentMode="true"]::pane {{ border: none; background: transparent; }}
QTabBar {{ qproperty-drawBase: 0; border-bottom: 1px solid {p.outline_variant}; }}
QScrollArea {{ background: transparent; border: none; }}
QWidget#scrollPage {{ background: transparent; }}
QTabBar::tab {{
    padding: {SPACING_SM}px {SPACING_MD}px;
    font-size: {TYPO_LABEL_MD[0]}px;
    font-weight: {TYPO_LABEL_MD[1]};
    color: {p.on_surface_variant};
    border: none;
    border-bottom: 2px solid transparent;
    background: transparent;
}}
QTabBar::tab:selected {{ color: {p.primary}; border-bottom: 2px solid {p.primary}; }}
QTabBar::tab:hover:!selected {{ color: {p.on_surface}; background: {p.surface_low}; }}

/* Check boxes */
QCheckBox {{ spacing: {SPACING_SM}px; }}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border: 2px solid {p.outline};
    border-radius: {RADIUS_SM}px;
    background: {p.surface_lowest};
}}
QCheckBox::indicator:hover {{ border-color: {p.primary}; }}
QCheckBox::indicator:checked {{
    background-color: {p.primary};
    border-color: {p.primary};
    image: {check};
}}
QCheckBox::indicator:disabled {{ border-color: {p.outline_variant}; }}

/* Sliders */
QSlider::groove:horizontal {{ height: 4px; background: {p.surface_high}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    width: 16px;
    height: 16px;
    background: {p.primary};
    border-radius: 8px;
    margin: -6px 0;
}}
QSlider::handle:horizontal:hover {{ background: {p.primary_container}; }}
QSlider::sub-page:horizontal {{ background: {p.primary}; border-radius: 2px; }}
QSlider::handle:horizontal:disabled {{ background: {p.outline_variant}; }}

/* Menus, tool bar, status bar, tool tips */
QMenuBar {{
    background-color: {p.background};
    border-bottom: 1px solid {p.outline_variant};
    padding: 2px {SPACING_SM}px;
}}
QMenuBar::item {{ padding: {SPACING_XS}px {SPACING_SM}px; border-radius: {RADIUS_DEFAULT}px; }}
QMenuBar::item:selected {{ background-color: {p.surface_high}; }}
QMenu {{
    background-color: {p.surface_lowest};
    border: 1px solid {p.outline_variant};
    border-radius: {RADIUS_LG}px;
    padding: {SPACING_XS}px;
}}
QMenu::item {{
    padding: {SPACING_SM}px {SPACING_LG}px {SPACING_SM}px {SPACING_MD}px;
    border-radius: {RADIUS_DEFAULT}px;
}}
QMenu::item:selected {{ background-color: {p.surface_low}; }}
QMenu::item:disabled {{ color: {p.outline}; }}
QMenu::separator {{
    height: 1px;
    background: {p.outline_variant};
    margin: {SPACING_XS}px {SPACING_SM}px;
}}
QMenu::indicator:checked {{
    image: {_url(icon_file("check", p.primary))};
    width: 14px;
    height: 14px;
}}
QToolBar {{
    background: {p.background};
    border: none;
    border-bottom: 1px solid {p.outline_variant};
    padding: {SPACING_XS}px {SPACING_SM}px;
    spacing: {SPACING_XS}px;
}}
QToolBar::separator {{
    background: {p.outline_variant};
    width: 1px;
    margin: {SPACING_XS}px {SPACING_SM}px;
}}
QStatusBar {{
    background-color: {p.background};
    border-top: 1px solid {p.outline_variant};
    color: {p.on_surface_variant};
    font-size: {TYPO_LABEL_SM[0]}px;
}}
QStatusBar QLabel {{ color: {p.on_surface_variant}; font-size: {TYPO_LABEL_SM[0]}px; }}
QToolTip {{
    background-color: {p.inverse_surface};
    color: {p.inverse_on_surface};
    border: none;
    border-radius: {RADIUS_SM}px;
    padding: {SPACING_XS}px {SPACING_SM}px;
    font-size: {TYPO_LABEL_SM[0] + 1}px;
}}
QGraphicsView {{ border: none; background: {p.canvas}; }}
QProgressBar {{
    background-color: {p.surface_high};
    border: none;
    border-radius: 2px;
    max-height: 4px;
}}
QProgressBar::chunk {{ background-color: {p.primary}; border-radius: 2px; }}
"""


# -- fonts and the manager --------------------------------------------------------------

_fonts_loaded: list[str] = []


def load_fonts() -> list[str]:
    """Register the bundled fonts once; return the families Qt found."""
    if not _fonts_loaded:
        for font_file in sorted(FONTS_DIR.glob("*.ttf")):
            font_id = QFontDatabase.addApplicationFont(str(font_file))
            if font_id >= 0:
                _fonts_loaded.extend(QFontDatabase.applicationFontFamilies(font_id))
    return list(_fonts_loaded)


def system_is_dark() -> bool:
    """Whether the desktop asks for a dark theme (Qt 6.5+ colour scheme hint)."""
    hints = QGuiApplication.styleHints()
    return bool(hints.colorScheme() == Qt.ColorScheme.Dark)


class ThemeManager(QObject):
    """Applies a theme to the application and remembers the choice (``QSettings``).

    Signals
    -------
    changed(Palette)
        After a theme was applied; widgets that paint with palette colours
        (canvas, history) repaint from it.
    """

    changed = Signal(object)
    SETTING = "appearance/theme"

    def __init__(self, app: QApplication, settings: QSettings | None = None) -> None:
        super().__init__(app)
        self.app = app
        self._settings = settings if settings is not None else QSettings()
        load_fonts()
        font = QFont()
        font.setFamilies([FONT_BODY, app.font().family()])
        font.setPixelSize(TYPO_BODY_MD[0])
        app.setFont(font)
        saved = str(self._settings.value(self.SETTING, "system"))
        self._name: ThemeName = saved if saved in THEMES else "system"
        self.palette: Palette = LIGHT
        self.apply(self._name)

    @property
    def name(self) -> ThemeName:
        """The chosen theme: ``light``, ``dark`` or ``system``."""
        return self._name

    @property
    def is_dark(self) -> bool:
        """Whether the dark palette is in use."""
        return self.palette is DARK

    def apply(self, name: ThemeName) -> None:
        """Switch to a theme (``system`` follows the desktop) and remember it."""
        if name not in THEMES:
            raise ValueError(f"unknown theme {name!r}: use light, dark or system")
        self._name = name
        dark = name == "dark" or (name == "system" and system_is_dark())
        self.palette = DARK if dark else LIGHT
        self.app.setStyleSheet(stylesheet(self.palette))
        self._settings.setValue(self.SETTING, name)
        self.changed.emit(self.palette)


def palette_colours(palette: Palette) -> dict[str, QColor]:
    """Every role of a palette as a ``QColor`` (for painting code)."""
    return {f.name: QColor(getattr(palette, f.name)) for f in fields(palette)}


__all__ = [
    "CONTROL_HEIGHT",
    "DARK",
    "FONT_BODY",
    "FONT_HEADING",
    "LIGHT",
    "RADIUS_DEFAULT",
    "RADIUS_LG",
    "RADIUS_SM",
    "SPACING_LG",
    "SPACING_MD",
    "SPACING_SM",
    "SPACING_XL",
    "SPACING_XS",
    "THEMES",
    "Palette",
    "ThemeManager",
    "ThemeName",
    "icon",
    "icon_file",
    "load_fonts",
    "palette_colours",
    "stylesheet",
    "system_is_dark",
]
