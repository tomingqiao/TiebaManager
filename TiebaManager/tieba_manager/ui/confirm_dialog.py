"""Confirmation dialog (port of ConfirmDlg.cpp)."""

from __future__ import annotations

import html
import time
from typing import Any, Callable, Optional

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..config.schema import PlanConfig, UserCache
from ..models import (
    RULE_TYPE_BAN_DIRECTLY,
    RULE_TYPE_DELETE_ONLY,
    RULE_TYPE_IGNORE_POR,
    RULE_TYPE_IGNORE_TID,
    RULE_TYPE_ILLEGA_RULE_CANCEL_DEL_LZ,
    ObjType,
    Operation,
)
from ..utils import format_yyyymmdd_hhmmss, get_portrait_from_string
from .common import ClickableLabel
from .image_view import ImageViewDialog


def confirm_content(op: Operation) -> str:
    """Build the text shown in the confirm window (verbatim C++ layout)."""
    obj = op.obj
    content = obj.get_content() + "\r\n\r\n作者显示名：" + obj.author_show_name
    if obj.type == ObjType.THREAD:
        content += "\r\n等级：" + getattr(obj, "author_level", "")
        content += "\r\n成长等级：" + obj.author_g_level
    elif obj.type == ObjType.POST:
        content += "\r\n等级：" + getattr(obj, "author_level", "")
        content += "\r\n成长等级：" + obj.author_g_level
        content += "\r\n楼层：" + getattr(obj, "floor", "")
    elif obj.type == ObjType.LZL:
        content += "\r\n等级：" + getattr(obj, "author_level", "")
        content += "\r\n成长等级：" + obj.author_g_level
        content += "\r\n回复楼层：" + getattr(obj, "floor", "")
    content += "\r\n\r\n作者名：" + obj.author
    content += "\r\n头像ID(Portrait)：" + get_portrait_from_string(obj.author_portrait_url)
    if obj.type != ObjType.LZL:
        content += "\r\n虚拟形象心情：" + obj.custom_state
    if obj.type != ObjType.THREAD:
        content += "\r\nIP：" + obj.ip_address
    if obj.timestamp != 0:
        content += "\r\n\r\n时        间：" + format_yyyymmdd_hhmmss(obj.timestamp)
        content += "\r\n主题帖ID：" + obj.tid
    else:
        content += "\r\n\r\n主题帖ID：" + obj.tid
    if obj.attached_info != "":
        content += "\r\n" + obj.attached_info
    return content


def operation_url(obj: Any) -> str:
    if obj.type == ObjType.THREAD:
        return "https://tieba.baidu.com/p/" + str(obj.tid)
    if obj.type == ObjType.POST:
        pid = getattr(obj, "pid", "")
        return f"https://tieba.baidu.com/p/{obj.tid}?pid={pid}#{pid}"
    if obj.type == ObjType.LZL:
        cid = getattr(obj, "cid", "")
        return f"https://tieba.baidu.com/p/{obj.tid}?pid={cid}&cid={cid}#{cid}"
    return "https://tieba.baidu.com/p/" + str(obj.tid)


