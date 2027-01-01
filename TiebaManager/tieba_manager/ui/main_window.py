"""Main window (port of TiebaManagerDlg.cpp / TBMListeners.cpp)."""

from __future__ import annotations

import logging
import os
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import QEvent, QObject, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .. import VERSION
from .. import update as update_mod
from ..models import (
    RULE_TYPE_BLACK_LIST,
    RULE_TYPE_ILLEGA_RULE,
    ForumCache,
)
from ..update import (
    UPDATE_FAILED_TO_GET_INFO,
    UPDATE_HAS_UPDATE,
    UPDATE_NEED_RESTART,
    UPDATE_NO_UPDATE,
)
from ..utils import atoi, format_yyyymmdd_hhmmss, get_string_before
from .common import (
    ClickableLabel,
    LogBrowser,
    app_icon_path,
    ask_yes_no,
    error,
    info,
    random_tip,
    tray_icon_path,
    warn,
)
from .confirm_dialog import ConfirmDialog
from .explorer import ExplorerDialog, write_log_html
from .plugin_dialog import PluginDialog
from .settings_dialog import SettingsDialog
from .sound import play_sound
from .theme import apply_theme

LOG = logging.getLogger(__name__)

# Update-check seam (module level so tests can monkeypatch either this alias or
# ``tieba_manager.update.check_github_update``).
_ORIGINAL_CHECK_UPDATE = update_mod.check_github_update
check_update = _ORIGINAL_CHECK_UPDATE


def _resolve_check_update():
    local = globals().get("check_update")
    if local is not None and local is not _ORIGINAL_CHECK_UPDATE:
        return local
    return (
        getattr(update_mod, "check_github_update", None)
        or getattr(update_mod, "check_update", local)
    )


def _obj_attr(obj: Any, name: str, default: Any = "") -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _dep_attr(item: Any, *names: str) -> str:
    """Read a field from a dependency descriptor (dict or object)."""
    if item is None:
        return ""
    if isinstance(item, dict):
        lowered = {str(k).lower(): v for k, v in item.items()}
        for name in names:
            key = str(name).lower()
            if key in lowered and lowered[key] is not None:
                return str(lowered[key])
        return ""
    for name in names:
        for variant in (name, name.lower(), name.upper(), name.capitalize()):
            if hasattr(item, variant):
                value = getattr(item, variant)
                if value is not None:
                    return str(value)
    if isinstance(item, (list, tuple)):
        # tuple layout (dir, name, url, md5, version)
        if len(item) >= 5 and names[0].lower() == "version":
            return str(item[4] or "")
        if len(item) >= 2 and names[0].lower() == "name":
            return str(item[1] or "")
    return ""


class _UiRequest:
    """A callable marshalled to the GUI thread with a blocking wait handle."""

    __slots__ = ("fn", "event", "result", "exception", "default")

    def __init__(self, fn: Callable[[], Any], default: Any = None) -> None:
        self.fn = fn
        self.event = threading.Event()
        self.result: Any = default
        self.exception: Optional[BaseException] = None
        self.default = default

    def run(self) -> None:
        try:
            self.result = self.fn()
        except BaseException as exc:  # noqa: BLE001 - propagate to caller
            self.exception = exc
        finally:
            self.event.set()


class _UiDispatcher(QObject):
    """Lives in the GUI thread; signals deliver callables from worker threads."""

    invoke = Signal(object)
    call_async = Signal(object)


class _LogAdapter:
    """Port of the C++ main-window log helper (HTML log + save/clear)."""

    def __init__(self, browser: LogBrowser) -> None:
        self.browser = browser
        self._log_html = ""
        self._log_start_time = datetime.now()
        self.log_browser = browser

    @property
    def log_html(self) -> str:
        return self._log_html

    @property
    def start_time(self) -> datetime:
        return self._log_start_time

    def log(self, content: Any) -> str:
        text = "" if content is None else str(content)
        # Log entries in C++ are single-line HTML fragments.
        text = text.replace("\r", "").replace("\n", "")
        now = datetime.now()
        line = f"{now.hour:02d}:{now.minute:02d}:{now.second:02d} {text}<br />"
        self._log_html += line
        try:
            self.browser.append_html(line)
        except Exception:
            pass
        return line

    Log = log

    def clear(self) -> None:
        self._log_html = ""
        self._log_start_time = datetime.now()
        try:
            self.browser.clear()
        except Exception:
            pass

    Clear = clear

    def save(self, folder: str | os.PathLike[str]) -> str:
        return write_log_html(folder, self._log_start_time, self._log_html)

    Save = save


