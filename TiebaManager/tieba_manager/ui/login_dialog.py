"""Login dialog with Baidu QR code sign-in.

The original MFC dialog embeds the IE ActiveX control, navigates to
``passport.baidu.com`` and reads the ``BDUSS`` / ``STOKEN`` cookies from the
WinINet cookie jar.  This port performs the same Baidu passport QR login flow
directly (see :mod:`tieba_manager.api.qrlogin`): the dialog shows the QR code,
polls the scan state in a background thread and stores the resulting cookies
once the user confirms the login on their phone.

For automated tests and integrations the QR client, cookie source and the
user-name lookup are injectable (``qr_client_factory`` / ``cookie_getter`` /
``login_func`` / ``api``).
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..api.qrlogin import (
    DEFAULT_QR_TIMEOUT,
    STATUS_CANCELED,
    STATUS_CONFIRMED,
    STATUS_EXPIRED,
    STATUS_SCANNED,
    STATUS_WAITING,
    BaiduQrLogin,
    QrLoginError,
)
from .common import app_icon_path, error

# HRESULT_FROM_WIN32(ERROR_INVALID_DATA) -> 0x8007000D
HRESULT_INVALID_DATA = 0x8007000D
ERROR_INVALID_DATA = 13

QR_IMAGE_SIZE = 240
QR_PIXMAP_SIZE = 224

STATUS_TEXT_LOADING = "正在获取二维码…"
STATUS_TEXT_WAITING = "请使用百度APP扫码登录"
STATUS_TEXT_SCANNED = "扫描成功，请在手机上确认"
STATUS_TEXT_CONFIRMING = "已确认，正在登录…"
STATUS_TEXT_CANCELED = "已取消登录，请点击刷新二维码"
STATUS_TEXT_EXPIRED = "二维码已过期，请点击刷新二维码"


def _single_cookie_value(cookie: str, name: str) -> str:
    """Extract a cookie value by name from a raw ``k=v; ...`` string."""
    src = (cookie or "").replace("\r", "").replace("\n", ";")
    for node in src.split(";"):
        if "=" not in node:
            continue
        key, _, value = node.partition("=")
        if key.strip() == name:
            return value.strip()
    return ""


def build_cookie_string(bduss: str, stoken: str) -> str:
    """Reproduce the C++ ``GetCookie`` concatenation (each value followed by ``;``)."""
    return f"BDUSS={bduss};STOKEN={stoken};"


def validate_cookie(raw_cookie: str) -> tuple[str, int]:
    """Validate a raw pasted cookie.

    Returns ``(cookie, 0)`` on success, ``(raw, HRESULT_INVALID_DATA)`` when
    either field is missing or too short (C++: ``singleCookie.GetLength() < 50``
    including the appended semicolon), and ``(raw, error_hr)`` otherwise.
    """
    raw = (raw_cookie or "").strip()
    if not raw:
        return raw, HRESULT_INVALID_DATA
    values: dict[str, str] = {}
    for name in ("BDUSS", "STOKEN"):
        value = _single_cookie_value(raw, name)
        # C++: singleCookie includes the cookie name and is at least 50 chars
        # long including the appended semicolon.
        if not value or len(value + ";") < 50:
            return build_cookie_string(
                _single_cookie_value(raw, "BDUSS"),
                _single_cookie_value(raw, "STOKEN"),
            ), HRESULT_INVALID_DATA
        values[name] = value
    return build_cookie_string(values["BDUSS"], values["STOKEN"]), 0


class _QrSignals(QObject):
    qr_ready = Signal(int, object)          # generation, QrCode
    status_changed = Signal(int, str)       # generation, status
    expired = Signal(int)                   # generation
    canceled = Signal(int)                  # generation
    failed = Signal(int, str)               # generation, message
    succeeded = Signal(int, str, str)       # generation, cookie, user_name


class LoginDialog(QDialog):
    """Baidu QR login dialog returning ``(cookie, user_name)`` when accepted."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        core: Any = None,
        cookie_getter: Optional[Callable[[], Any]] = None,
        login_func: Optional[Callable[[str], Any]] = None,
        api: Any = None,
        qr_client_factory: Optional[Callable[[], Any]] = None,
    ):
        super().__init__(parent)
        self.core = core
        self.cookie_getter = cookie_getter
        self.login_func = login_func
        self.api = api
        self.qr_client_factory = qr_client_factory or BaiduQrLogin

        self.cookie: str = ""
        self.user_name: str = ""
        self.m_cookie = ""
        self.m_userName = ""

        self._signals = _QrSignals(self)
        self._signals.qr_ready.connect(self._on_qr_ready)
        self._signals.status_changed.connect(self._on_status_changed)
        self._signals.expired.connect(self._on_expired)
        self._signals.canceled.connect(self._on_canceled)
        self._signals.failed.connect(self._on_failed)
        self._signals.succeeded.connect(self._on_succeeded)

        self._generation = 0
        self._cancel_event: Optional[threading.Event] = None
        self._closed = False
        self._started = False

        self.setModal(True)
        self.setWindowTitle("登录贴吧")
        icon_path = app_icon_path()
        if icon_path is not None:
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(320, 400)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        self.qr_label = QLabel(self)
        self.qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr_label.setFixedSize(QR_IMAGE_SIZE, QR_IMAGE_SIZE)
        self.qr_label.setProperty("themeRole", "qrFrame")
        root.addWidget(self.qr_label, 0, Qt.AlignmentFlag.AlignHCenter)

        self.status_label = QLabel(STATUS_TEXT_LOADING, self)
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        row = QHBoxLayout()
        self.refresh_button = QPushButton("刷新二维码", self)
        self.refresh_button.clicked.connect(self.refresh_qrcode)
        row.addWidget(self.refresh_button)
        row.addStretch(1)
        self.cancel_button = QPushButton("取消", self)
        self.cancel_button.clicked.connect(self.on_cancel)
        row.addWidget(self.cancel_button)
        root.addLayout(row)

        # C++ name kept as alias
        self.m_cancelButton = self.cancel_button

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._started:
            self._started = True
            self.refresh_qrcode()

    def done(self, result: int) -> None:
        self._closed = True
        self._generation += 1
        cancel = self._cancel_event
        if cancel is not None:
            cancel.set()
        super().done(result)

    def _emit(self, signal: Any, *args: Any) -> None:
        try:
            signal.emit(*args)
        except RuntimeError:
            pass

    # ------------------------------------------------------------------
    # QR login flow
    # ------------------------------------------------------------------
    def refresh_qrcode(self) -> None:
        """Cancel the current QR session and request a fresh QR code."""
        if self._closed:
            return
        self._generation += 1
        generation = self._generation
        previous = self._cancel_event
        if previous is not None:
            previous.set()
        cancel = threading.Event()
        self._cancel_event = cancel
        self.qr_label.clear()
        self.status_label.setText(STATUS_TEXT_LOADING)
        threading.Thread(
            target=self._qr_worker,
            args=(generation, cancel),
            name="tbm-qr-login",
            daemon=True,
        ).start()

    def _qr_worker(self, generation: int, cancel: threading.Event) -> None:
        client: Any = None
        try:
            try:
                client = self.qr_client_factory()
            except Exception:
                self._emit(self._signals.failed, generation, "无法初始化登录组件")
                return
            try:
                qr = client.start()
            except QrLoginError as exc:
                self._emit(self._signals.failed, generation, str(exc) or "获取二维码失败")
                return
            except Exception:
                self._emit(self._signals.failed, generation, "获取二维码失败，请检查网络连接")
                return
            if cancel.is_set():
                return
            self._emit(self._signals.qr_ready, generation, qr)
            self._emit(self._signals.status_changed, generation, STATUS_WAITING)

            sign = str(getattr(qr, "sign", "") or "")
            deadline = time.monotonic() + DEFAULT_QR_TIMEOUT
            scanned = False
            while not cancel.is_set():
                if time.monotonic() >= deadline:
                    self._emit(self._signals.expired, generation)
                    return
                try:
                    status = client.poll(sign)
                except QrLoginError as exc:
                    self._emit(self._signals.failed, generation, str(exc) or "登录失败")
                    return
                except Exception:
                    self._emit(self._signals.failed, generation, "网络请求失败，请点击刷新二维码")
                    return
                if cancel.is_set():
                    return
                state = str(getattr(status, "status", "") or "")
                if state == STATUS_SCANNED:
                    if not scanned:
                        scanned = True
                        self._emit(self._signals.status_changed, generation, STATUS_SCANNED)
                    cancel.wait(1.0)
                    continue
                if state == STATUS_WAITING:
                    if scanned:
                        scanned = False
                        self._emit(self._signals.status_changed, generation, STATUS_WAITING)
                    continue
                if state == STATUS_CONFIRMED:
                    token = str(getattr(status, "temp_bduss", "") or "")
                    if not token:
                        continue
                    self._emit(self._signals.status_changed, generation, STATUS_CONFIRMED)
                    self._finish_login(client, generation, cancel, token)
                    return
                if state == STATUS_CANCELED:
                    self._emit(self._signals.canceled, generation)
                    return
                if state == STATUS_EXPIRED:
                    self._emit(self._signals.expired, generation)
                    return
                message = str(getattr(status, "message", "") or "") or "登录失败，请点击刷新二维码"
                self._emit(self._signals.failed, generation, message)
                return
        finally:
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass

    def _finish_login(
        self,
        client: Any,
        generation: int,
        cancel: threading.Event,
        token: str,
    ) -> None:
        try:
            result = client.exchange(token)
        except QrLoginError as exc:
            self._emit(self._signals.failed, generation, str(exc) or "登录失败")
            return
        except Exception:
            self._emit(self._signals.failed, generation, "登录失败，请点击刷新二维码")
            return
        if cancel.is_set():
            return
        if bool(getattr(result, "need_vcode", False)):
            self._emit(self._signals.failed, generation, "需要短信验证，请刷新二维码重试")
            return
        cookie, code = validate_cookie(str(getattr(result, "cookie", "") or ""))
        if code != 0:
            self._emit(self._signals.failed, generation, "获取Cookie失败，请刷新二维码重试")
            return
        name = str(getattr(result, "user_name", "") or "")
        if cancel.is_set():
            return
        if self.login_func is not None or self.api is not None or not name:
            looked = self._get_user_name(cookie)
            if looked:
                name = looked
            elif self.login_func is not None or self.api is not None:
                self._emit(self._signals.failed, generation, "获取用户名失败！")
                return
        if not name:
            self._emit(self._signals.failed, generation, "获取用户名失败！")
            return
        if cancel.is_set():
            return
        self._emit(self._signals.succeeded, generation, cookie, name)

    # ------------------------------------------------------------------
    # UI handlers
    # ------------------------------------------------------------------
    def on_cancel(self) -> None:
        self.reject()

    OnBnClickedCancel = on_cancel

    def _is_current(self, generation: int) -> bool:
        return (not self._closed) and generation == self._generation

    def _on_qr_ready(self, generation: int, qr: Any) -> None:
        if not self._is_current(generation):
            return
        data = getattr(qr, "image_data", b"") or b""
        pixmap = QPixmap()
        if not data or not pixmap.loadFromData(data):
            self.qr_label.clear()
            self.status_label.setText("二维码加载失败，请点击刷新二维码")
            return
        scaled = pixmap.scaled(
            QR_PIXMAP_SIZE,
            QR_PIXMAP_SIZE,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.qr_label.setPixmap(scaled)

    def _on_status_changed(self, generation: int, status: str) -> None:
        if not self._is_current(generation):
            return
        if status == STATUS_SCANNED:
            self.status_label.setText(STATUS_TEXT_SCANNED)
        elif status == STATUS_CONFIRMED:
            self.status_label.setText(STATUS_TEXT_CONFIRMING)
        else:
            self.status_label.setText(STATUS_TEXT_WAITING)

    def _on_expired(self, generation: int) -> None:
        if not self._is_current(generation):
            return
        self.qr_label.clear()
        self.status_label.setText(STATUS_TEXT_EXPIRED)

    def _on_canceled(self, generation: int) -> None:
        if not self._is_current(generation):
            return
        self.qr_label.clear()
        self.status_label.setText(STATUS_TEXT_CANCELED)

    def _on_failed(self, generation: int, message: str) -> None:
        if not self._is_current(generation):
            return
        self.qr_label.clear()
        self.status_label.setText(message or "登录失败，请点击刷新二维码")

    def _on_succeeded(self, generation: int, cookie: str, user_name: str) -> None:
        if not self._is_current(generation):
            return
        self.cookie = cookie
        self.m_cookie = cookie
        self.user_name = user_name
        self.m_userName = user_name
        self.accept()

    # ------------------------------------------------------------------
    # cookie acquisition (kept for injected/test flows)
    # ------------------------------------------------------------------
    def get_cookie(self) -> tuple[str, int]:
        """Return ``(cookie_string, result_code)``.

        ``result_code`` is ``0`` on success, ``HRESULT_INVALID_DATA`` when the
        cookie is incomplete/short, or another HRESULT-style code for failures.
        """
        getter = self.cookie_getter
        if getter is None:
            return "", HRESULT_INVALID_DATA
        try:
            res = getter()
        except Exception:
            return "", 0x80004005
        if isinstance(res, tuple):
            raw = str(res[0] or "")
            code = int(res[1]) if len(res) > 1 and res[1] is not None else 0
            if code != 0:
                if code == ERROR_INVALID_DATA:
                    code = HRESULT_INVALID_DATA
                return raw, code
            cookie, validate_code = validate_cookie(raw)
            return cookie, validate_code
        if res is None:
            return "", 0x80004005
        return validate_cookie(str(res))

    def _get_user_name(self, cookie: str) -> str:
        if self.login_func is not None:
            try:
                res = self.login_func(cookie)
            except Exception:
                return ""
            if isinstance(res, tuple):
                ok = bool(res[0])
                name = str(res[1] or "") if len(res) > 1 else ""
                return name if ok else ""
            if isinstance(res, dict):
                return str(res.get("user_name", "") or "")
            return str(res or "")
        api = self.api
        if api is None:
            try:
                from ..api import TiebaApi

                api = TiebaApi(cookie, timeout=15.0)
                owned = True
            except Exception:
                return ""
        else:
            owned = False
        try:
            info = None
            if hasattr(api, "get_self_info"):
                info = api.get_self_info()
            elif hasattr(api, "check_login"):
                ok, name = api.check_login()
                if ok:
                    return str(name or "")
            if isinstance(info, dict):
                return str(info.get("user_name", "") or info.get("name", "") or "")
            return ""
        except Exception:
            return ""
        finally:
            if owned:
                try:
                    api.close()
                except Exception:
                    pass

    def get_login_user_name(self) -> str:
        return self._get_user_name(self.m_cookie)

    # ------------------------------------------------------------------
    # synchronous login flow (port of CLoginDlg::Login, injected cookies)
    # ------------------------------------------------------------------
    def login(self, prompt: bool = True) -> bool:
        cookie, result = self.get_cookie()
        if result != 0:
            if prompt:
                if result == HRESULT_INVALID_DATA:
                    error(self, f"无效的Cookie：\r\n{cookie}")
                else:
                    error(self, f"获取Cookie失败！\r\n错误代码0x{result & 0xFFFFFFFF:08X}\r\n")
            return False
        self.cookie = cookie
        self.m_cookie = cookie
        user_name = self._get_user_name(cookie)
        self.m_userName = user_name
        self.user_name = user_name
        if user_name == "":
            error(self, "获取用户名失败！")
            return False
        self.accept()
        return True

    Login = login

    # C++ compatibility aliases
    def GetCookie(self, cookie: str = "") -> int:  # noqa: N802
        value, code = self.get_cookie()
        self.m_cookie = value
        self.cookie = value
        return code

    def GetLoginUserName(self) -> None:  # noqa: N802
        self.m_userName = self._get_user_name(self.m_cookie)
        self.user_name = self.m_userName