class ConfirmDialog(QDialog):
    """Blocking confirmation dialog shown by the operator thread via the UI."""

    # C++ static DWORD CConfirmDlg::lastTime (milliseconds)
    last_time_ms: int = 0

    def __init__(
        self,
        op: Operation,
        plan: Optional[PlanConfig] = None,
        cache: Optional[UserCache] = None,
        parent: Optional[QWidget] = None,
        image_cache: Any = None,
        open_rule_callback: Optional[Callable[[str, int], None]] = None,
        add_blacklist_callback: Optional[Callable[[str, str], None]] = None,
    ):
        super().__init__(parent)
        self.op = op
        self.plan = plan if plan is not None else PlanConfig()
        self.cache = cache
        self.image_cache = image_cache
        self.open_rule_callback = open_rule_callback
        self.add_blacklist_callback = add_blacklist_callback
        self.rule_type = int(op.rule_type)
        self.confirmed = False
        self.image_view: Optional[ImageViewDialog] = None
        self._unlock_timer: Optional[QTimer] = None

        self.setWindowTitle(str(op.title or ""))
        self.setModal(True)
        self.resize(760, 520)

        root = QVBoxLayout(self)
        self.content_edit = QPlainTextEdit(self)
        self.content_edit.setReadOnly(True)
        self.content_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        root.addWidget(self.content_edit, 1)

        # info row under the text
        info_row = QHBoxLayout()
        self.is_lz_label = QLabel("【楼主】", self)
        lz_font = self.is_lz_label.font()
        lz_font.setBold(True)
        self.is_lz_label.setFont(lz_font)
        self.is_lz_label.setProperty("themeRole", "accent")
        self.is_lz_label.setVisible(bool(op.obj.is_tid_author))
        info_row.addWidget(self.is_lz_label)
        self.rule_label = ClickableLabel(str(op.rule_name or ""), self)
        rule_font = self.rule_label.font()
        rule_font.setBold(True)
        self.rule_label.setFont(rule_font)
        self.rule_label.setProperty("themeRole", "link")
        self.rule_label.setToolTip("点击打开对应规则")
        self.rule_label.clicked.connect(self._on_rule_clicked)
        self.rule_label.doubleClicked.connect(self._on_rule_double_clicked)
        info_row.addWidget(self.rule_label)
        info_row.addStretch(1)

        self.is_bl_label = QLabel("黑名单用户", self)
        bl_font = self.is_bl_label.font()
        bl_font.setBold(True)
        self.is_bl_label.setFont(bl_font)
        self.is_bl_label.setProperty("themeRole", "danger")
        self.is_bl_label.setVisible(bool(self.plan.window_pro and op.is_bl_user))
        info_row.addWidget(self.is_bl_label)

        self.break_count_label = QLabel(f" 缓存违规计次：{op.rule_break_count}", self)
        self.break_count_label.setVisible(bool(self.plan.window_pro))
        info_row.addWidget(self.break_count_label)
        self.confirm_count_label = QLabel(f" 确认线程：{op.confirm_queue_left}", self)
        self.confirm_count_label.setVisible(bool(self.plan.window_pro))
        info_row.addWidget(self.confirm_count_label)
        root.addLayout(info_row)

        # upper button row (Pro / hidden functions)
        pro_row = QHBoxLayout()
        self.add_bl_button = QPushButton("加入黑名单", self)
        self.add_bl_button.clicked.connect(self._on_add_blacklist)
        self.add_bl_button.setVisible(bool(self.plan.window_pro))
        pro_row.addWidget(self.add_bl_button)

        self.delete_only_button = QPushButton("只删不封", self)
        self.delete_only_button.clicked.connect(self._on_delete_only)
        self.delete_only_button.setVisible(bool(self.plan.window_pro))
        pro_row.addWidget(self.delete_only_button)

        self.ban_now_button = QPushButton("立即删封", self)
        self.ban_now_button.clicked.connect(self._on_ban_now)
        self.ban_now_button.setVisible(bool(self.plan.window_pro))
        pro_row.addWidget(self.ban_now_button)
        pro_row.addStretch(1)
        root.addLayout(pro_row)

        hidden_row = QHBoxLayout()
        self.ignore_tid_button = QPushButton("忽略主题", self)
        self.ignore_tid_button.clicked.connect(self._on_ignore_tid)
        self.ignore_tid_button.setVisible(bool(self.plan.hidden_function))
        hidden_row.addWidget(self.ignore_tid_button)
        self.ignore_por_button = QPushButton("忽略作者", self)
        self.ignore_por_button.clicked.connect(self._on_ignore_por)
        self.ignore_por_button.setVisible(bool(self.plan.hidden_function))
        hidden_row.addWidget(self.ignore_por_button)
        self.temp_rule_label = QLabel("临时规则", self)
        self.temp_rule_label.setVisible(bool(self.plan.hidden_function))
        hidden_row.addWidget(self.temp_rule_label)
        hidden_row.addStretch(1)
        root.addLayout(hidden_row)

        # main buttons
        button_row = QHBoxLayout()
        button_row.addStretch(1)
        self.explorer_button = QPushButton("浏览器", self)
        self.explorer_button.clicked.connect(self._on_explorer)
        button_row.addWidget(self.explorer_button)

        self.no_del_lz_button = QPushButton("只取消联动删除", self)
        self.no_del_lz_button.clicked.connect(self._on_no_del_lz)
        self.no_del_lz_button.setVisible(bool(op.is_delete_thread))
        button_row.addWidget(self.no_del_lz_button)

        self.no_button = QPushButton("否", self)
        self.no_button.clicked.connect(self._on_no)
        button_row.addWidget(self.no_button)

        self.yes_button = QPushButton("联动删除" if op.is_delete_thread else "是", self)
        self.yes_button.clicked.connect(self._on_yes)
        self.yes_button.setDefault(True)
        button_row.addWidget(self.yes_button)
        root.addLayout(button_row)

        # ---- populate text ------------------------------------------------
        content = confirm_content(op)
        self.content_edit.setPlainText(content)
        self._select_rule_match(content)
        self._setup_image_viewer()
        self._setup_lockout()
        try:
            if QApplication.instance() is not None:
                QApplication.beep()
        except Exception:
            pass

    # ------------------------------------------------------------------
    def _select_rule_match(self, content: str) -> None:
        length = len(content)
        start = max(0, min(int(self.op.pos), length))
        end = max(start, min(start + max(0, int(self.op.length)), length))
        cursor = self.content_edit.textCursor()
        cursor.setPosition(start)
        if end != start:
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        self.content_edit.setTextCursor(cursor)

    def _setup_image_viewer(self) -> None:
        try:
            urls = self.op.obj.get_image_urls()
        except Exception:
            urls = []
        if urls:
            self.image_view = ImageViewDialog(self, image_cache=self.image_cache)
            self.image_view.set_images(urls)
            self.image_view.show()

    def _setup_lockout(self) -> None:
        now = int(time.monotonic() * 1000)
        if now - ConfirmDialog.last_time_ms > 10 * 1000:
            self.yes_button.setEnabled(False)
            self.no_button.setEnabled(False)
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._on_unlock_timer)
            timer.start(1000)
            self._unlock_timer = timer
        ConfirmDialog.last_time_ms = now

    def _on_unlock_timer(self) -> None:
        self._unlock_timer = None
        self.yes_button.setEnabled(True)
        self.no_button.setEnabled(True)
        self.yes_button.setFocus()

    # ------------------------------------------------------------------
    # button handlers
    # ------------------------------------------------------------------
    def _finish(self, confirmed: bool) -> None:
        self.confirmed = bool(confirmed)
        if confirmed:
            self.accept()
        else:
            self.reject()

    def _on_yes(self) -> None:
        self._finish(True)

    def _on_no(self) -> None:
        self._finish(False)

    def _on_no_del_lz(self) -> None:
        self.rule_type = RULE_TYPE_ILLEGA_RULE_CANCEL_DEL_LZ
        self._finish(True)

    def _on_delete_only(self) -> None:
        self.rule_type = RULE_TYPE_DELETE_ONLY
        self._finish(True)

    def _on_ban_now(self) -> None:
        self.rule_type = RULE_TYPE_BAN_DIRECTLY
        self._finish(True)

    def _on_ignore_tid(self) -> None:
        self.rule_type = RULE_TYPE_IGNORE_TID
        if self.cache is not None:
            self.cache.temp_ignore_rules.append((str(self.op.obj.tid), ""))
        self._finish(False)

    def _on_ignore_por(self) -> None:
        self.rule_type = RULE_TYPE_IGNORE_POR
        if self.cache is not None:
            self.cache.temp_ignore_rules.append(("", self.op.obj.portrait))
        self._finish(False)

    def _on_explorer(self) -> None:
        if self.op is None:
            return
        QDesktopServices.openUrl(QUrl(operation_url(self.op.obj)))

    def _on_add_blacklist(self) -> None:
        if callable(self.add_blacklist_callback):
            try:
                self.add_blacklist_callback(
                    self.op.obj.author_show_name,
                    get_portrait_from_string(self.op.obj.author_portrait_url),
                )
            except Exception:
                pass

    def _on_rule_clicked(self) -> None:
        if not self.plan.rule_double_click:
            self._open_rule()

    def _on_rule_double_clicked(self) -> None:
        if self.plan.rule_double_click:
            self._open_rule()

    def _open_rule(self) -> None:
        if callable(self.open_rule_callback):
            try:
                self.open_rule_callback(self.op.rule_name, self.rule_type)
            except Exception:
                pass

    # ------------------------------------------------------------------
    def result_pair(self) -> tuple[bool, int]:
        """Return the same (accepted, rule_type) pair C++ ConfirmDlg produces."""
        return bool(self.confirmed), int(self.rule_type)

    def reject(self) -> None:  # noqa: D401 - QDialog override
        # Esc / close all count as "否"
        self.confirmed = False
        super().reject()