class MainWindow(QMainWindow):
    def __init__(
        self,
        core: Any = None,
        parent: Optional[QWidget] = None,
        *,
        paths: Any = None,
        update_check: Optional[Callable[..., Any]] = None,
        update_checker: Optional[Callable[..., Any]] = None,
        settings_factory: Optional[Callable[..., Any]] = None,
        explorer_factory: Optional[Callable[..., Any]] = None,
        plugin_factory: Optional[Callable[..., Any]] = None,
        confirm_runner: Optional[Callable[..., Any]] = None,
        login_dialog_factory: Optional[Callable[..., Any]] = None,
        fire_post_init: bool = True,
        **kwargs: Any,
    ) -> None:
        super().__init__(parent)
        if core is None:
            from ..core.engine import TiebaCore

            core = TiebaCore(paths=paths)
        self.core = core
        self.cfg = core.cfg
        self.paths = paths if paths is not None else getattr(core, "paths", None)
        if self.paths is None:
            from ..paths import Paths

            self.paths = Paths()

        # injectable seams / dialog factories
        self._update_check = update_check if update_check is not None else update_checker
        if settings_factory is None:
            settings_factory = kwargs.pop("settings_dialog_factory", None)
        if explorer_factory is None:
            explorer_factory = kwargs.pop("explorer_dialog_factory", None)
        if plugin_factory is None:
            plugin_factory = kwargs.pop("plugin_dialog_factory", None)
        self._settings_factory = settings_factory
        self._explorer_factory = explorer_factory
        self._plugin_factory = plugin_factory
        self._login_dialog_factory = login_dialog_factory
        if confirm_runner is not None:
            self._confirm_runner = confirm_runner  # type: ignore[method-assign]

        self.m_isClosing = False
        self._disposed = False
        self._destroy_event_fired = False
        self.m_settingDlg: Any = None
        self.m_explorerDlg: Any = None
        self.m_pluginDlg: Any = None
        self.m_hasUpdate = ""
        self.m_libcurlV = ""
        self.m_curlV = ""
        self.m_7zaV = ""
        self._auto_update_thread: Optional[threading.Thread] = None
        self._tray_tip = "贴吧管理器"
        self._fire_post_init = bool(fire_post_init)
        self._post_init_fired = False

        # update hooks existing before the UI was created (tests / embedders)
        self._original_core_update_checker = getattr(core, "update_checker", None)
        self._chained_update_info_callback = getattr(core, "update_info_callback", None)

        self._build_ui()
        self._setup_dispatcher()
        self._install_event_hooks()
        self._initialize()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.setWindowTitle("贴吧管理器-" + VERSION)
        icon_path = app_icon_path()
        if icon_path is not None:
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(840, 580)

        central = QWidget(self)
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        # row 1: forum name + confirm
        row1 = QHBoxLayout()
        row1.setSpacing(8)
        self.forum_label = QLabel("监控贴吧名：", central)
        row1.addWidget(self.forum_label)
        self.forum_name_edit = QLineEdit(central)
        row1.addWidget(self.forum_name_edit, 1)
        self.confirm_button = QPushButton("确定", central)
        self.confirm_button.setDefault(True)
        row1.addWidget(self.confirm_button)
        root.addLayout(row1)

        # row 2: scan controls + queue labels + other windows
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.start_button = QPushButton("开始", central)
        self.start_button.setEnabled(False)
        row2.addWidget(self.start_button)
        self.stop_button = QPushButton("停止", central)
        self.stop_button.setEnabled(False)
        row2.addWidget(self.stop_button)
        self.page_prefix_label = QLabel("扫描第", central)
        row2.addWidget(self.page_prefix_label)
        self.page_edit = QLineEdit("1", central)
        self.page_edit.setFixedWidth(50)
        self.page_edit.setEnabled(False)
        row2.addWidget(self.page_edit)
        self.page_suffix_label = QLabel("页", central)
        row2.addWidget(self.page_suffix_label)
        row2.addStretch(1)
        self.m_StaticConQueneCount = QLabel("确认队列：", central)
        self.m_StaticConQueneCount.setVisible(False)
        row2.addWidget(self.m_StaticConQueneCount)
        self.m_StaticOpeQueneCount = QLabel("操作队列：", central)
        self.m_StaticOpeQueneCount.setVisible(False)
        row2.addWidget(self.m_StaticOpeQueneCount)
        self.explorer_button = QPushButton("查看帖子", central)
        self.explorer_button.setEnabled(False)
        row2.addWidget(self.explorer_button)
        self.plugin_button = QPushButton("插件", central)
        row2.addWidget(self.plugin_button)
        self.setting_button = QPushButton("设置", central)
        row2.addWidget(self.setting_button)
        root.addLayout(row2)

        # log group
        self.m_logStatic = QGroupBox("日志", central)
        self.m_logStatic.setFlat(True)
        log_title_font = self.m_logStatic.font()
        log_title_font.setBold(True)
        self.m_logStatic.setFont(log_title_font)
        log_layout = QVBoxLayout(self.m_logStatic)
        log_layout.setContentsMargins(6, 6, 6, 6)
        self.log_browser = LogBrowser(self.m_logStatic)
        log_layout.addWidget(self.log_browser)
        root.addWidget(self.m_logStatic, 1)

        # state row
        state_row = QHBoxLayout()
        state_row.setSpacing(10)
        self.state_label = QLabel("待机中", central)
        self.state_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        state_row.addWidget(self.state_label, 1)
        self.m_clearLogStatic = ClickableLabel("清空日志", central)
        self.m_clearLogStatic.setProperty("themeRole", "link")
        state_row.addWidget(self.m_clearLogStatic)
        self.m_saveLogStatic = ClickableLabel("保存日志", central)
        self.m_saveLogStatic.setProperty("themeRole", "link")
        state_row.addWidget(self.m_saveLogStatic)
        root.addLayout(state_row)

        # thread state list
        self.state_list = QListWidget(central)
        self.state_list.setMaximumHeight(70)
        root.addWidget(self.state_list)

        self.setCentralWidget(central)

        # member aliases mirroring the C++ dialog member names
        self.m_forumNameEdit = self.forum_name_edit
        self.m_confirmButton = self.confirm_button
        self.m_startButton = self.start_button
        self.m_stopButton = self.stop_button
        self.m_pageEdit = self.page_edit
        self.m_explorerButton = self.explorer_button
        self.m_pluginButton = self.plugin_button
        self.m_settingButton = self.setting_button
        self.m_staticForum = self.forum_label
        self.m_staticScanPage = self.page_prefix_label
        self.m_staticPage = self.page_suffix_label
        self.m_stateStatic = self.state_label
        self.m_stateList = self.state_list
        self.m_logExplorer = self.log_browser
        self.m_log = _LogAdapter(self.log_browser)
        self.log = self.m_log

        # log browser wiring
        self.log_browser.anchorClicked.connect(self._on_log_anchor_clicked)
        self.m_clearLogStatic.clicked.connect(self._on_clear_log_clicked)
        self.m_saveLogStatic.clicked.connect(self._on_save_log_clicked)

        # buttons
        self.confirm_button.clicked.connect(self.OnBnClickedButton1)
        self.forum_name_edit.returnPressed.connect(self.OnBnClickedButton1)
        self.start_button.clicked.connect(self.OnBnClickedButton2)
        self.stop_button.clicked.connect(self.OnBnClickedButton3)
        self.explorer_button.clicked.connect(self.OnBnClickedButton7)
        self.plugin_button.clicked.connect(self.OnBnClickedButton4)
        self.setting_button.clicked.connect(self.OnBnClickedButton5)

        # tray icon (always constructed; only shown when a tray is available)
        self.tray_icon = QSystemTrayIcon(self)
        tray_icon_path_ = tray_icon_path()
        if tray_icon_path_ is not None:
            self.tray_icon.setIcon(QIcon(str(tray_icon_path_)))
        elif icon_path is not None:
            self.tray_icon.setIcon(QIcon(str(icon_path)))
        self.tray_icon.setToolTip(self._tray_tip)
        self.tray_menu = QMenu(self)
        self.tray_show_action = QAction("显示主窗口", self)
        self.tray_quit_action = QAction("退出", self)
        self.tray_menu.addAction(self.tray_show_action)
        self.tray_menu.addAction(self.tray_quit_action)
        self.tray_show_action.triggered.connect(self._restore_from_tray)
        self.tray_quit_action.triggered.connect(self.close)
        self.tray_icon.setContextMenu(self.tray_menu)
        self.tray_icon.activated.connect(self._on_tray_activated)

    def _setup_dispatcher(self) -> None:
        self._dispatcher = _UiDispatcher(self)
        self._dispatcher.invoke.connect(self._run_invoke)
        self._dispatcher.call_async.connect(self._run_async_callable)

    # ------------------------------------------------------------------
    # GUI-thread marshalling
    # ------------------------------------------------------------------
    def _run_invoke(self, request: _UiRequest) -> None:
        if self._disposed:
            request.result = request.default
            request.event.set()
            return
        request.run()

    def _run_async_callable(self, fn: Callable[[], Any]) -> None:
        if self._disposed:
            return
        try:
            fn()
        except Exception:
            LOG.exception("queued UI callback failed")

    def _call_in_ui(self, fn: Callable[[], Any], default: Any = None) -> Any:
        app = QApplication.instance()
        if app is None:
            return fn()
        try:
            same_thread = QThread.currentThread() == app.thread()
        except Exception:
            same_thread = True
        if same_thread:
            return fn()
        if self.m_isClosing or self._disposed:
            return default
        request = _UiRequest(fn, default)
        try:
            self._dispatcher.invoke.emit(request)
        except Exception:
            return default
        while not request.event.wait(0.05):
            if self.m_isClosing or self._disposed:
                return default
            if QApplication.instance() is None:
                return default
        if request.exception is not None:
            raise request.exception
        return request.result

    def _post_ui(self, fn: Callable[[], Any]) -> None:
        app = QApplication.instance()
        if app is None:
            fn()
            return
        try:
            same_thread = QThread.currentThread() == app.thread()
        except Exception:
            same_thread = True
        if same_thread:
            if not self._disposed:
                fn()
            return
        if self._disposed:
            return
        try:
            self._dispatcher.call_async.emit(fn)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # event hooks (port of CTBMListeners)
    # ------------------------------------------------------------------
    def _install_event_hooks(self) -> None:
        events = getattr(self.core, "events", None)
        if events is not None:
            events.on_log = self._on_log_hook
            events.on_state = self._on_state_hook
            events.on_confirm_queue_change = self._on_confirm_queue_hook
            events.on_operate_queue_change = self._on_operate_queue_hook
            events.on_scan_thread_start = self._on_scan_thread_start_hook
            events.on_scan_thread_end = self._on_scan_thread_end_hook
            events.on_scan_once_start = self._on_scan_once_start_hook
            events.on_scan_once_end = self._on_scan_once_end_hook
            events.on_pre_scan_all_threads = self._on_pre_scan_all_threads_hook
            events.on_reset_thread_states = self._on_reset_thread_states_hook
            events.on_thread_state = self._on_thread_state_hook
            events.on_pre_scan_thread = self._on_pre_scan_thread_hook
            events.on_scan_post_page = self._on_scan_post_page_hook
            events.on_scan_thread_state_clear = self._on_scan_thread_state_clear_hook
            events.on_confirm = self._on_confirm_hook
            events.on_post_d2y = self._on_post_d2y_hook
            events.on_play_sound = self._on_play_sound_hook

        # forum-confirmed predicate used by the 24h maintenance timer:
        # C++ skips while m_confirmButton is enabled (not yet confirmed).
        try:
            self.core.is_forum_confirmed = lambda: not self.m_confirmButton.isEnabled()
        except Exception:
            pass
        # D2F tag bookkeeping callback from maintenance (marshalled to UI)
        try:
            self.core.on_rule_d2y = self._on_rule_d2y_hook
        except Exception:
            pass
        # daily update check seams
        try:
            self.core.update_checker = self._core_update_checker
        except Exception:
            pass
        try:
            self.core.update_info_callback = self._on_core_update_info
        except Exception:
            pass
        # log link quick jumps (rb:/rn:)
        links = getattr(self.core, "links", None)
        if links is not None:
            try:
                links.on_open_blacklist = self._on_open_blacklist_link
                links.on_open_rule = self._on_open_rule_link
            except Exception:
                pass

    # ---- logging / state / queues ----
    def _on_log_hook(self, html: str) -> None:
        self._post_ui(lambda: self.m_log.log(html))

    def _on_state_hook(self, state: str) -> None:
        self._post_ui(lambda: self._set_state_text(state))

    def _set_state_text(self, state: Any) -> None:
        text = "" if state is None else str(state)
        if text in ("待机中", "延时中"):
            text = text + " " + random_tip()
        self.m_stateStatic.setText(text)

    def _on_confirm_queue_hook(self, size: int) -> None:
        self._post_ui(lambda: self._set_confirm_queue_size(size))

    def _on_operate_queue_hook(self, size: int) -> None:
        self._post_ui(lambda: self._set_operate_queue_size(size))

    def _set_confirm_queue_size(self, size: Any) -> None:
        try:
            text = f"确认队列: {int(size)}"
        except (TypeError, ValueError):
            text = f"确认队列: {size}"
        self.m_StaticConQueneCount.setText(text)

    def _set_operate_queue_size(self, size: Any) -> None:
        try:
            text = f"操作队列: {int(size)}"
        except (TypeError, ValueError):
            text = f"操作队列: {size}"
        self.m_StaticOpeQueneCount.setText(text)

    # ---- scanner hooks ----
    def _on_scan_thread_start_hook(self) -> bool:
        return bool(self._call_in_ui(self._ui_scan_thread_start, default=True))

    def _ui_scan_thread_start(self) -> bool:
        self.m_startButton.setEnabled(False)
        self.m_pageEdit.setEnabled(False)
        self.m_stopButton.setEnabled(True)
        return True

    def _on_scan_thread_end_hook(self) -> None:
        self._post_ui(self._ui_scan_thread_end)

    def _ui_scan_thread_end(self) -> None:
        self.m_stopButton.setEnabled(False)
        self.m_startButton.setEnabled(True)
        self.m_pageEdit.setEnabled(True)
        self.m_stateStatic.setText("待机中 " + random_tip())

    def _on_scan_once_start_hook(self) -> bool:
        return bool(self._call_in_ui(self._ui_scan_once_start, default=True))

    def _ui_scan_once_start(self) -> bool:
        self.m_stateStatic.setText("扫描主题中")
        try:
            if not bool(self.cfg.plan.brief_log):
                self.m_log.log(
                    "<font color=green>本轮扫描开始，使用方案：</font>"
                    + str(self.cfg.user_config.plan)
                )
        except Exception:
            pass
        return True

    def _on_scan_once_end_hook(self) -> None:
        self._post_ui(self._ui_scan_once_end)

    def _ui_scan_once_end(self) -> None:
        self.m_stateList.clear()
        self.m_stateStatic.setText("延时中 " + random_tip())

    def _on_pre_scan_all_threads_hook(self) -> bool:
        return bool(self._call_in_ui(self._ui_pre_scan_all_threads, default=True))

    def _ui_pre_scan_all_threads(self) -> bool:
        self.m_stateStatic.setText("扫描帖子中")
        try:
            count = max(1, int(self.cfg.plan.thread_count))
        except (TypeError, ValueError):
            count = 1
        self.m_stateList.clear()
        for _ in range(count):
            self.m_stateList.addItem("准备中")
        return True

    def _on_reset_thread_states_hook(self, count: Any) -> None:
        self._post_ui(lambda: self._ui_reset_thread_states(count))

    def _ui_reset_thread_states(self, count: Any) -> None:
        try:
            n = max(0, int(count))
        except (TypeError, ValueError):
            n = 0
        self.m_stateList.clear()
        for _ in range(n):
            self.m_stateList.addItem("准备中")

    def _on_thread_state_hook(self, thread_id: Any, text: str) -> None:
        self._post_ui(lambda: self._ui_thread_state(thread_id, text))

    def _ui_thread_state(self, thread_id: Any, text: Any) -> None:
        try:
            row = int(thread_id)
        except (TypeError, ValueError):
            return
        if row < 0:
            return
        while self.m_stateList.count() <= row:
            self.m_stateList.addItem("")
        item = self.m_stateList.item(row)
        if item is None:
            self.m_stateList.addItem("" if text is None else str(text))
        else:
            item.setText("" if text is None else str(text))

    def _on_pre_scan_thread_hook(self, thread_id: Any, thread: Any) -> bool:
        return bool(
            self._call_in_ui(
                lambda: self._ui_pre_scan_thread(thread_id, thread),
                default=True,
            )
        )

    def _ui_pre_scan_thread(self, thread_id: Any, thread: Any) -> bool:
        tid = _obj_attr(thread, "tid", "")
        title = _obj_attr(thread, "title", "")
        self._ui_thread_state(thread_id, f"{tid} {title}")
        return True

    def _on_scan_post_page_hook(self, thread_id: Any, thread: Any, page: Any) -> bool:
        return bool(
            self._call_in_ui(
                lambda: self._ui_scan_post_page(thread_id, thread, page),
                default=True,
            )
        )

    def _ui_scan_post_page(self, thread_id: Any, thread: Any, page: Any) -> bool:
        tid = _obj_attr(thread, "tid", "")
        title = _obj_attr(thread, "title", "")
        self._ui_thread_state(thread_id, f"{tid}:{page} {title}")
        return True

    def _on_scan_thread_state_clear_hook(self) -> None:
        self._post_ui(self.m_stateList.clear)

    # ---- confirm / operate hooks ----
    def _on_confirm_hook(self, op: Any, rule_type: int) -> tuple[bool, int]:
        if self.m_isClosing or self._disposed:
            return False, rule_type
        try:
            result = self._call_in_ui(
                lambda: self._ui_confirm(op, rule_type),
                default=(False, rule_type),
            )
        except Exception:
            LOG.exception("confirm dialog failed")
            return False, rule_type
        if isinstance(result, tuple) and len(result) >= 2:
            try:
                return bool(result[0]), int(result[1])
            except (TypeError, ValueError):
                return bool(result[0]), rule_type
        return False, rule_type

    def _ui_confirm(self, op: Any, rule_type: int) -> tuple[bool, int]:
        if self.m_isClosing or self._disposed:
            return False, rule_type
        try:
            result = self._confirm_runner(op, rule_type)
        except Exception:
            LOG.exception("confirm runner failed")
            return False, int(rule_type)
        if isinstance(result, tuple) and len(result) >= 2:
            return bool(result[0]), int(result[1])
        if result is None:
            return False, int(rule_type)
        return bool(result), int(rule_type)

    def _confirm_runner(self, op: Any, rule_type: int = 0) -> tuple[bool, int]:
        """Show the modal confirmation dialog (default; replaceable for tests)."""
        return self._default_confirm_runner(op, rule_type)

    def _default_confirm_runner(self, op: Any, rule_type: int = 0) -> tuple[bool, int]:
        image_cache = getattr(self.core, "image_cache", None)
        dlg = ConfirmDialog(
            op,
            self.cfg.plan,
            self.cfg.cache,
            parent=self,
            image_cache=image_cache,
            open_rule_callback=self._open_rule_page,
            add_blacklist_callback=self._add_blacklist_from_confirm,
        )
        try:
            dlg.exec()
        except Exception:
            LOG.exception("ConfirmDialog.exec failed")
        if hasattr(dlg, "result_pair"):
            try:
                accepted, out_type = dlg.result_pair()
                return bool(accepted), int(out_type)
            except Exception:
                pass
        return bool(getattr(dlg, "confirmed", False)), int(
            getattr(dlg, "rule_type", rule_type)
        )

    def _on_post_d2y_hook(self, portrait: str, d2f: str) -> None:
        self._post_ui(lambda: self._apply_rule_d2y(portrait, d2f))

    def _on_rule_d2y_hook(self, portrait: str, d2f: str) -> None:
        self._post_ui(lambda: self._apply_rule_d2y(portrait, d2f))

    def _apply_rule_d2y(self, portrait: str, d2f: str) -> None:
        dlg = self.m_settingDlg
        if dlg is None:
            return
        page = getattr(dlg, "black_list_rules_page", None)
        if page is None:
            return
        setter = getattr(page, "set_rule_d2y", None)
        if callable(setter):
            try:
                setter(portrait, d2f)
            except Exception:
                LOG.exception("set_rule_d2y failed")

    def _on_play_sound_hook(self, name: str) -> None:
        self._post_ui(lambda: self._play_sound_ui(name))

    def _play_sound_ui(self, name: Any) -> None:
        try:
            play_sound(str(name))
        except Exception:
            pass

    # ------------------------------------------------------------------
    # startup (port of OnInitDialog)
    # ------------------------------------------------------------------
    def _initialize(self) -> None:
        # 初始化日志
        self.m_log.log(
            "<font color=green>软件</font><font color=red>免费</font><font color=green>下载</font>"
        )

        # 读取设置：监听账号切换，刷新贴吧名输入框
        cfg = self.cfg
        try:
            cfg.add_user_switched_listener(self._on_config_user_switched)
        except Exception:
            LOG.exception("failed to register user-switch listener")

        if not getattr(self.core, "_config_loaded", False):
            loader = getattr(self.core, "load_config", None)
            if callable(loader):
                try:
                    loader()
                except Exception:
                    LOG.exception("load_config failed")
            else:
                load_all = getattr(cfg, "load_all", None)
                if callable(load_all):
                    try:
                        load_all()
                    except Exception:
                        LOG.exception("cfg.load_all failed")
        # In case load_all() did not notify (DEFAULT user branch), sync from config.
        try:
            self.forum_name_edit.setText(str(cfg.user_config.forum_name or ""))
        except Exception:
            pass
        try:
            self.m_pageEdit.setText(str(cfg.global_config.scan_page or "1"))
        except Exception:
            pass
        try:
            apply_theme(getattr(cfg.global_config, "theme", "light"))
        except Exception:
            LOG.exception("failed to apply theme")

        # 自动更新（后台线程）
        if bool(getattr(cfg.global_config, "auto_update", False)):
            self._start_auto_update_thread()

        # 默认启用黑名单 / 新版客户端接口（C++ applies these after loading config）
        try:
            cfg.plan.black_list_enable = True
            cfg.plan.nick_name_interface = True
            cfg.plan.clawer_interface = 0
        except Exception:
            pass

        # 初次运行先看关于
        if bool(getattr(cfg.global_config, "first_run", False)):
            cfg.global_config.first_run = False
            try:
                cfg.save_global()
            except Exception:
                pass
            info(self, "本软件免费！开源！如果你花钱买或下载的，恭喜你被骗了！")
            self.open_settings()
            if self.m_settingDlg is not None:
                show_about = getattr(self.m_settingDlg, "show_about", None)
                if callable(show_about):
                    show_about()

        # 模型文件自检处理，兼容更新问题
        self._check_model_files()

        # 如果设置了自动更新，启动时静默检查一次
        if bool(getattr(cfg.global_config, "auto_update", False)):
            status, depend_files = self._raw_update_check(True)
            if status == UPDATE_HAS_UPDATE:
                self._apply_core_update_info("-有新版本", depend_files)
            elif status in (UPDATE_NO_UPDATE, UPDATE_FAILED_TO_GET_INFO):
                self._apply_core_update_info("", depend_files)

        # 每24小时清除已封名单（临时解决方案，相当于不保存已封名单）
        try:
            cfg.cache.banned_user.clear()
        except Exception:
            pass

        start = getattr(self.core, "start", None)
        if callable(start):
            try:
                start()
            except Exception:
                LOG.exception("core.start failed")

        self.setWindowTitle("贴吧管理器-" + VERSION)
        self.on_pro_win_check_change()

        if self._fire_post_init:
            self._fire_main_dialog_post_init()

        # 启动后自动确认贴吧
        try:
            auto_verify = bool(cfg.plan.auto_verify)
        except Exception:
            auto_verify = False
        if auto_verify and self.forum_name_edit.text() != "":
            QTimer.singleShot(0, self.OnBnClickedButton1)

    def _fire_main_dialog_post_init(self) -> None:
        """Fire the C++ ``g_mainDialogPostInitEvent`` once."""
        if self._post_init_fired:
            return
        self._post_init_fired = True
        events = getattr(self.core, "events", None)
        if events is not None:
            try:
                events.fire_extra("main_dialog_post_init")
            except Exception:
                LOG.exception("main_dialog_post_init listener failed")

    def _check_model_files(self) -> None:
        try:
            root = Path(getattr(self.paths, "root", self.paths))
        except Exception:
            return
        model_dir = root / "Model"
        try:
            model_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        for fname in (
            "detect.caffemodel",
            "detect.prototxt",
            "sr.caffemodel",
            "sr.prototxt",
        ):
            dst = model_dir / fname
            src = root / "Update" / "Model" / fname
            try:
                if not dst.exists() and src.is_file():
                    shutil.move(str(src), str(dst))
            except OSError:
                LOG.exception("failed to move model file %s", fname)

    def _on_config_user_switched(self, name: str = "") -> None:
        try:
            self.forum_name_edit.setText(str(self.cfg.user_config.forum_name or ""))
        except Exception:
            pass

    # ------------------------------------------------------------------
    # update handling
    # ------------------------------------------------------------------
    def _default_update_check(self, silent: bool) -> Any:
        fn = _resolve_check_update()
        if fn is None:
            return UPDATE_FAILED_TO_GET_INFO, []
        if silent:
            try:
                return fn(True)
            except TypeError:
                try:
                    return fn()
                except TypeError:
                    return fn(True, False)
        try:
            return fn(False, ask=self._ask_update_prompt)
        except TypeError:
            try:
                return fn(False)
            except TypeError:
                return fn()

    def _ask_update_prompt(self, text: str) -> bool:
        return bool(
            self._call_in_ui(lambda: ask_yes_no(self, text), default=False)
        )

    def _raw_update_check(self, silent: bool = True) -> tuple[str, list[Any]]:
        checker = self._update_check
        if checker is None:
            checker = self._original_core_update_checker
        if checker is None:
            checker = self._default_update_check
        try:
            try:
                result = checker(bool(silent))
            except TypeError:
                result = checker()
        except Exception:
            LOG.exception("update check failed")
            return UPDATE_FAILED_TO_GET_INFO, []

        if isinstance(result, tuple):
            status_raw = result[0] if len(result) >= 1 else ""
            deps_raw = result[1] if len(result) >= 2 else []
        else:
            status_raw = result
            deps_raw = []

        if deps_raw is None:
            deps: list[Any] = []
        elif isinstance(deps_raw, (str, bytes)):
            deps = []
        else:
            try:
                deps = list(deps_raw)
            except TypeError:
                deps = []
        return self._normalize_update_status(status_raw), deps

    @staticmethod
    def _normalize_update_status(status: Any) -> str:
        text = "" if status is None else str(status).strip()
        low = text.lower()
        if low in (
            "has_update",
            "update_has_update",
            "有新版本",
            "-有新版本",
        ):
            return UPDATE_HAS_UPDATE
        if low in (
            "need_restart",
            "update_need_restart",
            "更新完毕，请重启",
            "-更新完毕，请重启",
        ):
            return UPDATE_NEED_RESTART
        if low in ("", "no_update", "update_no_update", "none", "false"):
            return UPDATE_NO_UPDATE
        if low in (
            "failed",
            "failed_to_get_info",
            "update_failed_to_get_info",
            "failure",
            "error",
        ):
            return UPDATE_FAILED_TO_GET_INFO
        return UPDATE_FAILED_TO_GET_INFO

    def _start_auto_update_thread(self) -> None:
        t = threading.Thread(
            target=self._auto_update_worker,
            name="tbm-auto-update",
            daemon=True,
        )
        self._auto_update_thread = t
        t.start()

    def _auto_update_worker(self) -> None:
        try:
            status, deps = self._raw_update_check(False)
        except Exception:
            status, deps = UPDATE_FAILED_TO_GET_INFO, []
        self._post_ui(lambda: self._apply_auto_update_result((status, deps)))

    def _apply_auto_update_result(self, result: Any) -> None:
        if isinstance(result, tuple):
            status = result[0] if result else ""
            deps = result[1] if len(result) > 1 else []
        else:
            status, deps = result, []
        normalized = self._normalize_update_status(status)
        if normalized == UPDATE_FAILED_TO_GET_INFO:
            self.set_update_info("", deps)
            self.m_stateStatic.setText(
                "检查更新失败：获取文件信息失败，在设置里手动检查更新"
            )
        elif normalized == UPDATE_NO_UPDATE:
            self.set_update_info("", deps)
            self.m_stateStatic.setText("待机中 " + random_tip())
        elif normalized == UPDATE_HAS_UPDATE:
            self.set_update_info("has_update", deps)
            self.m_stateStatic.setText("待机中 有新版本")
        elif normalized == UPDATE_NEED_RESTART:
            self.set_update_info("need_restart", deps)
        else:
            self.set_update_info("", deps)

    def _core_update_checker(self, silent: bool = True) -> tuple[str, list[Any]]:
        status, deps = self._raw_update_check(bool(silent))
        if status == UPDATE_HAS_UPDATE:
            return "has_update", deps
        if status == UPDATE_NEED_RESTART:
            return "need_restart", deps
        return "", deps

    def _on_core_update_info(self, has_update: Any, depend_files: Any) -> None:
        deps = list(depend_files) if depend_files is not None else []
        self._post_ui(lambda: self._apply_core_update_info(has_update, deps))

    def _apply_core_update_info(self, has_update: Any, depend_files: list[Any]) -> None:
        self.set_update_info(has_update, depend_files)
        dlg = self.m_settingDlg
        if dlg is not None:
            try:
                dlg.tools_page.update_version_label()
            except Exception:
                pass
        cb = self._chained_update_info_callback
        if cb is not None:
            try:
                cb(has_update, depend_files)
            except Exception:
                pass

    def set_update_info(self, has_update: Any, depend_files: Any = None) -> None:
        text = "" if has_update is None else str(has_update)
        low = text.strip().lower()
        if low in (
            "has_update",
            "update_has_update",
            "-有新版本",
            "有新版本",
        ):
            self.m_hasUpdate = "-有新版本"
        elif low in (
            "need_restart",
            "update_need_restart",
            "-更新完毕，请重启",
            "更新完毕，请重启",
        ):
            self.m_hasUpdate = "-更新完毕，请重启"
        elif low in (
            "",
            "no_update",
            "update_no_update",
            "failed",
            "failed_to_get_info",
            "update_failed_to_get_info",
            "none",
        ):
            self.m_hasUpdate = ""
        else:
            self.m_hasUpdate = text

        self.on_pro_win_check_change()

        for item in depend_files or []:
            name = _dep_attr(item, "name", "Name")
            version = _dep_attr(item, "version", "Version", "VERSION")
            if name == "libcurl.dll":
                self.m_libcurlV = version
            elif name == "curl.exe":
                self.m_curlV = version
            elif name == "7za.exe":
                self.m_7zaV = version

    def on_pro_win_check_change(self) -> None:
        plan = self.cfg.plan
        pro = bool(getattr(plan, "window_pro", False))
        self.m_StaticConQueneCount.setVisible(pro)
        self.m_StaticOpeQueneCount.setVisible(pro)

        if self.m_explorerButton.isEnabled():
            try:
                plan_name = str(self.cfg.user_config.plan)
            except Exception:
                plan_name = "默认"
            operator = getattr(self.core, "operator", None)
            forum_name = ""
            user_name = ""
            if operator is not None:
                try:
                    forum_name = str(operator.get_forum_name() or "")
                except Exception:
                    forum_name = ""
                try:
                    user_name = str(operator.get_user_name() or "")
                except Exception:
                    user_name = ""
            show_name = bool(getattr(plan, "show_name", False))
            if plan_name != "默认":
                if show_name:
                    self.setWindowTitle(
                        f"{plan_name} - {user_name} - 贴吧管理器-{VERSION}{self.m_hasUpdate}"
                    )
                    self._set_tray_tooltip(f"{plan_name} - {user_name}")
                else:
                    self.setWindowTitle(
                        f"{plan_name} - 贴吧管理器-{VERSION}{self.m_hasUpdate}"
                    )
                    self._set_tray_tooltip(plan_name)
            else:
                if show_name:
                    self.setWindowTitle(
                        f"{forum_name} - {user_name} - 贴吧管理器-{VERSION}{self.m_hasUpdate}"
                    )
                    self._set_tray_tooltip(f"{forum_name} - {user_name}")
                else:
                    self.setWindowTitle(
                        f"{forum_name} - 贴吧管理器-{VERSION}{self.m_hasUpdate}"
                    )
                    self._set_tray_tooltip(forum_name)
        else:
            self.setWindowTitle(f"贴吧管理器-{VERSION}{self.m_hasUpdate}")

    def _set_tray_tooltip(self, tip: str) -> None:
        self._tray_tip = tip
        try:
            self.tray_icon.setToolTip(tip)
        except Exception:
            pass

    # C++ member-name alias
    OnProWinCheckChange = on_pro_win_check_change

    # ------------------------------------------------------------------
    # confirm forum (OnBnClickedButton1)
    # ------------------------------------------------------------------
    def _apply_cookie(self) -> None:
        apply_fn = getattr(self.core, "apply_cookie", None)
        if callable(apply_fn):
            apply_fn()
            return
        api = getattr(self.core, "api", None)
        if api is not None and hasattr(api, "set_cookie"):
            try:
                api.set_cookie(self.cfg.cookie.cookie)
            except Exception:
                pass

    def _confirm_error_reset(self) -> None:
        self.m_stateStatic.setText("待机中 " + random_tip())
        self.forum_name_edit.setEnabled(True)
        self.confirm_button.setEnabled(True)

    def on_confirm_forum(self) -> None:
        forum_name = self.forum_name_edit.text()
        if forum_name == "":
            error(self, "请输入贴吧名！")
            return

        # 插件前置事件（可拦截）
        events = getattr(self.core, "events", None)
        if events is not None:
            try:
                results = events.fire_extra("pre_set_tieba", forum_name)
            except Exception:
                results = []
            if any(r is False for r in results):
                return

        self.forum_name_edit.setEnabled(False)
        self.confirm_button.setEnabled(False)
        self.m_stateStatic.setText("验证贴吧中")

        cfg = self.cfg
        plan = cfg.plan
        gcfg = cfg.global_config
        api = getattr(self.core, "api", None)
        operator = getattr(self.core, "operator", None)
        if api is None or operator is None:
            self._confirm_error_reset()
            return

        has_cache = False
        use_cache = False
        cur_time = int(time.time())
        cache_time_diff = 0

        # 缓存查验机制
        for i in list(getattr(gcfg, "forum_cache", []) or []):
            if i.forum_name == forum_name:
                has_cache = True
                self.m_log.log(
                    "<font color=green>存在贴吧信息缓存：</font>"
                    + forum_name
                    + "<font color=green> 吧，缓存时间：</font>"
                    + format_yyyymmdd_hhmmss(int(i.cache_time))
                )
                cache_time_diff = int(cur_time - int(i.cache_time))
                if cache_time_diff < 60 * 60:
                    self.m_log.log(
                        "缓存时间距今小于1小时,将使用缓存数据 %.f" % cache_time_diff
                    )
                    use_cache = True
                break

        if not use_cache:
            res = None
            try:
                res = api.get_forum(forum_name)
            except Exception:
                LOG.exception("api.get_forum failed")
                res = None
            if res is None and str(getattr(api, "last_error", "") or "") == "-65536":
                error(self, "连接超时...")
                self._confirm_error_reset()
                return
            if res is None:
                if has_cache:
                    if not bool(getattr(plan, "auto_scan", False)):
                        self.m_log.log(
                            "<font color=red>贴吧不存在！但是本地有缓存记录,惊不惊喜?意不意外?将使用缓存记录!</font>"
                        )
                    use_cache = True
                else:
                    # API 获取 fid
                    try:
                        a_fid = api.get_fid(forum_name)
                    except Exception:
                        LOG.exception("api.get_fid failed")
                        a_fid = ""
                    if a_fid != "":
                        if (
                            not cfg.user_name
                            or cfg.user_name in ("", "[NULL]")
                        ):
                            error(self, "当前账号 为空")
                            self._confirm_error_reset()
                            return
                        operator.set_forum(a_fid, forum_name)
                        operator.set_user(cfg.user_name)
                        self._apply_cookie()
                        try:
                            tbs, is_login = api.get_tbs()
                        except Exception:
                            tbs, is_login = "", "0"
                        if tbs == "":
                            error(self, "获取口令号失败")
                            self._confirm_error_reset()
                            return
                        if is_login != "1":
                            error(self, "未登录状态")
                            self._confirm_error_reset()
                            return
                        verify_msg = (
                            "度娘抽了！需要图像旋转验证！但是2.8版本增加了新的方法替代解决此问题，"
                            "惊不惊喜?意不意外?"
                        )
                        self.m_log.log(f"<font color=red>{verify_msg}</font>")
                        error(self, verify_msg)
                        # C++ 此处 break：继续走缓存更新/新建流程
                    else:
                        error(
                            self,
                            "贴吧不存在！(也可能是度娘抽了...大概率是访问过于频繁导致需要图像旋转验证，请稍后再试。)",
                        )
                        self._confirm_error_reset()
                        return
            else:
                fid = str(res.get("fid", "") or "") if isinstance(res, dict) else ""
                canonical = (
                    str(res.get("fname", "") or "") if isinstance(res, dict) else ""
                ) or forum_name
                operator.set_forum(fid, canonical)
                operator.set_user(cfg.user_name)
                self._apply_cookie()
                try:
                    bawu_info = api.get_bawu_info(fid or canonical)
                except Exception:
                    LOG.exception("api.get_bawu_info failed")
                    bawu_info = None
                if bawu_info is None:
                    error(self, "请在设置-账号管理登录百度账号")
                    self._confirm_error_reset()
                    return
                try:
                    has_power = api.has_bawu_power(bawu_info)
                except Exception:
                    has_power = False
                if not has_power:
                    warn(self, "您不是吧主或小吧主或语音小编，无法删帖封号！")
                try:
                    tbs, is_login = api.get_tbs()
                except Exception:
                    tbs, is_login = "", "0"
                if tbs == "":
                    error(self, "获取口令号失败！")
                    self._confirm_error_reset()
                    return

        # Cache 标签：缓存更新机制
        if not use_cache:
            forum_name = operator.get_forum_name()
        for i in list(getattr(gcfg, "forum_cache", []) or []):
            if i.forum_name == forum_name:
                if use_cache:
                    # 使用 Cache
                    operator.set_forum(i.forum_id, i.forum_name)
                    operator.set_user(i.user_name)
                    self._apply_cookie()
                    try:
                        tbs, is_login = api.get_tbs()
                    except Exception:
                        tbs, is_login = "", "0"
                    if tbs == "":
                        error(self, "使用缓存,获取口令号失败")
                        self._confirm_error_reset()
                        return
                    if is_login != "1":
                        error(self, "使用缓存,未登录状态")
                        self._confirm_error_reset()
                        return
                    self.m_log.log(
                        "<font color=green>使用贴吧信息缓存：</font>"
                        + operator.get_forum_name()
                        + "<font color=green> 吧，缓存时间：</font>"
                        + format_yyyymmdd_hhmmss(int(i.cache_time))
                    )
                else:
                    # 更新 Cache
                    i.forum_name = operator.get_forum_name()
                    i.forum_id = operator.get_forum_id()
                    i.user_name = operator.get_user_name()
                    i.cache_time = int(time.time())
                    self.m_log.log(
                        "<font color=green>更新贴吧信息缓存：</font>"
                        + operator.get_forum_name()
                        + "<font color=green> 吧，更新时间：</font>"
                        + format_yyyymmdd_hhmmss(int(i.cache_time))
                    )
                has_cache = True
                break

        # 新建缓存
        if not has_cache and not use_cache:
            try:
                gcfg.forum_cache.append(
                    ForumCache(
                        forum_id=operator.get_forum_id(),
                        forum_name=operator.get_forum_name(),
                        user_name=operator.get_user_name(),
                        cache_time=int(time.time()),
                    )
                )
            except Exception:
                LOG.exception("failed to append forum cache")
            self.m_log.log(
                "<font color=green>创建贴吧信息缓存：</font>"
                + operator.get_forum_name()
                + "<font color=green> 吧，创建时间：</font>"
                + format_yyyymmdd_hhmmss()
            )

        # 成功
        self.m_stateStatic.setText("待机中 " + random_tip())
        self.start_button.setEnabled(True)
        self.page_edit.setEnabled(True)
        self.explorer_button.setEnabled(True)
        try:
            cfg.user_config.forum_name = operator.get_forum_name()
            cfg.save_user()
        except Exception:
            LOG.exception("failed to save user config")
        self.m_log.log(
            "<font color=green>确认监控贴吧：</font>"
            + operator.get_forum_name()
            + "<font color=green> 吧，使用账号：</font>"
            + operator.get_user_name()
        )
        self.forum_name_edit.setText(operator.get_forum_name())
        self.on_pro_win_check_change()
        if events is not None:
            try:
                events.fire_extra("post_set_tieba", operator.get_forum_name())
            except Exception:
                LOG.exception("post_set_tieba listener failed")
        # 确认贴吧后自动扫描
        if bool(getattr(plan, "auto_scan", False)):
            self.OnBnClickedButton2()

    # ------------------------------------------------------------------
    # start / stop / other windows
    # ------------------------------------------------------------------
    def on_start_scan(self) -> None:
        plan = self.cfg.plan
        if not getattr(plan, "illegal_rules", None):
            error(self, "至少设置一个违规规则！")
            self.open_settings()
            return
        tmp = self.page_edit.text()
        parts = tmp.split("-")
        if len(parts) == 2:
            s = atoi(parts[0])
            e = atoi(parts[1])
            if s < 1 or e < 1 or s >= e:
                self.page_edit.setText("1")
                tmp = "1"
            else:
                tmp = f"{s}-{e}"
                self.page_edit.setText(tmp)
        elif atoi(tmp) < 1:
            self.page_edit.setText("1")
            tmp = "1"
        self.cfg.global_config.scan_page = tmp
        try:
            self.cfg.save_global()
        except Exception:
            LOG.exception("failed to save global config")
        start = getattr(self.core, "start_scan", None)
        if callable(start):
            start(tmp)

    def on_stop_scan(self) -> None:
        stop = getattr(self.core, "stop_scan", None)
        if callable(stop):
            stop()

    def _show_dialog(self, dlg: Any) -> None:
        try:
            dlg.show()
        except Exception:
            pass
        try:
            dlg.raise_()
        except Exception:
            pass
        try:
            dlg.activateWindow()
        except Exception:
            pass

    def _create_with_factory(
        self,
        factory: Optional[Callable[..., Any]],
        default_cls: Callable[..., Any],
        attempts: list[tuple[tuple[Any, ...], dict[str, Any]]],
    ) -> Any:
        target = factory if factory is not None else default_cls
        last_exc: Optional[BaseException] = None
        for args, kwargs in attempts:
            try:
                return target(*args, **kwargs)
            except TypeError as exc:
                last_exc = exc
                continue
        if last_exc is not None:
            raise last_exc
        return target()

    # ---- settings ----
    def open_settings(self) -> Any:
        if self.m_settingDlg is None:
            attempts = [
                ((self.core, self), {"main_window": self, "login_dialog_factory": self._login_dialog_factory}),
                ((self.core, self), {"main_window": self}),
                ((self.core, self), {}),
                ((self.core,), {}),
                ((), {}),
            ]
            if self._login_dialog_factory is None:
                attempts[0] = ((self.core, self), {"main_window": self})
            dlg = self._create_with_factory(
                self._settings_factory, SettingsDialog, attempts
            )
            self.m_settingDlg = dlg
            for sig_name, slot in (
                ("user_switched", self._on_settings_user_switched),
                ("settings_applied", self._on_settings_applied),
                ("closed", self._on_settings_closed),
            ):
                sig = getattr(dlg, sig_name, None)
                if sig is not None and hasattr(sig, "connect"):
                    try:
                        sig.connect(slot)
                    except Exception:
                        pass
            about = getattr(dlg, "about_page", None)
            if about is not None:
                try:
                    about.update_checker = self._about_update_checker
                except Exception:
                    pass
            self._show_dialog(dlg)
        else:
            dlg = self.m_settingDlg
            self._show_dialog(dlg)
        return dlg

    def _about_update_checker(self) -> Any:
        status, deps = self._raw_update_check(False)
        dlg = self.m_settingDlg
        if dlg is not None:
            about = getattr(dlg, "about_page", None)
            if about is not None:
                try:
                    about.depend_files = list(deps)
                except Exception:
                    pass
        return status

    def _on_settings_user_switched(self, *args: Any) -> None:
        try:
            self.forum_name_edit.setText(str(self.cfg.user_config.forum_name or ""))
        except Exception:
            pass
        self.on_pro_win_check_change()

    def _on_settings_applied(self, *args: Any) -> None:
        self.on_pro_win_check_change()

    def _on_settings_closed(self, *args: Any) -> None:
        self.m_settingDlg = None
        self.on_pro_win_check_change()

    # ---- explorer ----
    def open_explorer(self) -> Any:
        if self.m_explorerDlg is None:
            attempts = [
                (
                    (self, self.core),
                    {
                        "on_open_blacklist": self._open_blacklist_from_explorer,
                        "on_open_rule": self._open_rule_page,
                        "auto_load": False,
                    },
                ),
                (
                    (self, self.core),
                    {
                        "open_blacklist_callback": self._open_blacklist_from_explorer,
                        "open_rule_callback": self._open_rule_page,
                        "auto_load": False,
                    },
                ),
                ((self, self.core), {"auto_load": False}),
                ((self, self.core), {}),
                ((self,), {}),
                ((), {}),
            ]
            dlg = self._create_with_factory(
                self._explorer_factory, ExplorerDialog, attempts
            )
            self.m_explorerDlg = dlg
            if not hasattr(dlg, "on_open_blacklist"):
                try:
                    dlg.on_open_blacklist = self._open_blacklist_from_explorer
                except Exception:
                    pass
            else:
                try:
                    dlg.on_open_blacklist = self._open_blacklist_from_explorer
                except Exception:
                    pass
            if not hasattr(dlg, "on_open_rule"):
                try:
                    dlg.on_open_rule = self._open_rule_page
                except Exception:
                    pass
            else:
                try:
                    dlg.on_open_rule = self._open_rule_page
                except Exception:
                    pass
            for sig_name in ("finished", "destroyed"):
                sig = getattr(dlg, sig_name, None)
                if sig is not None and hasattr(sig, "connect"):
                    try:
                        sig.connect(
                            lambda *a, _dlg=dlg: self._on_explorer_closed(_dlg)
                        )
                    except Exception:
                        pass
            self._show_dialog(dlg)
        else:
            dlg = self.m_explorerDlg
            self._show_dialog(dlg)
        return dlg

    def _on_explorer_closed(self, dlg: Any) -> None:
        if self.m_explorerDlg is dlg:
            self.m_explorerDlg = None

    # ---- plugin ----
    def open_plugin(self) -> Any:
        if self.m_pluginDlg is None:
            manager = getattr(self.core, "plugin_manager", None)
            attempts = [
                ((manager, self), {}),
                ((manager,), {}),
                ((), {}),
            ]
            dlg = self._create_with_factory(
                self._plugin_factory, PluginDialog, attempts
            )
            self.m_pluginDlg = dlg
            for sig_name in ("finished", "destroyed"):
                sig = getattr(dlg, sig_name, None)
                if sig is not None and hasattr(sig, "connect"):
                    try:
                        sig.connect(lambda *a, _dlg=dlg: self._on_plugin_closed(_dlg))
                    except Exception:
                        pass
            self._show_dialog(dlg)
        else:
            dlg = self.m_pluginDlg
            self._show_dialog(dlg)
        return dlg

    def _on_plugin_closed(self, dlg: Any) -> None:
        if self.m_pluginDlg is dlg:
            self.m_pluginDlg = None

    # C++ button-name aliases
    OnBnClickedButton1 = on_confirm_forum
    OnBnClickedButton2 = on_start_scan
    OnBnClickedButton3 = on_stop_scan
    OnBnClickedButton4 = open_plugin
    OnBnClickedButton5 = open_settings
    OnBnClickedButton7 = open_explorer

    # ------------------------------------------------------------------
    # rule / blacklist quick navigation
    # ------------------------------------------------------------------
    def _foreground_settings(self) -> None:
        dlg = self.m_settingDlg
        try:
            self.showNormal()
            self.raise_()
            self.activateWindow()
        except Exception:
            pass
        if dlg is not None:
            try:
                dlg.show()
                dlg.raise_()
                dlg.activateWindow()
            except Exception:
                pass

    def _open_rule_page(
        self,
        rule_name: str,
        rule_type: int = RULE_TYPE_ILLEGA_RULE,
    ) -> None:
        self.open_settings()
        dlg = self.m_settingDlg
        if dlg is None:
            return
        if int(rule_type) == RULE_TYPE_BLACK_LIST:
            show = getattr(dlg, "show_blacklist_rule_page", None)
            if callable(show):
                show()
            page = getattr(dlg, "black_list_rules_page", None)
            if page is not None:
                key = get_string_before(str(rule_name or ""), " : ")
                try:
                    index = page.find_index_from_str(key)
                    page.scroll_to_index(index)
                    page.set_selected_row(index)
                    page.on_change_clicked()
                except Exception:
                    LOG.exception("failed to navigate blacklist rule")
        else:
            show = getattr(dlg, "show_illegal_rules_page", None)
            if callable(show):
                show()
            page = getattr(dlg, "illegal_rules_page", None)
            if page is not None:
                try:
                    index = page.find_index_from_str(str(rule_name or ""))
                    page.scroll_to_index(index)
                    page.set_selected_row(index)
                    page.on_change_clicked()
                except Exception:
                    LOG.exception("failed to navigate illegal rule")
        self._foreground_settings()

    def _open_rule_callback(self, rule_name: str, rule_type: int) -> None:
        # Called from ConfirmDialog on the GUI thread.
        self._open_rule_page(rule_name, rule_type)

    def _open_rule_link(self, rule_name: str) -> None:
        self._open_rule_page(rule_name, RULE_TYPE_ILLEGA_RULE)

    def _add_blacklist_from_confirm(self, nick: str, portrait: str) -> None:
        self.open_settings()
        dlg = self.m_settingDlg
        if dlg is not None:
            show = getattr(dlg, "show_blacklist_rule_page", None)
            if callable(show):
                try:
                    show()
                except Exception:
                    pass
            page = getattr(dlg, "black_list_rules_page", None)
            if page is not None:
                setter = getattr(page, "set_prefill_info", None)
                if callable(setter):
                    try:
                        setter(nick, portrait)
                    except Exception:
                        LOG.exception("set_prefill_info failed")
        self._foreground_settings()

    # Aliases used by older call sites / tests
    def _add_blacklist_callback(self, nick: str, portrait: str) -> None:
        self._add_blacklist_from_confirm(nick, portrait)

    def _open_blacklist_from_explorer(self, nick: str, portrait: str) -> None:
        self._add_blacklist_from_confirm(nick, portrait)

    def _open_blacklist_link(self, rest: str) -> None:
        self.open_settings()
        dlg = self.m_settingDlg
        if dlg is None:
            return
        show = getattr(dlg, "show_blacklist_rule_page", None)
        if callable(show):
            try:
                show()
            except Exception:
                pass
        page = getattr(dlg, "black_list_rules_page", None)
        if page is not None:
            try:
                index = page.find_index_from_second_str(str(rest or ""))
                page.scroll_to_index(index)
                page.set_selected_row(index)
                page.on_change_clicked()
            except Exception:
                LOG.exception("failed to open blacklist rule link")
        self._foreground_settings()

    def _on_open_blacklist_link(self, rest: str) -> None:
        self._call_in_ui(lambda: self._open_blacklist_link(rest), default=None)

    def _on_open_rule_link(self, rule_name: str) -> None:
        self._call_in_ui(lambda: self._open_rule_link(rule_name), default=None)

    # ------------------------------------------------------------------
    # log browser / log actions
    # ------------------------------------------------------------------
    def _on_log_anchor_clicked(self, url: Any) -> None:
        try:
            text = url.toString() if hasattr(url, "toString") else str(url)
        except Exception:
            text = str(url)
        if not text or text == "about:blank":
            return
        handled = False
        try:
            links = getattr(self.core, "links", None)
            if links is not None and hasattr(links, "handle"):
                handled = bool(links.handle(text))
            else:
                handle = getattr(self.core, "handle_link", None)
                if callable(handle):
                    handled = bool(handle(text))
        except Exception:
            LOG.exception("link handler failed")
            handled = False
        if handled:
            return
        try:
            qurl = url if isinstance(url, QUrl) else QUrl(text)
            if qurl.scheme().lower() in ("http", "https"):
                QDesktopServices.openUrl(qurl)
        except Exception:
            pass

    def _on_clear_log_clicked(self) -> None:
        self.m_log.clear()

    def _on_save_log_clicked(self) -> None:
        self.m_saveLogStatic.setEnabled(False)
        try:
            folder = QFileDialog.getExistingDirectory(self, "要保存的目录：")
            if folder:
                self.m_log.save(folder)
        finally:
            self.m_saveLogStatic.setEnabled(True)

    # ------------------------------------------------------------------
    # tray
    # ------------------------------------------------------------------
    def _tray_available(self) -> bool:
        platform = os.environ.get("QT_QPA_PLATFORM", "").lower()
        if "offscreen" in platform or "minimal" in platform:
            return False
        try:
            return bool(QSystemTrayIcon.isSystemTrayAvailable())
        except Exception:
            return False

    def _minimize_to_tray(self) -> None:
        if self.m_isClosing or self._disposed:
            return
        if not self._tray_available():
            return
        try:
            self.hide()
            self.tray_icon.show()
        except Exception:
            pass

    def _restore_from_tray(self, *args: Any) -> None:
        try:
            self.tray_icon.hide()
        except Exception:
            pass
        try:
            self.showNormal()
            self.raise_()
            self.activateWindow()
        except Exception:
            pass

    def _on_tray_activated(self, reason: Any) -> None:
        try:
            if reason == QSystemTrayIcon.ActivationReason.Trigger:
                self._restore_from_tray()
        except Exception:
            pass

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802
        try:
            if (
                event.type() == QEvent.Type.WindowStateChange
                and self.isMinimized()
                and not self.m_isClosing
                and not self._disposed
            ):
                self._minimize_to_tray()
        except Exception:
            pass
        super().changeEvent(event)

    # ------------------------------------------------------------------
    # close (port of OnClose / OnDestroy)
    # ------------------------------------------------------------------
    def closeEvent(self, event: Any) -> None:  # noqa: N802
        if self.m_isClosing:
            event.accept()
            return

        events = getattr(self.core, "events", None)
        if events is not None:
            try:
                results = events.fire_extra("main_dialog_close")
            except Exception:
                results = []
            if any(r is False for r in results):
                event.ignore()
                return

        self.m_isClosing = True

        # stop scan and wait
        try:
            stop = getattr(self.core, "stop_scan", None)
            if callable(stop):
                stop()
        except Exception:
            LOG.exception("stop_scan failed")
        try:
            scanner = getattr(self.core, "scanner", None)
            thread = getattr(scanner, "_scan_thread", None)
            if thread is not None and thread.is_alive():
                thread.join(timeout=5.0)
        except Exception:
            LOG.exception("waiting for scanner failed")

        # save log
        try:
            if bool(getattr(self.cfg.plan, "auto_save_log", False)):
                log_dir = Path(getattr(self.paths, "root", self.paths)) / "Log"
                self.m_log.save(log_dir)
        except Exception:
            LOG.exception("auto save log failed")

        try:
            self.tray_icon.hide()
        except Exception:
            pass

        # shutdown core / save data
        try:
            shutdown = getattr(self.core, "shutdown", None)
            if callable(shutdown):
                shutdown()
            else:
                save_all = getattr(self.core, "save_all", None)
                if callable(save_all):
                    save_all()
        except Exception:
            LOG.exception("core shutdown failed")

        # ensure all config pieces are persisted (C++ OnDestroy)
        for method_name in ("save_user", "save_global", "save_plan"):
            fn = getattr(self.cfg, method_name, None)
            if callable(fn):
                try:
                    fn()
                except Exception:
                    LOG.exception("%s failed", method_name)

        try:
            remove_listener = getattr(
                self.cfg, "remove_user_switched_listener", None
            )
            if callable(remove_listener):
                remove_listener(self._on_config_user_switched)
        except Exception:
            pass

        # destroy event exactly once
        if not self._destroy_event_fired:
            self._destroy_event_fired = True
            if events is not None:
                try:
                    events.fire_extra("main_dialog_destroy")
                except Exception:
                    LOG.exception("main_dialog_destroy listener failed")

        self._disposed = True

        try:
            app = QApplication.instance()
            if app is not None:
                app.quit()
        except Exception:
            pass
        event.accept()


__all__ = ["MainWindow"]
