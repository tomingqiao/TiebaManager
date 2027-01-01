"""Black-list user info input dialog (port of UserInfoInputDlg.cpp)."""

from __future__ import annotations

import datetime
from typing import Any, Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextEdit,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from ..models import D2F_RET_TIME_OUT, D2F_TAG_NEXT, D2F_TAG_TIME, UserInfo
from ..utils import get_string_before, get_string_between

PORT_LEN_MIN = 33
PORT_LEN_MAX = 36


def _default_lookup_profile(portrait: str) -> dict[str, Any]:
    from ..api.tieba import TiebaApi

    return TiebaApi().lookup_profile(portrait)


def _default_check_d2f(portrait: str) -> tuple[int, str, str]:
    from ..api.tieba import TiebaApi

    return TiebaApi().get_user_anti_day(portrait)


class _FocusOutLineEdit(QLineEdit):
    focusLost = Signal()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self.focusLost.emit()


class UserInfoInputDialog(QDialog):
    """Input a black-list entry.

    Mirrors ``CUserInfoInputDlg`` including its validation messages.  The
    ``userinfo`` object is updated in place while editing (the caller passes a
    copy when it wants cancel semantics for notes/fields).
    """

    def __init__(
        self,
        userinfo: UserInfo,
        parent: Optional[QWidget] = None,
        pre_note: str = "",
        next_note: str = "",
        prefill: Optional[UserInfo] = None,
        lookup_profile: Optional[Callable[[str], dict[str, Any]]] = None,
        check_d2f: Optional[Callable[[str], tuple[int, str, str]]] = None,
    ):
        super().__init__(parent)
        self.userinfo = userinfo
        self.pre_note = pre_note or ""
        self.next_note = next_note or ""
        self.prefill = prefill
        self.lookup_profile = lookup_profile or _default_lookup_profile
        self.check_d2f = check_d2f or _default_check_d2f
        self.last_balloon = ""
        self.balloon_history: list[str] = []
        self._accepted = False

        self.setWindowTitle("封禁信息")
        self.setModal(True)
        self.resize(430, 230)

        root = QVBoxLayout(self)

        form = QHBoxLayout()
        labels = QVBoxLayout()
        self.uid_label = QLabel("用户名/昵称", self)
        self.portrait_label = QLabel("头像ID", self)
        self.note_label = QLabel("备注：\n(可空，仅供记录为什么加入黑名单)", self)
        labels.addWidget(self.uid_label)
        labels.addWidget(self.portrait_label)
        labels.addWidget(self.note_label)
        labels.addStretch(1)
        form.addLayout(labels)

        edits = QVBoxLayout()
        self.uid_edit = QLineEdit(self)
        self.portrait_edit = _FocusOutLineEdit(self)
        self.note_edit = QTextEdit(self)
        self.note_edit.setFixedHeight(70)
        edits.addWidget(self.uid_edit)
        edits.addWidget(self.portrait_edit)
        self.d2f_button = QPushButton("校验全吧封禁状态", self)
        self.d2f_button.clicked.connect(self.on_check_d2f)
        edits.addWidget(self.d2f_button, alignment=Qt.AlignmentFlag.AlignRight)
        edits.addWidget(self.note_edit)
        form.addLayout(edits, 1)
        root.addLayout(form)

        self.status_label = QLabel("", self)
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        # initialization copied from CUserInfoInputDlg::OnInitDialog
        if userinfo.uid == "" and userinfo.portrait == "" and userinfo.note == "":
            if self.prefill is not None:
                self.uid_edit.setText(self.prefill.uid)
                self.portrait_edit.setText(self.prefill.portrait)
                self.note_edit.setPlainText(self.prefill.note)
        else:
            self.uid_edit.setText(userinfo.uid)
            self.portrait_edit.setText(userinfo.portrait)
            self.note_edit.setPlainText(userinfo.note)

        if self.prefill is None and userinfo.portrait == "":
            self.portrait_edit.setFocus()
            self.portrait_edit.selectAll()
        else:
            self.note_edit.setFocus()
            self.note_edit.selectAll()

        self.portrait_edit.focusLost.connect(self.on_portrait_kill_focus)

        note_row = QHBoxLayout()
        self.pre_button = QPushButton("同上条记录", self)
        self.pre_button.setAutoDefault(False)
        self.pre_button.clicked.connect(self.on_note_pre)
        self.pre_button.setVisible(self.pre_note != "")
        note_row.addWidget(self.pre_button)
        self.next_button = QPushButton("同下条记录", self)
        self.next_button.setAutoDefault(False)
        self.next_button.clicked.connect(self.on_note_next)
        self.next_button.setVisible(self.next_note != "")
        note_row.addWidget(self.next_button)
        note_row.addStretch(1)
        root.addLayout(note_row)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        self.ok_button = QPushButton("确定", self)
        self.ok_button.setDefault(True)
        self.ok_button.clicked.connect(self.on_ok)
        button_row.addWidget(self.ok_button)
        self.cancel_button = QPushButton("取消", self)
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self.reject)
        button_row.addWidget(self.cancel_button)
        root.addLayout(button_row)

        # expose for tests / callers
        self.edit_uid = self.uid_edit
        self.edit_portrait = self.portrait_edit
        self.edit_note = self.note_edit
        self.static_portrait = self.status_label

    # ------------------------------------------------------------------
    def _balloon(self, widget: QWidget, text: str) -> None:
        self.last_balloon = text
        self.balloon_history.append(text)
        widget.setToolTip(text)
        self.status_label.setToolTip(text)
        try:
            if widget.isVisible():
                QToolTip.showText(widget.mapToGlobal(widget.rect().bottomLeft()), text, widget)
        except Exception:
            pass

    def _call_lookup(self, portrait: str) -> dict[str, Any]:
        try:
            res = self.lookup_profile(portrait)
        except Exception:
            return {"ok": False, "error": "timeout", "name": "", "uid": "", "show_nickname": ""}
        if res is None:
            return {"ok": False, "error": "timeout", "name": "", "uid": "", "show_nickname": ""}
        return res

    def _call_check_d2f(self, portrait: str) -> tuple[int, str, str]:
        try:
            res = self.check_d2f(portrait)
            code, status, name = res
            return int(code), str(status), str(name)
        except Exception:
            return -1, D2F_RET_TIME_OUT, ""

    # ------------------------------------------------------------------
    def on_portrait_kill_focus(self) -> None:
        if not self.isVisible():
            return
        tmp = self.portrait_edit.text()
        uid_ori = self.uid_edit.text()
        if len(tmp) > PORT_LEN_MAX:
            tmp_p = get_string_between(tmp, "id=", "&")
            if len(tmp_p) > PORT_LEN_MAX:
                tmp_p = get_string_before(tmp_p, "?")
            if PORT_LEN_MIN <= len(tmp_p) <= PORT_LEN_MAX:
                self.portrait_edit.setText(tmp_p)

        tmp = self.portrait_edit.text()
        uid_ori = self.uid_edit.text()
        if tmp == "":
            return
        if len(tmp) > PORT_LEN_MAX:
            self.status_label.setText("\t\t 头像ID长度超过，如果复制正确，请到群里反馈")
            self._balloon(self.note_edit, "头像ID长度超过，如果复制正确，请到群里反馈")
            return
        if len(tmp) < PORT_LEN_MIN:
            self.status_label.setText("\t\t 头像ID长度不足，如果复制正确，请到群里反馈")
            self._balloon(self.note_edit, "头像ID长度不足，如果复制正确，请到群里反馈")
            return

        result = self._call_lookup(tmp)
        error = str(result.get("error", "")) if isinstance(result, dict) else ""
        ok = bool(result.get("ok", False)) and error == ""
        name = str(result.get("name", "") or "") if isinstance(result, dict) else ""
        if not ok:
            if error == "short":
                self.status_label.setText("\t\t  头像ID长度不足，如果复制正确，请到群里反馈")
                self._balloon(self.note_edit, "头像ID长度不足，如果复制正确，请到群里反馈")
            elif error == "banned":
                self.status_label.setText("\t\t 该用户已被百度屏蔽")
                self._balloon(self.note_edit, "该用户已被百度屏蔽")
            elif error == "timeout":
                self.status_label.setText("\t\t 头像ID验证超时，请检查网络，或重试")
                self._balloon(self.note_edit, "头像ID验证超时，请检查网络，或重试")
            elif error == "format":
                self.status_label.setText("\t\t头像ID验证返回错误，请到群里反馈")
                self._balloon(self.uid_edit, "头像ID验证返回错误，请到群里反馈")
            else:  # input / unknown
                self.status_label.setText("\t\t 头像ID输入错误，无法查到对应用户")
                self._balloon(self.portrait_edit, "头像ID输入错误，无法查到对应用户")
            return

        self.status_label.setText("\t\t头像ID验证成功：" + name)
        if uid_ori == "":
            self.uid_edit.setText(name)

    def on_check_d2f(self) -> None:
        tmp = self.portrait_edit.text()
        uid = self.uid_edit.text()
        if tmp == "":
            self.status_label.setText("头像ID为空")
            return
        if len(tmp) > PORT_LEN_MAX:
            self.status_label.setText("头像ID长度超过，如果复制正确，请到群里反馈")
            return
        if len(tmp) < PORT_LEN_MIN:
            self.status_label.setText("头像ID长度不足，如果复制正确，请到群里反馈")
            return

        is_tag = D2F_TAG_NEXT in self.userinfo.day2_free
        _code, ban_status, u_name = self._call_check_d2f(tmp)
        if u_name != "":
            if uid == "":
                self.uid_edit.setText(u_name)
            self.status_label.setText(u_name + "\n\r " + ban_status)
        else:
            self.status_label.setText(ban_status)
        if ban_status != D2F_RET_TIME_OUT:
            content = D2F_TAG_TIME % datetime.date.today().strftime("%y%m%d")
            if is_tag:
                self.userinfo.day2_free = D2F_TAG_NEXT + ban_status + content
            else:
                self.userinfo.day2_free = ban_status + content

    def on_note_pre(self) -> None:
        self.note_edit.setPlainText(self.pre_note)

    def on_note_next(self) -> None:
        self.note_edit.setPlainText(self.next_note)

    def on_ok(self) -> None:
        self.userinfo.uid = self.uid_edit.text()
        if self.userinfo.uid == "":
            self._balloon(self.uid_edit, "用户名/昵称 不能为空，用于封禁或日志显示")
            return
        self.userinfo.portrait = self.portrait_edit.text()
        if self.userinfo.portrait == "":
            self._balloon(self.portrait_edit, "头像ID 不能为空，保证正确封禁")
            return
        self.userinfo.note = self.note_edit.toPlainText()
        self.prefill = None
        self._accepted = True
        self.accept()
