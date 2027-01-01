"""Light / dark (day / night) UI themes.

``apply_theme`` configures the ``QApplication`` with a Fusion style, a matching
``QPalette`` and a global stylesheet.  Widgets that used to hard-code colours
(log browser, link labels, danger labels) carry a ``themeRole`` dynamic
property instead, so a single stylesheet swap re-themes every open window.

:func:`theme_notifier` provides a ``theme_changed(str)`` Qt signal for widgets
that need to refresh non-QSS content (e.g. the HTML log colours).
"""

from __future__ import annotations

import re
from typing import Any, Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

THEME_LIGHT = "light"
THEME_DARK = "dark"
DEFAULT_THEME = THEME_LIGHT
THEMES = (THEME_LIGHT, THEME_DARK)
THEME_LABELS = {THEME_LIGHT: "白天", THEME_DARK: "黑夜"}

_TOKENS: dict[str, dict[str, str]] = {
    THEME_LIGHT: {
        "window": "#f3f4f6",
        "base": "#ffffff",
        "alt": "#f7f8fa",
        "text": "#1f2328",
        "muted": "#6e7781",
        "disabled": "#9aa1a9",
        "button": "#ffffff",
        "button_hover": "#eef4ff",
        "button_pressed": "#dce8fb",
        "border": "#d0d5dd",
        "input_border": "#c4cad3",
        "highlight": "#2563eb",
        "highlight_text": "#ffffff",
        "accent": "#2563eb",
        "link": "#1d4ed8",
        "danger": "#dc2626",
        "primary": "#2563eb",
        "primary_hover": "#1d4ed8",
        "primary_pressed": "#1e40af",
        "primary_text": "#ffffff",
        "scrollbar": "#c2c8d0",
        "tooltip_bg": "#1f2937",
        "tooltip_text": "#f9fafb",
        "log_bg": "#ffffff",
        "log_text": "#1f2328",
    },
    THEME_DARK: {
        "window": "#1b1d21",
        "base": "#141619",
        "alt": "#1f2226",
        "text": "#e7e9ec",
        "muted": "#9aa1ab",
        "disabled": "#5f6670",
        "button": "#2a2d33",
        "button_hover": "#353a42",
        "button_pressed": "#424955",
        "border": "#343841",
        "input_border": "#3f444e",
        "highlight": "#3b82f6",
        "highlight_text": "#ffffff",
        "accent": "#60a5fa",
        "link": "#7cb3ff",
        "danger": "#f87171",
        "primary": "#3b82f6",
        "primary_hover": "#2563eb",
        "primary_pressed": "#1d4ed8",
        "primary_text": "#ffffff",
        "scrollbar": "#4a505a",
        "tooltip_bg": "#343841",
        "tooltip_text": "#f3f4f6",
        "log_bg": "#111316",
        "log_text": "#e7e9ec",
    },
}

# Named / common colours used by log HTML fragments, remapped for dark mode so
# they stay readable on the dark log background.
_DARK_LOG_COLORS: dict[str, str] = {
    "black": "#e6e6e6",
    "green": "#5fd75f",
    "red": "#ff6b6b",
    "blue": "#6ea8fe",
    "purple": "#c792ea",
    "pink": "#ff9ecb",
    "orange": "#ffb86c",
    "gray": "#9aa0a6",
    "grey": "#9aa0a6",
    "#0000ff": "#6ea8fe",
    "#000080": "#8ab4ff",
    "#008000": "#5fd75f",
    "#ff0000": "#ff6b6b",
}

_current_theme = DEFAULT_THEME
_notifier: Optional["_ThemeNotifier"] = None


class _ThemeNotifier(QObject):
    theme_changed = Signal(str)


def theme_notifier() -> _ThemeNotifier:
    """Return the process-wide object broadcasting theme changes."""
    global _notifier
    if _notifier is None:
        _notifier = _ThemeNotifier()
    return _notifier


def normalize_theme(value: Any) -> str:
    """Coerce ``value`` to ``"light"`` or ``"dark"`` (defaults to light)."""
    text = str(value or "").strip().lower()
    if text in ("dark", "night", "黑夜", "夜间", "深色", "暗色"):
        return THEME_DARK
    return THEME_LIGHT


def theme_label(theme: Any) -> str:
    return THEME_LABELS[normalize_theme(theme)]


def other_theme(theme: Any) -> str:
    return THEME_LIGHT if normalize_theme(theme) == THEME_DARK else THEME_DARK


def current_theme() -> str:
    return _current_theme


def theme_tokens(theme: Any) -> dict[str, str]:
    return dict(_TOKENS[normalize_theme(theme)])


def theme_color(role: str, theme: Any = None) -> str:
    tokens = _TOKENS[normalize_theme(theme if theme is not None else _current_theme)]
    return tokens.get(role, "#000000")


