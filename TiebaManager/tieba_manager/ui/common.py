"""Shared UI helpers for the PySide6 port."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDesktopServices, QFont, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTextBrowser,
    QWidget,
)
from PySide6.QtCore import QUrl

from .. import VERSION

RANDOM_TIPS = [
    "不喜欢复杂的确认界面，可以在设置里面关闭启用Pro窗口",
    "扫描间隔，删帖封禁间隔都不能设置太短，会出验证码",
    "确认窗口点击规则名，可以快捷打开对应规则修改",
    "黑名单/循环封，头像ID输入用户主页网址可以自动转换哦",
    "修改方案名，主窗口标题会跟着变哦！",
    "封禁需谨慎",
    "检查更新设置在 关于&更新 页面中",
]

IMAGE_OPEN_FILTER = "图片文件 (*.jpg;*.png;*.bmp;*.gif)|*.jpg;*.png;*.bmp;*.gif|所有文件 (*.*)|*.*||"
XML_OPEN_FILTER = "XML文件 (*.xml)|*.xml|所有文件 (*.*)|*.*||"

QQ_QUN_URL = "https://www.bakasnow.com/lianjie/jlq"
QQ_QUN_GROUP = "278662447"
AUTHOR_URL = "https://tieba.baidu.com/home/main?id=a51ab5c1ced2d4adbac5b5c4c3bb4a388507"


def random_tip() -> str:
    import random

    return random.choice(RANDOM_TIPS)


def app_icon_path() -> Optional[Path]:
    """Locate the original icon near the data root / repository."""
    roots = []
    env = os.environ.get("TIEBA_MANAGER_DATA")
    if env:
        roots.append(Path(env))
    roots.append(Path(__file__).resolve().parents[2])  # python_port
    roots.append(Path(__file__).resolve().parents[3])  # repo root
    for root in roots:
        for rel in (
            "TiebaManager/res/TiebaManager.ico",
            "res/TiebaManager.ico",
            "TiebaManager.ico",
        ):
            p = root / rel
            if p.is_file():
                return p
    return None


def tray_icon_path() -> Optional[Path]:
    roots = []
    env = os.environ.get("TIEBA_MANAGER_DATA")
    if env:
        roots.append(Path(env))
    roots.append(Path(__file__).resolve().parents[2])
    roots.append(Path(__file__).resolve().parents[3])
    for root in roots:
        for rel in (
            "TiebaManager/res/TrayIcon.ico",
            "res/TrayIcon.ico",
            "TrayIcon.ico",
        ):
            p = root / rel
            if p.is_file():
                return p
    return app_icon_path()


def info(parent: Optional[QWidget], text: str, title: str = "贴吧管理器") -> None:
    QMessageBox.information(parent, title, text)


def warn(parent: Optional[QWidget], text: str, title: str = "贴吧管理器") -> None:
    QMessageBox.warning(parent, title, text)


def error(parent: Optional[QWidget], text: str, title: str = "贴吧管理器") -> None:
    QMessageBox.critical(parent, title, text)


def ask_yes_no(parent: Optional[QWidget], text: str, title: str = "贴吧管理器") -> bool:
    return (
        QMessageBox.question(
            parent,
            title,
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        == QMessageBox.StandardButton.Yes
    )


def ask_yes_no_cancel(parent: Optional[QWidget], text: str, title: str = "贴吧管理器"):
    return QMessageBox.question(
        parent,
        title,
        text,
        QMessageBox.StandardButton.Yes
        | QMessageBox.StandardButton.No
        | QMessageBox.StandardButton.Cancel,
        QMessageBox.StandardButton.Cancel,
    )


def browse_open(parent: QWidget, caption: str, filter_: str = "所有文件 (*.*)|*.*||") -> str:
    path, _ = QFileDialog.getOpenFileName(parent, caption, "", filter_)
    return path or ""


def browse_save(parent: QWidget, caption: str, filename: str = "", filter_: str = "所有文件 (*.*)|*.*||") -> str:
    path, _ = QFileDialog.getSaveFileName(parent, caption, filename, filter_)
    return path or ""


class ClickableLabel(QLabel):
    """A label that emits clicked / doubleClicked (used by rule names etc.)."""

    clicked = Signal()
    doubleClicked = Signal()

    def __init__(self, text: str = "", parent: Optional[QWidget] = None):
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit()
        super().mouseDoubleClickEvent(event)


def make_blue_bold_font(widget: QWidget) -> QFont:
    font = widget.font()
    font.setBold(True)
    font.setUnderline(True)
    widget.setFont(font)
    # Colour comes from the global theme stylesheet (QLabel[themeRole="link"]).
    widget.setProperty("themeRole", "link")
    return font


class LogBrowser(QTextBrowser):
    """QTextBrowser keeping the log HTML from the core untouched."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setOpenExternalLinks(False)
        self.setOpenLinks(False)
        self.setReadOnly(True)
        self.setProperty("themeRole", "log")
        self._raw_entries: list[str] = []
        try:
            from .theme import theme_notifier

            theme_notifier().theme_changed.connect(self._on_theme_changed)
        except Exception:
            pass

    def append_html(self, html: str) -> None:
        from .theme import adapt_log_html

        self._raw_entries.append(html)
        # QTextBrowser.append inserts a new block; using insertHtml at the end
        # preserves inline fragments and links exactly like C++ log output.
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not self.document().isEmpty():
            cursor.insertBlock()
        cursor.insertHtml(adapt_log_html(html))
        self.setTextCursor(cursor)
        self.ensureCursorVisible()

    def clear(self) -> None:  # noqa: D401 - Qt override
        self._raw_entries.clear()
        super().clear()

    def _on_theme_changed(self, theme: str) -> None:
        entries = list(self._raw_entries)
        if not entries:
            return
        from .theme import adapt_log_html

        self.setUpdatesEnabled(False)
        try:
            super().clear()
            cursor = self.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            for html in entries:
                if not self.document().isEmpty():
                    cursor.insertBlock()
                cursor.insertHtml(adapt_log_html(html, theme))
            self.setTextCursor(cursor)
            self.ensureCursorVisible()
        finally:
            self.setUpdatesEnabled(True)


def format_log_html(html: str) -> str:
    return html or ""


class NoWheelComboBoxMixin:
    """Prevent combos from stealing wheel events in scroll areas (cosmetic)."""


def clone_text(value: str) -> str:
    return "" if value is None else str(value)
