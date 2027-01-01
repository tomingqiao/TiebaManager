"""Settings dialog and its pages (port of SettingDlg.cpp / *Page.cpp).

The dialog keeps the same tree / page order and the same XML-visible plan
fields as the C++ version.  All pages are ordinary Qt widgets so tests can
inspect or drive them without opening the modal settings window.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import VERSION
from ..config.schema import CookieConfig, PlanConfig
from ..update import GITHUB_RELEASES_PAGE, GITHUB_REPO_URL
from ..utils import atof, atoi
from .common import (
    ClickableLabel,
    app_icon_path,
    ask_yes_no,
    ask_yes_no_cancel,
    error,
    info,
    make_blue_bold_font,
)
from .rule_dialogs import (
    BlackListRulesPage,
    IllegalRulesPage,
    TrustedRulesPage,
    TrustedThreadsPage,
)
from .theme import (
    THEME_LABELS,
    THEMES,
    apply_theme,
    current_theme,
    normalize_theme,
    theme_notifier,
)

NOT_FOUND = "[未找到]"
UPDATE_INFO_URL = "https://tieba.bakasnow.com/TiebaManager/?update&client=10000"
UPDATE_PACK_URL_CURL = "http://tieba.bakasnow.com/TiebaManager/?df&f=libcurl.dll"
MANUAL_UPDATE_URL = GITHUB_RELEASES_PAGE

ABOUT_TEXT = (
    "详细教程：https://github.com/xfgryujk/TiebaManager/wiki\r\n"
    "此程序通过GPLv2协议开源：\r\n"
    "你可以在https://github.com/dog194/TiebaManager得到原版源码\r\n"
    "你可以在https://github.com/tomingqiao/TiebaManager得到此版本源码，求star\r\n"
    "\r\n"
    'html代码只转换了"\'&<>还有空格，其他以网页源码为准，如换行符为<br> (不注意的话会不匹配或匹配太多)\r\n'
    "\r\n"
    "本工具只是提供方便吧务管理，被用来做拆吧等恶意行为造成的损失本工具不负责"
)

ENHANCED_LZL_WARNING = (
    "1 开启后增加额外请求获取帖子前10不被折叠的楼中楼\n\r"
    "2 流量增加，扫描时间增加，所以扫描间隔建议60s以上\n\r"
    "3 获取的额外楼中楼用户等级可能无法获取，因此启用该功能后相关规则需要修改\n\r"
    "4 相关规则建议全部重新检查，尤其是含有次数等的正则规则\n\r\n\r"
    "是否开启？"
)

CHECK_BAN_WARNING = (
    "1 尽管做了优化\n"
    "2 开始后尽量不要修改设置或者黑名单列表内容。\n"
    "3 要修改设置请等待查询结束后\n\n"
    "是否开启？"
)


# ==========================================================================
# File version helpers (Helper/StringHelper.cpp)
# ==========================================================================
def get_higher_version_string(version_a: str, version_b: str) -> str:
    """Port of GetHigherVersionString: only four-part x.x.x.x names compare."""
    args_a = str(version_a).split(".")
    args_b = str(version_b).split(".")
    if len(args_a) != 4 or len(args_b) != 4:
        return ""
    if args_a[0] == args_b[0]:
        if args_a[1] == args_b[1]:
            if args_a[2] == args_b[2]:
                return version_a if atoi(args_a[3]) > atoi(args_b[3]) else version_b
            return version_a if atoi(args_a[2]) > atoi(args_b[2]) else version_b
        return version_a if atoi(args_a[1]) > atoi(args_b[1]) else version_b
    return version_a if atoi(args_a[0]) > atoi(args_b[0]) else version_b


def get_file_version_string(path: str | os.PathLike[str]) -> str:
    """Read a PE file's four-part numeric version string.

    The original calls ``GetFileVersionString`` from StringHelper.cpp.  The
    ctypes implementation below reproduces the same ``a.b.c.d`` formatting;
    files without a version resource yield an empty string.
    """
    p = str(path)
    if not p or not os.path.isfile(p) or os.name != "nt":
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        class VS_FIXEDFILEINFO(ctypes.Structure):
            _fields_ = [
                ("dwSignature", wintypes.DWORD),
                ("dwStrucVersion", wintypes.DWORD),
                ("dwFileVersionMS", wintypes.DWORD),
                ("dwFileVersionLS", wintypes.DWORD),
                ("dwProductVersionMS", wintypes.DWORD),
                ("dwProductVersionLS", wintypes.DWORD),
                ("dwFileFlagsMask", wintypes.DWORD),
                ("dwFileFlags", wintypes.DWORD),
                ("dwFileOS", wintypes.DWORD),
                ("dwFileType", wintypes.DWORD),
                ("dwFileSubtype", wintypes.DWORD),
                ("dwFileDateMS", wintypes.DWORD),
                ("dwFileDateLS", wintypes.DWORD),
            ]

        ver = ctypes.WinDLL("version", use_last_error=True)
        GetSize = ver.GetFileVersionInfoSizeW
        GetSize.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
        GetSize.restype = wintypes.DWORD
        GetInfo = ver.GetFileVersionInfoW
        GetInfo.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
        ]
        GetInfo.restype = wintypes.BOOL
        Query = ver.VerQueryValueW
        Query.argtypes = [
            wintypes.LPCVOID,
            wintypes.LPCWSTR,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.UINT),
        ]
        Query.restype = wintypes.BOOL

        dummy = wintypes.DWORD(0)
        size = GetSize(p, ctypes.byref(dummy))
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not GetInfo(p, 0, size, buf):
            return ""
        ptr = ctypes.c_void_p()
        length = wintypes.UINT(0)
        if not Query(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return ""
        if not ptr.value:
            return ""
        fixed = VS_FIXEDFILEINFO.from_address(ptr.value)
        if fixed.dwSignature != 0xFEEF04BD:
            return ""
        ms = int(fixed.dwFileVersionMS)
        ls = int(fixed.dwFileVersionLS)
        return f"{(ms >> 16) & 0xFFFF}.{ms & 0xFFFF}.{(ls >> 16) & 0xFFFF}.{ls & 0xFFFF}"
    except Exception:
        return ""


# ==========================================================================
# Scan page
# ==========================================================================
class ScanPage(QWidget):
    clear_scan_cache_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        row = QHBoxLayout()
        row.addWidget(QLabel("扫描间隔(秒)：", self))
        self.scan_interval_edit = QLineEdit("30", self)
        self.scan_interval_edit.setFixedWidth(46)
        row.addWidget(self.scan_interval_edit)
        row.addWidget(QLabel("(0-600之间的整数) 建议至少30，或者60/120/300", self))
        row.addStretch(1)
        root.addLayout(row)

        self.only_scan_title_check = QCheckBox(
            "只扫描主题列表                (在发主题爆吧时提速不少)", self
        )
        root.addWidget(self.only_scan_title_check)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("扫描每主题最后", self))
        self.scan_page_count_edit = QLineEdit("1", self)
        self.scan_page_count_edit.setFixedWidth(46)
        row2.addWidget(self.scan_page_count_edit)
        row2.addWidget(QLabel("页和第1页 (1或1以上)", self))
        row2.addStretch(1)
        root.addLayout(row2)

        self.brief_log_check = QCheckBox("只输出删贴封号", self)
        root.addWidget(self.brief_log_check)

        row3 = QHBoxLayout()
        row3.addWidget(QLabel("线程数：", self))
        self.thread_count_edit = QLineEdit("2", self)
        self.thread_count_edit.setFixedWidth(46)
        row3.addWidget(self.thread_count_edit)
        row3.addWidget(QLabel("(1-16之间的整数，最好刚好占满网速)", self))
        row3.addStretch(1)
        root.addLayout(row3)

        self.auto_save_log_check = QCheckBox(
            "退出时自动保存日志        (在Log文件夹)", self
        )
        root.addWidget(self.auto_save_log_check)

        self.clawer_interface_check = QCheckBox(
            "扫描使用客户端接口(停止维护)", self
        )
        self.clawer_interface_check.setVisible(False)
        root.addWidget(self.clawer_interface_check)

        self.nick_name_interface_check = QCheckBox("扫描使用新版客户端接口", self)
        root.addWidget(self.nick_name_interface_check)

        self.auto_verify_check = QCheckBox("启动后自动确认贴吧", self)
        root.addWidget(self.auto_verify_check)

        self.auto_scan_check = QCheckBox("确认贴吧后自动扫描", self)
        root.addWidget(self.auto_scan_check)

        root.addStretch(1)

        # events
        self.scan_interval_edit.editingFinished.connect(self.on_scan_interval_edited)
        self.scan_page_count_edit.textChanged.connect(
            lambda _text: self.clear_scan_cache_requested.emit()
        )
        self.scan_page_count_edit.editingFinished.connect(
            self.on_scan_page_count_edited
        )
        self.thread_count_edit.editingFinished.connect(self.on_thread_count_edited)
        self.clawer_interface_check.toggled.connect(
            lambda _checked: self.on_client_interface_changed()
        )
        self.nick_name_interface_check.toggled.connect(
            lambda _checked: self.on_client_interface_changed()
        )

        self._install_aliases()

    def _install_aliases(self) -> None:
        self.m_scanIntervalEdit = self.scan_interval_edit
        self.m_onlyScanTitleCheck = self.only_scan_title_check
        self.m_scanPageCountEdit = self.scan_page_count_edit
        self.m_briefLogCheck = self.brief_log_check
        self.m_threadCountEdit = self.thread_count_edit
        self.m_autoSaveLogCheck = self.auto_save_log_check
        self.m_clawerClientInterfaceCheck = self.clawer_interface_check
        self.m_nicknameClientInterfaceCheck = self.nick_name_interface_check
        self.m_autoVerifyCheck = self.auto_verify_check
        self.m_autoScanCheck = self.auto_scan_check

    # validation (MFC EN_KILLFOCUS handlers)
    def on_scan_interval_edited(self) -> None:
        value = atoi(self.scan_interval_edit.text())
        if value < 0 or value > 600:
            self.scan_interval_edit.setText("5")

    def on_scan_page_count_edited(self) -> None:
        if atoi(self.scan_page_count_edit.text()) < 1:
            self.scan_page_count_edit.setText("1")

    def on_thread_count_edited(self) -> None:
        value = atoi(self.thread_count_edit.text())
        if value < 1 or value > 16:
            self.thread_count_edit.setText("2")

    def on_client_interface_changed(self) -> None:
        if self.nick_name_interface_check.isChecked():
            self.clawer_interface_check.setChecked(False)
        self.clawer_interface_check.setEnabled(
            not self.nick_name_interface_check.isChecked()
        )

    # C++ handler names kept as aliases for tests / familiarity
    OnEnKillfocusEdit1 = on_scan_interval_edited
    OnEnKillfocusEdit5 = on_scan_page_count_edited
    OnEnKillfocusEdit2 = on_thread_count_edited
    OnEnClientInterfaceChange = on_client_interface_changed


# ==========================================================================
# Operate page
# ==========================================================================
class OperatePage(QWidget):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        row1 = QHBoxLayout()
        self.delete_check = QCheckBox("删除违规贴", self)
        row1.addWidget(self.delete_check)
        self.ban_id_check = QCheckBox("封禁违规贴作者", self)
        row1.addWidget(self.ban_id_check)
        self.defriend_check = QCheckBox("拉黑违规贴作者 (小吧主不能用)", self)
        row1.addWidget(self.defriend_check)
        row1.addStretch(1)
        root.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("删贴间隔(秒)：", self))
        self.delete_interval_edit = QLineEdit("2.5", self)
        self.delete_interval_edit.setFixedWidth(60)
        row2.addWidget(self.delete_interval_edit)
        row2.addWidget(QLabel("(0-60，删贴太快会出验证码)", self))
        row2.addStretch(1)
        root.addLayout(row2)

        row3 = QHBoxLayout()
        row3.addWidget(QLabel("封号时长(天)：", self))
        self.ban_duration_combo = QComboBox(self)
        self.ban_duration_combo.addItems(["1天", "3天", "10天"])
        self.ban_duration_combo.setFixedWidth(70)
        row3.addWidget(self.ban_duration_combo)
        row3.addWidget(QLabel("(小吧主只能封1天不然会失败)", self))
        row3.addStretch(1)
        root.addLayout(row3)

        row4 = QHBoxLayout()
        row4.addWidget(QLabel("封  号  原  因：", self))
        self.ban_reason_edit = QLineEdit(self)
        row4.addWidget(self.ban_reason_edit, 1)
        root.addLayout(row4)

        row5 = QHBoxLayout()
        row5.addWidget(QLabel("违规", self))
        self.ban_trig_count_edit = QLineEdit("1", self)
        self.ban_trig_count_edit.setFixedWidth(46)
        row5.addWidget(self.ban_trig_count_edit)
        row5.addWidget(QLabel("次后封禁", self))
        row5.addStretch(1)
        root.addLayout(row5)

        row6 = QHBoxLayout()
        row6.addWidget(QLabel("违规", self))
        self.defriend_trig_count_edit = QLineEdit("5", self)
        self.defriend_trig_count_edit.setFixedWidth(46)
        row6.addWidget(self.defriend_trig_count_edit)
        row6.addWidget(QLabel("次后拉黑", self))
        row6.addStretch(1)
        root.addLayout(row6)

        self.ban_client_interface_check = QCheckBox(
            "封禁用客户端接口 (小吧可封10天)", self
        )
        root.addWidget(self.ban_client_interface_check)

        row7 = QHBoxLayout()
        self.confirm_check = QCheckBox("操作违规贴前确认 (防止误封误删)", self)
        row7.addWidget(self.confirm_check)
        self.play_sound_check = QCheckBox("启用删封音效", self)
        row7.addWidget(self.play_sound_check)
        row7.addStretch(1)
        root.addLayout(row7)

        row8 = QHBoxLayout()
        self.window_pro_check = QCheckBox("启用Pro窗口界面", self)
        row8.addWidget(self.window_pro_check)
        self.show_name_check = QCheckBox("标题/托盘显示用户名", self)
        row8.addWidget(self.show_name_check)
        row8.addStretch(1)
        root.addLayout(row8)

        self.rule_double_click_check = QCheckBox("确认窗口规则跳转改用双击", self)
        root.addWidget(self.rule_double_click_check)

        self.black_list_enable_check = QCheckBox("用户黑名单高级选项：", self)
        root.addWidget(self.black_list_enable_check)

        row9 = QHBoxLayout()
        self.black_list_confirm_check = QCheckBox("强制确认", self)
        row9.addWidget(self.black_list_confirm_check)
        self.black_list_delete_check = QCheckBox("删除黑名单贴", self)
        row9.addWidget(self.black_list_delete_check)
        self.black_list_ban_check = QCheckBox("封禁黑名单作者", self)
        row9.addWidget(self.black_list_ban_check)
        self.black_list_recheck_check = QCheckBox("黑名单对确认窗口生效", self)
        row9.addWidget(self.black_list_recheck_check)
        row9.addStretch(1)
        root.addLayout(row9)

        root.addStretch(1)

        # wiring
        self.ban_id_check.toggled.connect(lambda _c: self.on_ban_id_changed())
        self.defriend_check.toggled.connect(lambda _c: self.on_defriend_changed())
        self.black_list_enable_check.toggled.connect(
            lambda _c: self.on_blacklist_enable_changed()
        )
        self.black_list_confirm_check.toggled.connect(
            lambda _c: self.on_blacklist_confirm_changed()
        )
        self.ban_trig_count_edit.editingFinished.connect(
            self.on_ban_trig_count_edited
        )
        self.defriend_trig_count_edit.editingFinished.connect(
            self.on_defriend_trig_count_edited
        )
        self.delete_interval_edit.editingFinished.connect(
            self.on_delete_interval_edited
        )

        # initial enabled state mirrors the handlers
        self.on_ban_id_changed()
        self.on_defriend_changed()
        self.on_blacklist_enable_changed()

        self._install_aliases()

    def _install_aliases(self) -> None:
        self.m_deleteCheck = self.delete_check
        self.m_banIDCheck = self.ban_id_check
        self.m_defriendCheck = self.defriend_check
        self.m_banDurationCombo = self.ban_duration_combo
        self.m_deleteIntervalEdit = self.delete_interval_edit
        self.m_banReasonEdit = self.ban_reason_edit
        self.m_banTrigCountEdit = self.ban_trig_count_edit
        self.m_defriendTrigCountEdit = self.defriend_trig_count_edit
        self.m_confirmCheck = self.confirm_check
        self.m_ProWinCheck = self.window_pro_check
        self.m_PlaySoundCheck = self.play_sound_check
        self.m_ShowNameCheck = self.show_name_check
        self.m_RuleDoubleClickCheck = self.rule_double_click_check
        self.m_banClientInterfaceCheck = self.ban_client_interface_check
        self.m_blackListEnableCheck = self.black_list_enable_check
        self.m_blackListConfirmCheck = self.black_list_confirm_check
        self.m_blackListDeleteCheck = self.black_list_delete_check
        self.m_blackListBanCheck = self.black_list_ban_check
        self.m_blackListRecheckCheck = self.black_list_recheck_check

    def on_ban_id_changed(self) -> None:
        enabled = self.ban_id_check.isChecked()
        self.ban_duration_combo.setEnabled(enabled)
        self.ban_reason_edit.setEnabled(enabled)
        self.ban_trig_count_edit.setEnabled(enabled)

    def on_defriend_changed(self) -> None:
        self.defriend_trig_count_edit.setEnabled(self.defriend_check.isChecked())

    def on_ban_trig_count_edited(self) -> None:
        if atoi(self.ban_trig_count_edit.text()) < 1:
            self.ban_trig_count_edit.setText("1")

    def on_defriend_trig_count_edited(self) -> None:
        if atoi(self.defriend_trig_count_edit.text()) < 1:
            self.defriend_trig_count_edit.setText("1")

    def on_delete_interval_edited(self) -> None:
        value = atof(self.delete_interval_edit.text())
        if value < 0 or value > 60:
            self.delete_interval_edit.setText("1.5")

    def on_blacklist_enable_changed(self) -> None:
        enabled = self.black_list_enable_check.isChecked()
        self.black_list_confirm_check.setEnabled(enabled)
        self.black_list_delete_check.setEnabled(enabled)
        self.black_list_ban_check.setEnabled(enabled)
        self.on_blacklist_confirm_changed()

    def on_blacklist_confirm_changed(self) -> None:
        enable_all = self.black_list_enable_check.isChecked()
        enable_confirm = self.black_list_confirm_check.isChecked()
        self.black_list_recheck_check.setEnabled(not ((not enable_all) or enable_confirm))
        if enable_confirm:
            self.black_list_recheck_check.setChecked(False)

    OnBnClickedCheck1 = on_ban_id_changed
    OnBnClickedCheck3 = on_defriend_changed
    OnBnClickedCheckBlEnable = on_blacklist_enable_changed
    OnBnClickedCheckBlForceEnable = on_blacklist_confirm_changed
    OnEnKillfocusEdit3 = on_ban_trig_count_edited
    OnEnKillfocusEdit8 = on_defriend_trig_count_edited
    OnEnKillfocusEdit4 = on_delete_interval_edited


# ==========================================================================
# Aced page
# ==========================================================================
class AcedPage(QWidget):
    def __init__(self, core: Any = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.core = core
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        self.enhanced_lzl_check = QCheckBox("额外获取完整前10层楼中楼", self)
        root.addWidget(self.enhanced_lzl_check)
        root.addWidget(
            QLabel("默认不启用，请点击后认真阅读注意再决定是否启用", self)
        )

        row = QHBoxLayout()
        self.black_check_ban_check = QCheckBox("每日校验25位黑名单永封情况", self)
        row.addWidget(self.black_check_ban_check)
        self.btn_check_ban_now = QPushButton("立即校验50位", self)
        self.btn_check_ban_now.setVisible(False)
        row.addWidget(self.btn_check_ban_now)
        self.btn_check_ban_now_2 = QPushButton("立即校验100位", self)
        self.btn_check_ban_now_2.setVisible(False)
        row.addWidget(self.btn_check_ban_now_2)
        row.addStretch(1)
        root.addLayout(row)

        self.check_ban_label = ClickableLabel(
            "每24小时校验25位管理器黑名单用户全吧封禁状态。(比较急可以双击我)", self
        )
        self.check_ban_label.doubleClicked.connect(self._on_check_ban_label_dblclick)
        root.addWidget(self.check_ban_label)
        root.addWidget(QLabel("", self))

        self.info_no_ace_del_check = QCheckBox("关闭联动删除提醒", self)
        root.addWidget(self.info_no_ace_del_check)

        self.hidden_function_check = QCheckBox("又一个开发中?", self)
        root.addWidget(self.hidden_function_check)
        root.addWidget(QLabel("胎死腹中的功能说明预留位，", self))
        root.addStretch(1)

        self.enhanced_lzl_check.toggled.connect(self.on_enhanced_lzl_toggled)
        self.btn_check_ban_now.clicked.connect(self.on_check_ban_now)
        self.btn_check_ban_now_2.clicked.connect(self.on_check_ban_now_2)

        self._timer50: Optional[QTimer] = None
        self._timer100: Optional[QTimer] = None
        self._install_aliases()

    def _install_aliases(self) -> None:
        self.m_acedEnhancedLzlCheck = self.enhanced_lzl_check
        self.m_acedBlackCheckBanCheck = self.black_check_ban_check
        self.m_infoNoAceDelCheck = self.info_no_ace_del_check
        self.m_tempCheck = self.hidden_function_check
        self.m_static_check_d2f = self.check_ban_label
        self.m_btnCheckBanNow = self.btn_check_ban_now
        self.m_btnCheckBanNow2 = self.btn_check_ban_now_2

    def on_enhanced_lzl_toggled(self, checked: bool) -> None:
        if checked:
            if not ask_yes_no(self, ENHANCED_LZL_WARNING):
                self.enhanced_lzl_check.setChecked(False)

    def _on_check_ban_label_dblclick(self) -> None:
        if ask_yes_no(self, CHECK_BAN_WARNING):
            self.btn_check_ban_now.setVisible(True)
            self.btn_check_ban_now_2.setVisible(True)

    def _add_check(self, count: int) -> None:
        core = self.core
        if core is None:
            return
        try:
            core.add_user_d2f_check(count)
        except Exception:
            pass

    def on_check_ban_now(self) -> None:
        self.btn_check_ban_now.setEnabled(False)
        self._add_check(50)
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self.btn_check_ban_now.setEnabled(True))
        timer.start(2000)
        self._timer50 = timer

    def on_check_ban_now_2(self) -> None:
        self.btn_check_ban_now_2.setEnabled(False)
        self._add_check(100)
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self.btn_check_ban_now_2.setEnabled(True))
        timer.start(2000)
        self._timer100 = timer

    OnBnClickedCheckLzl = on_enhanced_lzl_toggled
    OnBnClickedStaticD2f = _on_check_ban_label_dblclick
    OnBnClickedCheckBan = on_check_ban_now
    OnBnClickedCheckBan2 = on_check_ban_now_2


# ==========================================================================
# Options (plans) page
# ==========================================================================
class OptionsPage(QWidget):
    def __init__(
        self,
        settings_dialog: Optional["SettingsDialog"] = None,
        core: Any = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent if parent is not None else settings_dialog)
        self.settings_dialog = settings_dialog
        self.core = core if core is not None else getattr(settings_dialog, "core", None)
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        self.current_label = QLabel("当前方案：", self)
        root.addWidget(self.current_label)

        self.list_widget = QListWidget(self)
        root.addWidget(self.list_widget, 1)

        row = QHBoxLayout()
        self.edit = QLineEdit(self)
        row.addWidget(self.edit, 1)
        self.new_button = QPushButton("新建方案", self)
        row.addWidget(self.new_button)
        self.delete_button = QPushButton("删除方案", self)
        row.addWidget(self.delete_button)
        self.rename_button = QPushButton("重命名方案", self)
        row.addWidget(self.rename_button)
        root.addLayout(row)

        row2 = QHBoxLayout()
        self.load_button = QPushButton("加载方案", self)
        row2.addWidget(self.load_button)
        self.save_button = QPushButton("写入选中方案", self)
        row2.addWidget(self.save_button)
        row2.addStretch(1)
        root.addLayout(row2)

        self.list_widget.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.new_button.clicked.connect(self.on_new)
        self.delete_button.clicked.connect(self.on_delete)
        self.rename_button.clicked.connect(self.on_rename)
        self.load_button.clicked.connect(self.on_load)
        self.save_button.clicked.connect(self.on_save)

        self.m_currentOptionStatic = self.current_label
        self.m_list = self.list_widget
        self.m_edit = self.edit
        self.m_newOptionsButton = self.new_button
        self.m_deleteOptionsButton = self.delete_button
        self.m_renameOptionsButton = self.rename_button
        self.m_loadOptionsButton = self.load_button
        self.m_saveOptionsButton = self.save_button

        self.refresh_plans()

    # helpers -----------------------------------------------------------
    @property
    def paths(self):
        return self.core.paths if self.core is not None else None

    @property
    def cfg(self):
        return self.core.cfg if self.core is not None else None

    def refresh_plans(self) -> None:
        current = self.list_widget.currentRow()
        self.list_widget.clear()
        if self.cfg is None:
            return
        self.list_widget.addItems(self.cfg.list_plans())
        if self.list_widget.count():
            self.list_widget.setCurrentRow(
                min(max(current, 0), self.list_widget.count() - 1)
            )

    def set_current_label(self, name: str) -> None:
        self.current_label.setText("当前方案：" + str(name))

    @property
    def current_plan_name(self) -> str:
        text = self.current_label.text()
        prefix = "当前方案："
        if text.startswith(prefix):
            return text[len(prefix) :]
        return text[5:]

    def _on_item_double_clicked(self, item: QListWidgetItem) -> None:
        if item is not None:
            self.edit.setText(item.text())

    # buttons -----------------------------------------------------------
    def on_new(self) -> None:
        name = self.edit.text()
        if name == "":
            error(self, "方案名不能为空！")
            return
        if self.cfg is None or self.paths is None:
            return
        self.paths.options_dir.mkdir(parents=True, exist_ok=True)
        path = self.paths.plan_path(name)
        if path.exists():
            error(self, "方案已存在！")
            return
        plan = PlanConfig()
        if not plan.save(path):
            error(self, "保存方案失败！")
            return
        self.list_widget.addItem(name)
        self.list_widget.setCurrentRow(self.list_widget.count() - 1)
        self.on_load()

    def on_delete(self) -> None:
        row = self.list_widget.currentRow()
        if row < 0:
            return
        item = self.list_widget.item(row)
        name = item.text() if item is not None else ""
        if self.cfg is None:
            return
        if not self.cfg.delete_plan(name):
            error(self, "删除方案失败！")
            return
        self.list_widget.takeItem(row)
        if self.list_widget.count() == 0:
            plan = PlanConfig()
            if self.settings_dialog is not None:
                self.settings_dialog.show_plan(plan)
            return
        new_row = 0 if row == 0 else row - 1
        self.list_widget.setCurrentRow(new_row)
        self.on_load()

    def on_rename(self) -> None:
        new_name = self.edit.text()
        if new_name == "":
            error(self, "方案名不能为空！")
            return
        row = self.list_widget.currentRow()
        if row < 0:
            return
        item = self.list_widget.item(row)
        old_name = item.text() if item is not None else ""
        if self.cfg is None:
            return
        if not self.cfg.rename_plan(old_name, new_name):
            error(self, "重命名方案失败！")
            return
        if item is not None:
            item.setText(new_name)
        self.list_widget.setCurrentRow(row)
        label_name = self.current_plan_name
        if label_name == old_name:
            self.set_current_label(new_name)

    def on_load(self) -> None:
        row = self.list_widget.currentRow()
        if row < 0:
            error(self, "请选择一个方案！")
            return
        item = self.list_widget.item(row)
        if item is None or self.paths is None:
            return
        name = item.text()
        path = self.paths.plan_path(name)
        if self.settings_dialog is not None:
            self.settings_dialog.show_plan_in_file(str(path))
        self.set_current_label(name)

    def on_save(self) -> None:
        row = self.list_widget.currentRow()
        if row < 0:
            error(self, "请选择一个方案！")
            return
        item = self.list_widget.item(row)
        if item is None or self.paths is None:
            return
        name = item.text()
        self.paths.options_dir.mkdir(parents=True, exist_ok=True)
        path = self.paths.plan_path(name)
        if self.settings_dialog is not None:
            self.settings_dialog.save_plan_in_dlg(str(path))

    OnBnClickedButton1 = on_new
    OnBnClickedButton2 = on_delete
    OnBnClickedButton3 = on_rename
    OnBnClickedButton4 = on_save
    OnBnClickedButton6 = on_load


# ==========================================================================
# Users page
# ==========================================================================
class UsersPage(QWidget):
    user_switched = Signal(str)

    def __init__(
        self,
        settings_dialog: Optional["SettingsDialog"] = None,
        core: Any = None,
        parent: Optional[QWidget] = None,
        login_dialog_factory: Optional[Callable[..., Any]] = None,
    ):
        super().__init__(parent if parent is not None else settings_dialog)
        self.settings_dialog = settings_dialog
        self.core = core if core is not None else getattr(settings_dialog, "core", None)
        self.login_dialog_factory = login_dialog_factory
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        self.current_label = QLabel("当前账号：", self)
        root.addWidget(self.current_label)
        self.list_widget = QListWidget(self)
        root.addWidget(self.list_widget, 1)

        row = QHBoxLayout()
        self.login_button = QPushButton("登录账号", self)
        row.addWidget(self.login_button)
        self.delete_button = QPushButton("删除账号", self)
        row.addWidget(self.delete_button)
        self.switch_button = QPushButton("切换账号", self)
        row.addWidget(self.switch_button)
        row.addStretch(1)
        root.addLayout(row)

        self.login_button.clicked.connect(self.on_login)
        self.delete_button.clicked.connect(self.on_delete)
        self.switch_button.clicked.connect(self.on_switch)

        self.m_currentUserStatic = self.current_label
        self.m_list = self.list_widget
        self.m_loginButton = self.login_button
        self.m_deleteButton = self.delete_button
        self.m_switchButton = self.switch_button

        self.refresh_users()

    @property
    def cfg(self):
        return self.core.cfg if self.core is not None else None

    def refresh_users(self) -> None:
        current = self.list_widget.currentRow()
        self.list_widget.clear()
        self.list_widget.addItem("[NULL]")
        if self.cfg is not None:
            for name in self.cfg.list_users():
                if name != "[NULL]":
                    self.list_widget.addItem(name)
        if self.list_widget.count():
            self.list_widget.setCurrentRow(
                min(max(current, 0), self.list_widget.count() - 1)
            )
            if current < 0:
                self.list_widget.setCurrentRow(0)
        self.update_switch_enabled()

    def update_switch_enabled(self) -> None:
        confirmed = False
        if self.core is not None:
            confirmed = bool(
                getattr(getattr(self.core, "operator", None), "_forum_id", "")
            )
        self.switch_button.setEnabled(not confirmed)

    def set_current_user_label(self, name: str) -> None:
        self.current_label.setText("当前账号：" + str(name))

    def _make_login_dialog(self) -> Any:
        if self.login_dialog_factory is not None:
            try:
                return self.login_dialog_factory(self, core=self.core)
            except TypeError:
                return self.login_dialog_factory(self)
        from .login_dialog import LoginDialog

        return LoginDialog(self, core=self.core)

    def on_login(self) -> None:
        if self.core is None:
            return
        dlg = self._make_login_dialog()
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        name = str(getattr(dlg, "user_name", "") or getattr(dlg, "m_userName", ""))
        cookie = str(getattr(dlg, "cookie", "") or getattr(dlg, "m_cookie", ""))
        if not name:
            return
        cfg = self.core.cfg
        try:
            cfg.paths.user_dir(name).mkdir(parents=True, exist_ok=True)
            if not CookieConfig(cookie).save(cfg.paths.cookie_path(name)):
                error(self, "保存账号失败！")
                return
        except Exception:
            error(self, "保存账号失败！")
            return

        if cfg.user_name == name:
            cfg.cookie.cookie = cookie
            try:
                self.core.apply_cookie()
            except Exception:
                pass
            cfg.save_user()

        item = self._find_item(name)
        if item is None:
            self.list_widget.addItem(name)
            row = self.list_widget.count() - 1
        else:
            row = self.list_widget.row(item)
        self.list_widget.setCurrentRow(row)

        if cfg.user_name == "[NULL]":
            self.on_switch()

    def _find_item(self, text: str) -> Optional[QListWidgetItem]:
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            if item is not None and item.text() == text:
                return item
        return None

    def on_delete(self) -> None:
        row = self.list_widget.currentRow()
        if row < 0:
            return
        item = self.list_widget.item(row)
        if item is None:
            return
        name = item.text()
        if self.cfg is None:
            return
        if name == self.cfg.user_name:
            error(self, "不能删除当前账号！请重启程序后先切换到[NULL]账号")
            return
        if not self.cfg.delete_user(name):
            # The C++ implementation only needs to delete ck.xml; tolerate
            # extra files when rmtree failed.
            try:
                ck = self.cfg.paths.cookie_path(name)
                if ck.exists():
                    ck.unlink()
                else:
                    raise OSError("delete failed")
            except OSError:
                error(self, "删除账号失败！")
                return
        self.list_widget.takeItem(row)
        if self.list_widget.count():
            self.list_widget.setCurrentRow(0 if row == 0 else row - 1)

    def on_switch(self) -> None:
        row = self.list_widget.currentRow()
        if row < 0 or self.cfg is None:
            return
        if self.core is not None and getattr(
            getattr(self.core, "operator", None), "_forum_id", ""
        ):
            return
        item = self.list_widget.item(row)
        if item is None:
            return
        name = item.text()
        if not self.cfg.switch_user(name):
            return
        try:
            self.core.apply_cookie()
        except Exception:
            pass
        self.set_current_user_label(self.cfg.user_name)
        if self.settings_dialog is not None:
            self.settings_dialog.show_plan(self.cfg.plan)
            self.settings_dialog.m_clearScanCache = False
        self.user_switched.emit(name)

    OnBnClickedButton1 = on_login
    OnBnClickedButton2 = on_delete
    OnBnClickedButton3 = on_switch


# ==========================================================================
# About page
# ==========================================================================
class AboutPage(QWidget):
    update_info = Signal(str, object)
    theme_changed = Signal(str)

    def __init__(
        self,
        settings_dialog: Optional["SettingsDialog"] = None,
        parent: Optional[QWidget] = None,
        update_checker: Optional[Callable[[], Any]] = None,
    ):
        super().__init__(parent if parent is not None else settings_dialog)
        self.settings_dialog = settings_dialog
        self.update_checker = update_checker
        self.depend_files: list[Any] = []
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        theme_row = QHBoxLayout()
        theme_row.addWidget(QLabel("界面主题：", self))
        self.theme_combo = QComboBox(self)
        for theme_name in THEMES:
            self.theme_combo.addItem(THEME_LABELS[theme_name], theme_name)
        self.theme_combo.currentIndexChanged.connect(self._on_theme_index_changed)
        theme_row.addWidget(self.theme_combo)
        theme_row.addStretch(1)
        root.addLayout(theme_row)

        self.about_edit = QPlainTextEdit(self)
        self.about_edit.setReadOnly(True)
        self.about_edit.setPlainText(ABOUT_TEXT)
        root.addWidget(self.about_edit, 1)

        row = QHBoxLayout()
        self.check_update_label = ClickableLabel("检查更新", self)
        make_blue_bold_font(self.check_update_label)
        self.check_update_label.clicked.connect(self.on_check_update)
        row.addWidget(self.check_update_label)
        self.auto_check_update_check = QCheckBox("启动时检查更新", self)
        row.addWidget(self.auto_check_update_check)
        row.addStretch(1)
        root.addLayout(row)

        self.m_edit = self.about_edit
        self.m_checkUpdateStatic = self.check_update_label
        self.m_autoCheckUpdateCheck = self.auto_check_update_check

    # theme helpers -----------------------------------------------------
    def current_theme(self) -> str:
        data = self.theme_combo.currentData()
        if data is None:
            data = self.theme_combo.currentText()
        return normalize_theme(data)

    def set_current_theme(self, theme: Any) -> None:
        name = normalize_theme(theme)
        index = self.theme_combo.findData(name)
        if index < 0 or self.theme_combo.currentIndex() == index:
            return
        blocked = self.theme_combo.blockSignals(True)
        self.theme_combo.setCurrentIndex(index)
        self.theme_combo.blockSignals(blocked)

    def _on_theme_index_changed(self, _index: int) -> None:
        self.theme_changed.emit(self.current_theme())

    # Overridable helper: tests can monkeypatch this method.
    def check_update(self) -> str:
        """Return one of ``no_update`` / ``has_update`` / ``failed``.

        The default implementation has no side effects and reports that the
        local build is up to date (matching the C++ UPDATE_NO_UPDATE path).
        """
        if self.update_checker is not None:
            result = self.update_checker()
            if isinstance(result, tuple):
                return str(result[0])
            return str(result)
        return "no_update"

    def on_check_update(self) -> None:
        result = self.check_update()
        if result == "has_update":
            self.update_info.emit("has_update", list(self.depend_files))
            info(self, "有新版本，请前往 GitHub Releases 页面手动下载更新")
        elif result == "no_update":
            self.update_info.emit("", list(self.depend_files))
            info(self, "已经是最新版本")
        elif result in ("need_restart", "UPDATE_NEED_RESTART"):
            self.update_info.emit("need_restart", list(self.depend_files))
        else:
            self.update_info.emit("", list(self.depend_files))
            if ask_yes_no(self, "获取更新信息失败，打开 GitHub Releases 页面手动更新？"):
                QDesktopServices.openUrl(QUrl(MANUAL_UPDATE_URL))

    OnStnClickedStatic1 = on_check_update


# ==========================================================================
# Tools page
# ==========================================================================
class ToolsPage(QWidget):
    def __init__(
        self,
        settings_dialog: Optional["SettingsDialog"] = None,
        core: Any = None,
        parent: Optional[QWidget] = None,
        root_dir: Optional[str | os.PathLike[str]] = None,
        version_getter: Optional[Callable[[str], str]] = None,
        update_downloader: Optional[Callable[[str, Path], bool]] = None,
    ):
        super().__init__(parent if parent is not None else settings_dialog)
        self.settings_dialog = settings_dialog
        self.core = core if core is not None else getattr(settings_dialog, "core", None)
        if root_dir is None:
            paths = getattr(self.core, "paths", None)
            root_dir = getattr(paths, "root", None) or os.getcwd()
        self.root_dir = Path(root_dir)
        self.version_getter = version_getter or get_file_version_string
        self.update_downloader = update_downloader

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        row = QHBoxLayout()
        self.open_github_button = QPushButton("打开 GitHub 仓库", self)
        row.addWidget(self.open_github_button)
        row.addStretch(1)
        root.addLayout(row)

        cache_row = QHBoxLayout()
        self.save_cache_button = QPushButton("立即保存扫描缓存", self)
        cache_row.addWidget(self.save_cache_button)
        self.clear_image_cache_button = QPushButton("删除图片缓存", self)
        cache_row.addWidget(self.clear_image_cache_button)
        cache_row.addStretch(1)
        root.addLayout(cache_row)

        self.debug_check = QCheckBox(
            "开启Debug，遇到未知信息写入本地文件记录，辅助作者修复或开发", self
        )
        root.addWidget(self.debug_check)
        root.addStretch(1)

        self.open_github_button.clicked.connect(self.on_open_github)
        self.save_cache_button.clicked.connect(self.on_save_cache)
        self.clear_image_cache_button.clicked.connect(self.on_clear_image_cache)
        self.debug_check.toggled.connect(self._sync_debug_flag)

        self.m_btnSaveCache = self.save_cache_button
        self.m_btnClearImageCache = self.clear_image_cache_button
        self.m_checkDebug = self.debug_check

        self._save_timer: Optional[QTimer] = None

    # ------------------------------------------------------------------
    def update_version_label(self) -> None:
        """Kept for compatibility; GitHub updates do not use depend files."""
        return

    UpdateVersionLabel = update_version_label

    def on_open_github(self) -> None:
        QDesktopServices.openUrl(QUrl(GITHUB_REPO_URL))

    OnBnClickedButtonOpenGithub = on_open_github

    def on_save_cache(self) -> None:
        self.save_cache_button.setEnabled(False)
        if self.core is not None:
            try:
                self.core.save_all()
            except Exception:
                pass
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self.save_cache_button.setEnabled(True))
        timer.start(2000)
        self._save_timer = timer

    OnBnClickedButtonSaveCache = on_save_cache

    def _image_cache(self) -> Any:
        core = self.core
        if core is not None:
            cache = getattr(core, "image_cache", None)
            if cache is not None:
                return cache
        return None

    def on_clear_image_cache(self) -> None:
        cache = self._image_cache()
        if cache is None:
            error(self, "无法访问图片缓存！")
            return
        file_count = 0
        cache_dir = getattr(cache, "cache_dir", None)
        if cache_dir is not None:
            try:
                file_count = sum(1 for p in Path(cache_dir).iterdir() if p.is_file())
            except OSError:
                file_count = 0
        db_count = 0
        db_obj = getattr(cache, "db", None)
        if db_obj is not None and hasattr(db_obj, "count"):
            try:
                db_count = int(db_obj.count())
            except Exception:
                db_count = 0
        prompt = (
            "确定删除所有图片缓存吗？\r\n"
            f"将删除 {file_count} 个缓存文件和 {db_count} 条图片数据库记录，且无法恢复。"
        )
        if not ask_yes_no(self, prompt):
            return
        try:
            if hasattr(cache, "clear_all"):
                removed = cache.clear_all()
            else:
                removed = cache.clear_files()
        except Exception as exc:
            error(self, f"删除图片缓存失败：{exc}")
            return
        if isinstance(removed, tuple):
            files = int(removed[0]) if len(removed) > 0 else 0
            rows = int(removed[1]) if len(removed) > 1 else 0
        else:
            files = int(removed or 0)
            rows = 0
            if db_obj is not None and hasattr(db_obj, "clear"):
                try:
                    rows = max(0, int(db_obj.clear()))
                except Exception:
                    rows = 0
        info(self, f"已删除 {files} 个图片缓存文件和 {rows} 条数据库记录")

    OnBnClickedButtonClearImageCache = on_clear_image_cache

    def _sync_debug_flag(self, checked: bool) -> None:
        if self.core is not None:
            try:
                self.core.cfg.plan.tools_debug = bool(checked)
            except Exception:
                pass


# ==========================================================================
# Settings dialog
# ==========================================================================
class SettingsDialog(QDialog):
    """Modeless settings window (``CSettingDlg``)."""

    settings_applied = Signal()
    saved = Signal()
    closed = Signal()
    user_switched = Signal(str)

    PAGE_TITLES = [
        ("扫描", 0),
        ("操作", 1),
        ("进阶", 2),
    ]
    RULE_CHILDREN = [
        ("违规规则", 3),
        ("信任规则", 4),
        ("忽略主题", 5),
        ("用户黑名单", 6),
    ]
    TAIL_TITLES = [
        ("方案", 7),
        ("账号管理", 8),
        ("关于&更新", 9),
        ("工具", 10),
    ]

    def __init__(
        self,
        core: Any,
        parent: Optional[QWidget] = None,
        *,
        main_window: Optional[QWidget] = None,
        login_dialog_factory: Optional[Callable[..., Any]] = None,
        tools_root: Optional[str | os.PathLike[str]] = None,
    ):
        super().__init__(parent)
        self.core = core
        self.main_window = main_window if main_window is not None else parent
        self.m_clearScanCache = False
        self._finish_without_prompt = False
        self._closed_emitted = False
        self._previewing_theme = False
        self._theme_on_open = "light"
        self.m_applyTimer: Optional[QTimer] = None
        self._build_ui(login_dialog_factory=login_dialog_factory, tools_root=tools_root)
        self._populate_initial()
        self.setWindowTitle("设置-" + VERSION)
        icon_path = app_icon_path()
        if icon_path is not None:
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(780, 540)

    # ------------------------------------------------------------------
    def _build_ui(
        self,
        login_dialog_factory: Optional[Callable[..., Any]] = None,
        tools_root: Optional[str | os.PathLike[str]] = None,
    ) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(10, 10, 10, 10)
        root_layout.setSpacing(8)

        body = QHBoxLayout()
        body.setSpacing(8)
        self.tree = QTreeWidget(self)
        self.tree.setHeaderHidden(True)
        self.tree.setFixedWidth(150)
        body.addWidget(self.tree)

        self.stack = QStackedWidget(self)
        body.addWidget(self.stack, 1)
        root_layout.addLayout(body, 1)

        # pages in stack order
        self.scan_page = ScanPage(self)
        self.operate_page = OperatePage(self)
        self.aced_page = AcedPage(self.core, self)
        self.illegal_rules_page = IllegalRulesPage(
            parent=self,
            plan_getter=lambda: self.core.cfg.plan,
            image_cache=getattr(self.core, "image_cache", None),
            base_dirs=[str(self.core.paths.root)] if getattr(self.core, "paths", None) else None,
        )
        self.trusted_rules_page = TrustedRulesPage(
            parent=self,
            plan_getter=lambda: self.core.cfg.plan,
            image_cache=getattr(self.core, "image_cache", None),
            base_dirs=[str(self.core.paths.root)] if getattr(self.core, "paths", None) else None,
        )
        self.trusted_threads_page = TrustedThreadsPage(self)

        lookup = None
        check_d2f = None
        api = getattr(self.core, "api", None)
        events = getattr(self.core, "events", None)
        if api is not None and hasattr(api, "lookup_profile"):
            lookup = lambda portrait: api.lookup_profile(portrait)  # noqa: E731
        if events is not None and hasattr(events, "on_check_d2f"):
            check_d2f = lambda portrait: events.on_check_d2f(portrait)  # noqa: E731
        self.black_list_rules_page = BlackListRulesPage(
            parent=self,
            plan_getter=lambda: self.core.cfg.plan,
            lookup_profile=lookup,
            check_d2f=check_d2f,
        )
        self.options_page = OptionsPage(self, self.core, self)
        self.users_page = UsersPage(
            self,
            self.core,
            self,
            login_dialog_factory=login_dialog_factory,
        )
        self.about_page = AboutPage(self, self)
        self.tools_page = ToolsPage(
            self,
            self.core,
            self,
            root_dir=tools_root,
        )
        self.pages = [
            self.scan_page,
            self.operate_page,
            self.aced_page,
            self.illegal_rules_page,
            self.trusted_rules_page,
            self.trusted_threads_page,
            self.black_list_rules_page,
            self.options_page,
            self.users_page,
            self.about_page,
            self.tools_page,
        ]
        for page in self.pages:
            self.stack.addWidget(page)

        # tree
        self._tree_items: dict[int, QTreeWidgetItem] = {}
        for title, index in self.PAGE_TITLES:
            item = QTreeWidgetItem(self.tree, [title])
            item.setData(0, Qt.ItemDataRole.UserRole, index)
            self._tree_items[index] = item
        self.rules_tree_item = QTreeWidgetItem(self.tree, ["规则"])
        self.rules_tree_item.setData(0, Qt.ItemDataRole.UserRole, 3)
        self._tree_items[3] = self.rules_tree_item
        for title, index in self.RULE_CHILDREN:
            item = QTreeWidgetItem(self.rules_tree_item, [title])
            item.setData(0, Qt.ItemDataRole.UserRole, index)
            self._tree_items[index] = item
        self.rules_tree_item.setExpanded(True)
        self.list_rules_parent_item = self.rules_tree_item
        for title, index in self.TAIL_TITLES:
            item = QTreeWidgetItem(self.tree, [title])
            item.setData(0, Qt.ItemDataRole.UserRole, index)
            self._tree_items[index] = item
        self.tree.currentItemChanged.connect(self._on_tree_current_changed)
        self.tree.setCurrentItem(self._tree_items[0])

        # buttons
        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        button_row.addStretch(1)
        self.apply_button = QPushButton("应用改动", self)
        self.ok_button = QPushButton("确定", self)
        self.ok_button.setDefault(True)
        self.cancel_button = QPushButton("取消", self)
        button_row.addWidget(self.apply_button)
        button_row.addWidget(self.ok_button)
        button_row.addWidget(self.cancel_button)
        root_layout.addLayout(button_row)
        self.apply_button.clicked.connect(self.on_apply)
        self.ok_button.clicked.connect(self.on_ok)
        self.cancel_button.clicked.connect(self.on_cancel)

        # aliases mirroring C++ member names
        self.m_tree = self.tree
        self.m_applyButton = self.apply_button
        self.m_okButton = self.ok_button
        self.m_cancelButton = self.cancel_button
        self.m_scanPage = self.scan_page
        self.m_operatePage = self.operate_page
        self.m_acedPage = self.aced_page
        self.m_illegalRulesPage = self.illegal_rules_page
        self.m_trustedRulesPage = self.trusted_rules_page
        self.m_trustedThreadPage = self.trusted_threads_page
        self.m_blackListRulesPage = self.black_list_rules_page
        self.m_optionsPage = self.options_page
        self.m_usersPage = self.users_page
        self.m_aboutPage = self.about_page
        self.m_toolsPage = self.tools_page

        # invalidate scan cache when rules or scan settings change
        self.scan_page.clear_scan_cache_requested.connect(
            self._on_clear_scan_cache_requested
        )
        self.illegal_rules_page.clear_scan_cache_requested.connect(
            self._on_clear_scan_cache_requested
        )
        self.trusted_rules_page.clear_scan_cache_requested.connect(
            self._on_clear_scan_cache_requested
        )
        self.black_list_rules_page.clear_scan_cache_requested.connect(
            self._on_clear_scan_cache_requested
        )
        self.users_page.user_switched.connect(self.user_switched.emit)
        self.about_page.update_info.connect(self._on_update_info)
        self.about_page.theme_changed.connect(self._on_about_theme_changed)
        try:
            theme_notifier().theme_changed.connect(self._on_global_theme_changed)
        except Exception:
            pass

    def _populate_initial(self) -> None:
        self.show_plan(self.core.cfg.plan)
        self.m_clearScanCache = False
        self.options_page.set_current_label(self.core.cfg.user_config.plan)
        self.users_page.set_current_user_label(self.core.cfg.user_name)
        self.about_page.auto_check_update_check.setChecked(
            bool(self.core.cfg.global_config.auto_update)
        )
        theme = normalize_theme(getattr(self.core.cfg.global_config, "theme", "light"))
        self.about_page.set_current_theme(theme)
        self._theme_on_open = theme

    # ------------------------------------------------------------------
    # theme preview / restore
    # ------------------------------------------------------------------
    def _on_about_theme_changed(self, theme: str) -> None:
        self._previewing_theme = True
        try:
            apply_theme(theme)
        except Exception:
            pass
        finally:
            self._previewing_theme = False

    def _on_global_theme_changed(self, theme: str) -> None:
        try:
            self.about_page.set_current_theme(theme)
        except Exception:
            pass
        if not self._previewing_theme:
            # Theme was changed externally (e.g. main window toggle button).
            self._theme_on_open = normalize_theme(theme)

    def _restore_preview_theme(self) -> None:
        """Undo an unsaved theme preview when the dialog is cancelled."""
        old = getattr(self, "_theme_on_open", None)
        if not old:
            return
        try:
            self.about_page.set_current_theme(old)
            if current_theme() != old:
                apply_theme(old)
        except Exception:
            pass

    # ------------------------------------------------------------------
    @property
    def current_plan_name(self) -> str:
        return self.options_page.current_plan_name

    @property
    def clear_scan_cache(self) -> bool:
        return self.m_clearScanCache

    def _on_clear_scan_cache_requested(self) -> None:
        self.m_clearScanCache = True

    def _on_tree_current_changed(
        self, current: Optional[QTreeWidgetItem], _previous: Optional[QTreeWidgetItem]
    ) -> None:
        if current is None:
            return
        index = current.data(0, Qt.ItemDataRole.UserRole)
        try:
            index = int(index)
        except (TypeError, ValueError):
            return
        if 0 <= index < self.stack.count():
            self.stack.setCurrentIndex(index)

    def _select_page(self, index: int) -> None:
        item = self._tree_items.get(index)
        if item is not None:
            self.tree.setCurrentItem(item)
        if 0 <= index < self.stack.count():
            self.stack.setCurrentIndex(index)

    def show_about(self) -> None:
        self._select_page(9)

    def show_illegal_rules_page(self) -> None:
        self._select_page(3)

    def show_blacklist_rule_page(self) -> None:
        self._select_page(6)

    ShowAbout = show_about
    ShowIllegalRulesPage = show_illegal_rules_page
    ShowBlackListRulePage = show_blacklist_rule_page

    # ------------------------------------------------------------------
    # plan populate / collect
    # ------------------------------------------------------------------
    def show_plan(self, plan: PlanConfig) -> None:
        """Populate every page from ``plan``."""
        # scan
        sp = self.scan_page
        sp.scan_interval_edit.setText(str(int(plan.scan_interval)))
        sp.only_scan_title_check.setChecked(bool(plan.only_scan_title))
        sp.scan_page_count_edit.setText(str(int(plan.scan_page_count)))
        sp.brief_log_check.setChecked(bool(plan.brief_log))
        sp.thread_count_edit.setText(str(int(plan.thread_count)))
        sp.auto_save_log_check.setChecked(bool(plan.auto_save_log))
        sp.clawer_interface_check.setChecked(bool(plan.clawer_interface))
        sp.nick_name_interface_check.setChecked(bool(plan.nick_name_interface))
        sp.on_client_interface_changed()
        sp.auto_verify_check.setChecked(bool(plan.auto_verify))
        sp.auto_scan_check.setChecked(bool(plan.auto_scan))

        # operate
        op = self.operate_page
        op.delete_check.setChecked(bool(plan.delete))
        op.ban_id_check.setChecked(bool(plan.ban_id))
        op.on_ban_id_changed()
        op.defriend_check.setChecked(bool(plan.defriend))
        op.on_defriend_changed()
        op.delete_interval_edit.setText(f"{float(plan.delete_interval):g}")
        duration = int(plan.ban_duration)
        combo_index = 0 if duration == 1 else (1 if duration == 3 else 2)
        op.ban_duration_combo.setCurrentIndex(combo_index)
        op.ban_reason_edit.setText(str(plan.ban_reason))
        op.ban_trig_count_edit.setText(str(int(plan.ban_trig_count)))
        op.defriend_trig_count_edit.setText(str(int(plan.defriend_trig_count)))
        op.confirm_check.setChecked(bool(plan.confirm))
        op.window_pro_check.setChecked(bool(plan.window_pro))
        op.play_sound_check.setChecked(bool(plan.play_sound))
        op.show_name_check.setChecked(bool(plan.show_name))
        op.rule_double_click_check.setChecked(bool(plan.rule_double_click))
        op.ban_client_interface_check.setChecked(bool(plan.ban_client_interface))
        op.black_list_enable_check.setChecked(bool(plan.black_list_enable))
        op.black_list_confirm_check.setChecked(bool(plan.black_list_confirm))
        op.black_list_delete_check.setChecked(bool(plan.black_list_delete))
        op.black_list_ban_check.setChecked(bool(plan.black_list_ban))
        op.black_list_recheck_check.setChecked(bool(plan.black_list_recheck))
        op.on_blacklist_enable_changed()

        # advanced
        ac = self.aced_page
        # Programmatic SetCheck does not send BN_CLICKED in MFC, so loading a
        # plan must not trigger the warning popup handler.
        old_block = ac.enhanced_lzl_check.blockSignals(True)
        ac.enhanced_lzl_check.setChecked(bool(plan.aced_enhanced_lzl))
        ac.enhanced_lzl_check.blockSignals(old_block)
        ac.black_check_ban_check.setChecked(bool(plan.aced_black_check_ban))
        ac.info_no_ace_del_check.setChecked(bool(plan.info_no_ace_del))
        ac.hidden_function_check.setChecked(bool(plan.hidden_function))

        # rules / lists
        self.illegal_rules_page.show_list(plan.illegal_rules)
        self.trusted_rules_page.show_list(plan.trusted_rules)
        self.trusted_threads_page.show_list(plan.trusted_threads)
        self.black_list_rules_page.show_list(plan.black_list_rules)

        # tools
        # Loading a plan file must not write the debug flag into the live plan.
        old_block = self.tools_page.debug_check.blockSignals(True)
        self.tools_page.debug_check.setChecked(bool(plan.tools_debug))
        self.tools_page.debug_check.blockSignals(old_block)
        self.tools_page.update_version_label()

    ShowPlan = show_plan

    def apply_plan_in_dlg(self, plan: PlanConfig) -> PlanConfig:
        """Collect widget values into ``plan`` (``ApplyPlanInDlg``)."""
        sp = self.scan_page
        plan.scan_interval = atoi(sp.scan_interval_edit.text())
        plan.only_scan_title = sp.only_scan_title_check.isChecked()
        plan.scan_page_count = atoi(sp.scan_page_count_edit.text())
        plan.brief_log = sp.brief_log_check.isChecked()
        plan.thread_count = atoi(sp.thread_count_edit.text())
        plan.auto_save_log = sp.auto_save_log_check.isChecked()
        plan.clawer_interface = 1 if sp.clawer_interface_check.isChecked() else 0
        plan.nick_name_interface = sp.nick_name_interface_check.isChecked()
        plan.auto_verify = sp.auto_verify_check.isChecked()
        plan.auto_scan = sp.auto_scan_check.isChecked()

        op = self.operate_page
        plan.delete = op.delete_check.isChecked()
        plan.ban_id = op.ban_id_check.isChecked()
        plan.defriend = op.defriend_check.isChecked()
        plan.delete_interval = atof(op.delete_interval_edit.text())
        combo_index = op.ban_duration_combo.currentIndex()
        plan.ban_duration = 1 if combo_index == 0 else (3 if combo_index == 1 else 10)
        plan.ban_reason = op.ban_reason_edit.text()
        plan.ban_trig_count = atoi(op.ban_trig_count_edit.text())
        plan.defriend_trig_count = atoi(op.defriend_trig_count_edit.text())
        plan.confirm = op.confirm_check.isChecked()
        plan.window_pro = op.window_pro_check.isChecked()
        plan.play_sound = op.play_sound_check.isChecked()
        plan.show_name = op.show_name_check.isChecked()
        plan.rule_double_click = op.rule_double_click_check.isChecked()
        plan.ban_client_interface = op.ban_client_interface_check.isChecked()
        plan.black_list_enable = op.black_list_enable_check.isChecked()
        plan.black_list_confirm = op.black_list_confirm_check.isChecked()
        plan.black_list_delete = op.black_list_delete_check.isChecked()
        plan.black_list_ban = op.black_list_ban_check.isChecked()
        plan.black_list_recheck = op.black_list_recheck_check.isChecked()

        ac = self.aced_page
        plan.aced_enhanced_lzl = ac.enhanced_lzl_check.isChecked()
        plan.aced_black_check_ban = ac.black_check_ban_check.isChecked()
        plan.info_no_ace_del = ac.info_no_ace_del_check.isChecked()
        plan.hidden_function = ac.hidden_function_check.isChecked()

        plan.tools_debug = self.tools_page.debug_check.isChecked()

        plan.illegal_rules = list(self.illegal_rules_page.apply_list())
        plan.trusted_rules = list(self.trusted_rules_page.apply_list())
        plan.trusted_threads = set(self.trusted_threads_page.apply_list())
        plan.black_list_rules = list(self.black_list_rules_page.apply_list())

        live_plan = getattr(getattr(self.core, "cfg", None), "plan", None)
        if plan is live_plan and self.m_clearScanCache:
            if not plan.brief_log:
                try:
                    self.core.events.log("<font color=green>清除历史回复</font>")
                except Exception:
                    pass
            cache = getattr(self.core.cfg, "cache", None)
            if cache is not None:
                try:
                    cache.reply.clear()
                except Exception:
                    pass
        return plan

    ApplyPlanInDlg = apply_plan_in_dlg

    def show_plan_in_file(self, path: str) -> PlanConfig:
        tmp = PlanConfig.load(path)
        self.show_plan(tmp)
        return tmp

    ShowPlanInFile = show_plan_in_file

    def save_plan_in_dlg(self, path: str) -> PlanConfig:
        tmp = PlanConfig()
        self.apply_plan_in_dlg(tmp)
        tmp.save(path)
        return tmp

    SavePlanInDlg = save_plan_in_dlg

    # ------------------------------------------------------------------
    # apply / save / close
    # ------------------------------------------------------------------
    def _sync_config_fields(self) -> str:
        cfg = self.core.cfg
        cfg.global_config.auto_update = self.about_page.auto_check_update_check.isChecked()
        cfg.global_config.theme = normalize_theme(self.about_page.current_theme())
        name = self.current_plan_name
        cfg.user_config.plan = name
        return name

    def _apply_core(self, *, emit_saved: bool = False) -> None:
        cfg = self.core.cfg
        name = self._sync_config_fields()
        self._theme_on_open = normalize_theme(cfg.global_config.theme)
        try:
            apply_theme(self._theme_on_open)
        except Exception:
            pass
        self.core.paths.options_dir.mkdir(parents=True, exist_ok=True)
        path = self.core.paths.plan_path(name)
        self.save_plan_in_dlg(str(path))
        self.apply_plan_in_dlg(cfg.plan)
        try:
            cfg.save_global()
            if cfg.has_user():
                cfg.save_user()
                cfg.save_plan()
        except Exception:
            pass
        try:
            self.core.save_all()
        except Exception:
            pass
        try:
            self.settings_applied.emit()
        except Exception:
            pass
        if emit_saved:
            try:
                self.saved.emit()
            except Exception:
                pass

    def on_apply(self) -> None:
        self.apply_button.setEnabled(False)
        self._apply_core(emit_saved=False)
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(self._on_apply_timer)
        timer.start(2000)
        self.m_applyTimer = timer

    def _on_apply_timer(self) -> None:
        self.m_applyTimer = None
        self.apply_button.setEnabled(True)
        self.ok_button.setFocus()

    ApplyChange = on_apply

    def on_ok(self) -> None:
        self._finish_without_prompt = True
        self._apply_core(emit_saved=True)
        self.accept()
        self._emit_closed()

    OnOK = on_ok

    def on_cancel(self) -> None:
        self._finish_without_prompt = True
        self.reject()

    def _emit_closed(self) -> None:
        if not self._closed_emitted:
            self._closed_emitted = True
            self.closed.emit()

    def reject(self) -> None:  # noqa: D401 - Qt override
        self._restore_preview_theme()
        super().reject()
        self._emit_closed()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._finish_without_prompt:
            event.accept()
            self._emit_closed()
            return
        result = ask_yes_no_cancel(self, "保存设置？")
        if result == QMessageBox.StandardButton.Yes:
            event.ignore()
            self.on_ok()
            return
        if result == QMessageBox.StandardButton.Cancel:
            event.ignore()
            return
        # No: close without applying
        self._restore_preview_theme()
        event.accept()
        self._emit_closed()

    # ------------------------------------------------------------------
    def _on_update_info(self, has_update: str, depend_files: Any) -> None:
        main = self.main_window
        if main is None:
            return
        try:
            if hasattr(main, "set_update_info"):
                main.set_update_info(has_update, depend_files)
            self.tools_page.update_version_label()
        except Exception:
            pass