def build_palette(theme: Any) -> QPalette:
    c = theme_tokens(theme)
    role = QPalette.ColorRole
    group = QPalette.ColorGroup
    pal = QPalette()
    text = QColor(c["text"])
    pal.setColor(role.Window, QColor(c["window"]))
    pal.setColor(role.WindowText, text)
    pal.setColor(role.Base, QColor(c["base"]))
    pal.setColor(role.AlternateBase, QColor(c["alt"]))
    pal.setColor(role.ToolTipBase, QColor(c["tooltip_bg"]))
    pal.setColor(role.ToolTipText, QColor(c["tooltip_text"]))
    pal.setColor(role.Text, text)
    pal.setColor(role.PlaceholderText, QColor(c["muted"]))
    pal.setColor(role.Button, QColor(c["button"]))
    pal.setColor(role.ButtonText, text)
    pal.setColor(role.BrightText, QColor("#ff5252"))
    pal.setColor(role.Highlight, QColor(c["highlight"]))
    pal.setColor(role.HighlightedText, QColor(c["highlight_text"]))
    pal.setColor(role.Link, QColor(c["link"]))
    pal.setColor(role.LinkVisited, QColor(c["link"]))
    pal.setColor(role.Mid, QColor(c["border"]))
    pal.setColor(role.Dark, QColor(c["border"]))
    pal.setColor(role.Midlight, QColor(c["button_hover"]))
    pal.setColor(role.Light, QColor(c["button_hover"]))
    for disabled_role in (role.WindowText, role.Text, role.ButtonText):
        pal.setColor(group.Disabled, disabled_role, QColor(c["disabled"]))
    pal.setColor(group.Disabled, role.Base, QColor(c["window"]))
    pal.setColor(group.Disabled, role.Button, QColor(c["window"]))
    pal.setColor(group.Disabled, role.Highlight, QColor(c["disabled"]))
    pal.setColor(group.Disabled, role.HighlightedText, QColor(c["window"]))
    return pal


def build_stylesheet(theme: Any) -> str:
    c = theme_tokens(theme)
    return f"""
QToolTip {{
    background-color: {c['tooltip_bg']};
    color: {c['tooltip_text']};
    border: 1px solid {c['border']};
    border-radius: 4px;
    padding: 4px 8px;
}}
QPushButton {{
    background-color: {c['button']};
    color: {c['text']};
    border: 1px solid {c['border']};
    border-radius: 6px;
    padding: 5px 14px;
    min-height: 20px;
}}
QPushButton:hover {{
    background-color: {c['button_hover']};
    border-color: {c['accent']};
}}
QPushButton:pressed {{
    background-color: {c['button_pressed']};
}}
QPushButton:focus {{
    border-color: {c['accent']};
}}
QPushButton:disabled {{
    background-color: {c['window']};
    color: {c['disabled']};
    border-color: {c['border']};
}}
QPushButton:default {{
    background-color: {c['primary']};
    color: {c['primary_text']};
    border-color: {c['primary']};
    font-weight: 600;
}}
QPushButton:default:hover {{
    background-color: {c['primary_hover']};
    border-color: {c['primary_hover']};
}}
QPushButton:default:pressed {{
    background-color: {c['primary_pressed']};
    border-color: {c['primary_pressed']};
}}
QPushButton:default:disabled {{
    background-color: {c['window']};
    color: {c['disabled']};
    border-color: {c['border']};
}}
QLineEdit, QPlainTextEdit, QTextEdit, QTextBrowser {{
    background-color: {c['base']};
    color: {c['text']};
    border: 1px solid {c['input_border']};
    border-radius: 6px;
    padding: 4px 6px;
    selection-background-color: {c['highlight']};
    selection-color: {c['highlight_text']};
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QTextBrowser:focus {{
    border-color: {c['accent']};
}}
QLineEdit:disabled, QPlainTextEdit:disabled, QTextEdit:disabled {{
    background-color: {c['window']};
    color: {c['disabled']};
}}
QComboBox QAbstractItemView {{
    background-color: {c['base']};
    color: {c['text']};
    border: 1px solid {c['border']};
    outline: 0;
    selection-background-color: {c['highlight']};
    selection-color: {c['highlight_text']};
}}
QListWidget, QTreeWidget, QTableWidget, QTableView, QListView, QTreeView {{
    background-color: {c['base']};
    alternate-background-color: {c['alt']};
    color: {c['text']};
    border: 1px solid {c['border']};
    border-radius: 6px;
    outline: 0;
    selection-background-color: {c['highlight']};
    selection-color: {c['highlight_text']};
    gridline-color: {c['border']};
}}
QListWidget::item, QTreeWidget::item, QTableWidget::item {{
    padding: 4px 6px;
}}
QListWidget::item:hover, QTreeWidget::item:hover {{
    background-color: {c['button_hover']};
}}
QListWidget::item:selected, QTreeWidget::item:selected {{
    background-color: {c['highlight']};
    color: {c['highlight_text']};
}}
QListWidget:disabled, QTreeWidget:disabled, QTableWidget:disabled {{
    color: {c['disabled']};
}}
QHeaderView::section {{
    background-color: {c['button']};
    color: {c['text']};
    border: 0px;
    border-right: 1px solid {c['border']};
    border-bottom: 1px solid {c['border']};
    padding: 5px 8px;
    font-weight: 600;
}}
QTableCornerButton::section {{
    background-color: {c['button']};
    border: 0px;
    border-right: 1px solid {c['border']};
    border-bottom: 1px solid {c['border']};
}}
QTabWidget::pane {{
    border: 1px solid {c['border']};
    border-radius: 6px;
    top: -1px;
    background-color: {c['base']};
}}
QTabBar::tab {{
    background-color: {c['window']};
    color: {c['text']};
    border: 1px solid {c['border']};
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 5px 14px;
    margin-right: 3px;
}}
QTabBar::tab:selected {{
    background-color: {c['base']};
    border-color: {c['accent']};
}}
QTabBar::tab:hover:!selected {{
    background-color: {c['button_hover']};
}}
QMenu {{
    background-color: {c['base']};
    color: {c['text']};
    border: 1px solid {c['border']};
    border-radius: 6px;
    padding: 4px;
}}
QMenu::item {{
    padding: 6px 24px 6px 12px;
    border-radius: 4px;
}}
QMenu::item:selected {{
    background-color: {c['highlight']};
    color: {c['highlight_text']};
}}
QMenu::separator {{
    height: 1px;
    background-color: {c['border']};
    margin: 4px 6px;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px 1px 2px 1px;
}}
QScrollBar::handle:vertical {{
    background: {c['scrollbar']};
    min-height: 28px;
    border-radius: 4px;
}}
QScrollBar::handle:vertical:hover {{
    background: {c['accent']};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 1px 2px 1px 2px;
}}
QScrollBar::handle:horizontal {{
    background: {c['scrollbar']};
    min-width: 28px;
    border-radius: 4px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {c['accent']};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: transparent;
}}
QTextBrowser[themeRole="log"] {{
    background-color: {c['log_bg']};
    color: {c['log_text']};
    border: 1px solid {c['border']};
    border-radius: 6px;
    padding: 2px;
}}
QLabel[themeRole="link"] {{ color: {c['link']}; }}
QLabel[themeRole="accent"] {{ color: {c['accent']}; }}
QLabel[themeRole="danger"] {{ color: {c['danger']}; }}
QLabel[themeRole="muted"] {{ color: {c['muted']}; }}
QLabel[themeRole="qrFrame"] {{
    background-color: #ffffff;
    border: 1px solid {c['border']};
    border-radius: 10px;
    padding: 6px;
}}
"""


def apply_theme(theme: Any, app: Optional[QApplication] = None) -> str:
    """Apply the light or dark theme to ``app`` and broadcast the change.

    Returns the normalised theme name.  Safe to call when no ``QApplication``
    exists yet (only records the current theme).
    """
    global _current_theme
    name = normalize_theme(theme)
    _current_theme = name
    if app is None:
        app = QApplication.instance()
    if app is not None:
        try:
            # QStyleSheetStyle wraps the base style once a stylesheet is set,
            # so remember whether Fusion was already installed.
            if not app.property("tbmFusionStyle"):
                app.setStyle("Fusion")
                app.setProperty("tbmFusionStyle", True)
        except Exception:
            pass
        try:
            app.setPalette(build_palette(name))
        except Exception:
            pass
        try:
            app.setStyleSheet(build_stylesheet(name))
        except Exception:
            pass
        try:
            theme_notifier().theme_changed.emit(name)
        except Exception:
            pass
    return name


# ---------------------------------------------------------------------------
# Log HTML colour adaptation
# ---------------------------------------------------------------------------
_FONT_COLOR_RE = re.compile(
    r"(<font\b[^>]*\bcolor\s*=\s*)(['\"]?)([#\w]+)(\2)",
    re.IGNORECASE,
)


def adapt_log_html(html: str, theme: Any = None) -> str:
    """Remap dark HTML font colours (``<font color=green>``) for dark mode."""
    name = normalize_theme(theme if theme is not None else _current_theme)
    if name != THEME_DARK or not html:
        return html

    def _replace(match: re.Match[str]) -> str:
        prefix, quote, value, close = match.group(1), match.group(2), match.group(3), match.group(4)
        mapped = _DARK_LOG_COLORS.get(value.lower())
        return f"{prefix}{quote}{mapped or value}{close}"

    return _FONT_COLOR_RE.sub(_replace, html)


__all__ = [
    "THEME_LIGHT",
    "THEME_DARK",
    "DEFAULT_THEME",
    "THEMES",
    "THEME_LABELS",
    "normalize_theme",
    "theme_label",
    "other_theme",
    "current_theme",
    "theme_tokens",
    "theme_color",
    "build_palette",
    "build_stylesheet",
    "apply_theme",
    "adapt_log_html",
    "theme_notifier",
]
