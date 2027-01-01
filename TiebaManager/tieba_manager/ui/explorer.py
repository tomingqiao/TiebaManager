"""Tieba explorer dialog (port of ExplorerDlg.cpp / Explore*Page.cpp / ExplorerLog.cpp).

Three tabs browse threads (主题), posts (帖子) and楼中楼 replies of the current
forum.  Selecting an entry shows its details, loads its images in the shared
image viewer and supports delete / ban / browser / blacklist shortcuts plus
image header and QR-code helpers.
"""

from __future__ import annotations

import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import VERSION
from ..api.tieba import get_error_text
from ..config.schema import PlanConfig
from ..utils import (
    atoi,
    format_yyyymmdd_hhmmss,
    get_portrait_from_string,
)
from .common import app_icon_path, error
from .image_view import ImageViewDialog
from .sound import play_sound

# ---------------------------------------------------------------------------
# Log frame used by both ExplorerLog and the main window log saver.
# ---------------------------------------------------------------------------
LOG_FRAME = (
    '<html><head><meta http-equiv="Content-Type" content="text/html; charset=gbk" />'
    "<title>日志</title>"
    '<style type="text/css">'
    'body {border:1px solid black; overflow:auto; margin:0px; padding:3px; font-family:"宋体",Verdana; font-size:9pt; line-height:9pt} '
    "a:link {text-decoration:none} a:hover {text-decoration:underline} a:visited {text-decoration:none}"
    "</style>"
    "</head><body>"
)


def log_save_filename(start_time: datetime) -> str:
    """C++ ``%d-%02d-%02d %02d：%02d：%02d.html`` (fullwidth colons)."""
    return (
        f"{start_time.year}-{start_time.month:02d}-{start_time.day:02d} "
        f"{start_time.hour:02d}：{start_time.minute:02d}：{start_time.second:02d}.html"
    )


def write_log_html(folder: str | os.PathLike[str], start_time: datetime, body_html: str) -> str:
    """Write a saved log document; returns the written path (or '' on failure)."""
    try:
        directory = Path(folder)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / log_save_filename(start_time)
        path.write_text(LOG_FRAME + (body_html or "") + "</body></html>", encoding="utf-8")
        return str(path)
    except OSError:
        return ""


# ---------------------------------------------------------------------------
# Text builders (verbatim C++ layouts)
# ---------------------------------------------------------------------------
def thread_info_text(thread: Any) -> str:
    return (
        str(getattr(thread, "title", "") or "")
        + "\r\n"
        + str(getattr(thread, "preview", "") or "")
        + "\r\n\r\n作者显示名："
        + str(getattr(thread, "author_show_name", "") or "")
        + "\r\n等级："
        + str(getattr(thread, "author_level", "") or "")
        + "\r\n成长等级："
        + str(getattr(thread, "author_g_level", "") or "")
        + "\r\n\r\n作者名："
        + str(getattr(thread, "author", "") or "")
        + "\r\n头像ID(Portrait)："
        + get_portrait_from_string(getattr(thread, "author_portrait_url", "") or "")
        + "\r\n虚拟形象心情："
        + get_portrait_from_string(getattr(thread, "custom_state", "") or "")
        + "\r\n\r\n时        间："
        + format_yyyymmdd_hhmmss(int(getattr(thread, "timestamp", 0) or 0))
        + "\r\n主题帖ID："
        + str(getattr(thread, "tid", "") or "")
    )


def post_info_text(post: Any) -> str:
    return (
        str(getattr(post, "content", "") or "")
        + "\r\n\r\n作者显示名："
        + str(getattr(post, "author_show_name", "") or "")
        + "\r\n等级："
        + str(getattr(post, "author_level", "") or "")
        + "\r\n成长等级："
        + str(getattr(post, "author_g_level", "") or "")
        + "\r\n楼层："
        + str(getattr(post, "floor", "") or "")
        + "\r\n\r\n作者名："
        + str(getattr(post, "author", "") or "")
        + "\r\n头像ID(Portrait)："
        + get_portrait_from_string(getattr(post, "author_portrait_url", "") or "")
        + "\r\n虚拟形象心情："
        + get_portrait_from_string(getattr(post, "custom_state", "") or "")
        + "\r\nIP："
        + get_portrait_from_string(getattr(post, "ip_address", "") or "")
        + "\r\n\r\n时        间："
        + format_yyyymmdd_hhmmss(int(getattr(post, "timestamp", 0) or 0))
        + "\r\n主题帖ID："
        + str(getattr(post, "tid", "") or "")
    )


def lzl_info_text(lzl: Any) -> str:
    return (
        str(getattr(lzl, "content", "") or "")
        + "\r\n\r\n作者显示名："
        + str(getattr(lzl, "author_show_name", "") or "")
        + "\r\n等级："
        + str(getattr(lzl, "author_level", "") or "")
        + "\r\n成长等级："
        + str(getattr(lzl, "author_g_level", "") or "")
        + "\r\n楼层："
        + str(getattr(lzl, "floor", "") or "")
        + "\r\n\r\n作者名："
        + str(getattr(lzl, "author", "") or "")
        + "\r\n头像ID(Portrait)："
        + get_portrait_from_string(getattr(lzl, "author_portrait_url", "") or "")
        + "\r\nIP："
        + get_portrait_from_string(getattr(lzl, "ip_address", "") or "")
        + "\r\n\r\n时        间："
        + format_yyyymmdd_hhmmss(int(getattr(lzl, "timestamp", 0) or 0))
        + "\r\n主题帖ID："
        + str(getattr(lzl, "tid", "") or "")
    )


# ---------------------------------------------------------------------------
# Page widget
# ---------------------------------------------------------------------------
class ExplorePage(QWidget):
    """Base for the three explorer pages (CExplorePage)."""

    def __init__(
        self,
        explorer: Optional["ExplorerDialog"] = None,
        parent: Optional[QWidget] = None,
        *,
        show_goto: bool = True,
    ):
        super().__init__(parent if parent is not None else explorer)
        self.explorer = explorer
        self.items: list[Any] = []
        self._headers: list[str] = []
        self.page_number: int = 1
        self.total_pages: int = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        self.goto_row = QWidget(self)
        goto_layout = QHBoxLayout(self.goto_row)
        goto_layout.setContentsMargins(0, 0, 0, 0)
        goto_layout.setSpacing(6)
        self.goto_label = QLabel("页数：", self.goto_row)
        self.page_edit = QLineEdit("1", self.goto_row)
        self.page_edit.setFixedWidth(60)
        self.goto_button = QPushButton("转到", self.goto_row)
        self.first_button = QPushButton("第一页", self.goto_row)
        self.first_button.setEnabled(False)
        self.prev_button = QPushButton("上一页", self.goto_row)
        self.prev_button.setEnabled(False)
        self.next_button = QPushButton("下一页", self.goto_row)
        self.next_button.setEnabled(False)
        self.last_button = QPushButton("尾页", self.goto_row)
        self.last_button.setEnabled(False)
        self.total_label = QLabel("总共 ? 页", self.goto_row)
        goto_layout.addWidget(self.goto_label)
        goto_layout.addWidget(self.page_edit)
        goto_layout.addWidget(self.goto_button)
        goto_layout.addWidget(self.first_button)
        goto_layout.addWidget(self.prev_button)
        goto_layout.addWidget(self.next_button)
        goto_layout.addWidget(self.last_button)
        goto_layout.addWidget(self.total_label)
        goto_layout.addStretch(1)
        root.addWidget(self.goto_row)

        self.tid_row = QWidget(self)
        tid_layout = QHBoxLayout(self.tid_row)
        tid_layout.setContentsMargins(0, 0, 0, 0)
        tid_layout.setSpacing(4)
        self.tid_label = QLabel("帖子ID：", self.tid_row)
        self.tid_edit = QLineEdit("", self.tid_row)
        self.tid_edit.setFixedWidth(120)
        self.tid_goto_button = QPushButton("转到", self.tid_row)
        tid_layout.addWidget(self.tid_label)
        tid_layout.addWidget(self.tid_edit)
        tid_layout.addWidget(self.tid_goto_button)
        tid_layout.addStretch(1)
        root.addWidget(self.tid_row)

        self.table = QTableWidget(0, 3, self)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.doubleClicked.connect(self._on_double_clicked)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        root.addWidget(self.table, 1)

        self.goto_row.setVisible(show_goto)
        self.tid_row.setVisible(show_goto)
        self.goto_button.clicked.connect(self.on_goto)
        self.tid_goto_button.clicked.connect(self.on_tid_goto)
        self.first_button.clicked.connect(self.on_first_page)
        self.prev_button.clicked.connect(self.on_prev_page)
        self.next_button.clicked.connect(self.on_next_page)
        self.last_button.clicked.connect(self.on_last_page)

        # C++ aliases
        self.m_static = self.goto_label
        self.m_edit = self.page_edit
        self.m_gotoButton = self.goto_button
        self.m_firstButton = self.first_button
        self.m_prevButton = self.prev_button
        self.m_nextButton = self.next_button
        self.m_lastButton = self.last_button
        self.m_staticTotal = self.total_label
        self.m_staticTID = self.tid_label
        self.m_editTID = self.tid_edit
        self.m_gotoButtonTID = self.tid_goto_button
        self.m_list = self.table

    # ------------------------------------------------------------------
    def set_columns(self, headers: list[str]) -> None:
        self._headers = list(headers)
        self.table.setColumnCount(len(self._headers))
        self.table.setHorizontalHeaderLabels(self._headers)
        header = self.table.horizontalHeader()
        if self._headers:
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            if len(self._headers) > 1:
                header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
            if len(self._headers) > 2:
                header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)

    def set_rows(self, rows: list[list[str]], right_first: bool = True) -> None:
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.setRowCount(0)
        self.table.setRowCount(len(rows))
        for r, values in enumerate(rows):
            for c, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if c == 0 and right_first:
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                elif c == 2:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(r, c, item)
        self.table.setCurrentCell(-1, -1)
        self.table.blockSignals(False)

    def row_count(self) -> int:
        return self.table.rowCount()

    def selected_row(self) -> int:
        rows = self.table.selectionModel().selectedRows()
        if rows:
            return rows[0].row()
        return -1

    def select_row(self, row: int) -> None:
        if 0 <= row < self.table.rowCount():
            self.table.selectRow(row)
            # make sure the selection handler runs even if the table was
            # already showing this row as current
            self.table.setCurrentCell(row, 0)
            self._on_selection_changed()

    def clear_rows(self) -> None:
        self.items = []
        self.set_rows([])

    def set_page_info(self, page: int = 1, total_pages: int = 0) -> None:
        """Update the current page, total page label and navigation buttons."""
        page = max(1, int(page or 1))
        try:
            total = max(0, int(total_pages or 0))
        except (TypeError, ValueError):
            total = 0
        self.page_number = page
        self.total_pages = total
        self.page_edit.setText(str(page))
        self.total_label.setText(f"总共 {total} 页" if total > 0 else "总共 ? 页")
        has_prev = page > 1
        has_next = total > page
        self.first_button.setEnabled(has_prev)
        self.prev_button.setEnabled(has_prev)
        self.next_button.setEnabled(has_next)
        self.last_button.setEnabled(has_next)

    # hooks ------------------------------------------------------------
    def on_goto(self, checked: bool = False) -> None:
        pass

    def on_first_page(self, checked: bool = False) -> None:
        if self.page_number > 1:
            self._request_page(1)

    def on_prev_page(self, checked: bool = False) -> None:
        if self.page_number > 1:
            self._request_page(self.page_number - 1)

    def on_next_page(self, checked: bool = False) -> None:
        page = self.page_number + 1
        if self.total_pages > 0 and page > self.total_pages:
            return
        self._request_page(page)

    def on_last_page(self, checked: bool = False) -> None:
        if self.total_pages <= 0:
            return
        self._request_page(self.total_pages)

    def _request_page(self, page: int) -> None:
        self.page_edit.setText(str(max(1, int(page))))
        self.on_goto()

    def on_tid_goto(self, checked: bool = False) -> None:
        pass

    def _on_double_clicked(self, index: Any) -> None:
        pass

    def _on_selection_changed(self) -> None:
        if self.explorer is not None:
            self.explorer._handle_page_selection(self)

    # aliases
    OnBnClickedButton1 = on_goto
    OnBnClickedButtonTID = on_tid_goto


class ExploreThreadPage(ExplorePage):
    def __init__(self, explorer: "ExplorerDialog", forum_name: str = ""):
        super().__init__(explorer, show_goto=True)
        self.forum_name = forum_name
        self.threads: list[Any] = []
        self.set_columns(["回复", "标题", "作者"])
        self.table.cellDoubleClicked.connect(self._on_cell_double_clicked)

    @property
    def items(self) -> list[Any]:  # type: ignore[override]
        return self.threads

    @items.setter
    def items(self, value: list[Any]) -> None:
        self.threads = list(value)

    def set_threads(self, threads: list[Any], page: int = 1, total_pages: int = 0) -> None:
        self.threads = list(threads)
        rows = [
            [
                str(getattr(t, "reply", "") or ""),
                str(getattr(t, "title", "") or ""),
                str(getattr(t, "author_show_name", "") or ""),
            ]
            for t in self.threads
        ]
        self.set_rows(rows, right_first=True)
        if page >= 1:
            self.set_page_info(page, total_pages)
        self.table.setCurrentCell(-1, -1)
        self.table.clearSelection()

    def on_goto(self, checked: bool = False) -> None:
        page = atoi(self.page_edit.text())
        if page < 1:
            page = 1
        if self.total_pages > 0 and page > self.total_pages:
            page = self.total_pages
        self.page_edit.setText(str(page))
        if self.explorer is not None:
            self.explorer.load_threads(page, async_=True)

    def on_tid_goto(self, checked: bool = False) -> None:
        tid = self.tid_edit.text().strip()
        if self.explorer is not None:
            self.explorer.open_posts(tid)

    def _on_double_clicked(self, index: Any) -> None:
        row = index.row() if hasattr(index, "row") else int(index)
        if 0 <= row < len(self.threads) and self.explorer is not None:
            self.explorer.open_posts(str(getattr(self.threads[row], "tid", "")))

    def _on_cell_double_clicked(self, row: int, _col: int) -> None:
        self._on_double_clicked(row)


class ExplorePostPage(ExplorePage):
    def __init__(self, explorer: "ExplorerDialog", forum_id: str = ""):
        super().__init__(explorer, show_goto=True)
        self.forum_id = forum_id
        self.tid: str = ""
        self.posts: list[Any] = []
        self.set_columns(["楼层", "内容", "作者"])
        self.tid_edit.setText("")

    @property
    def items(self) -> list[Any]:  # type: ignore[override]
        return self.posts

    @items.setter
    def items(self, value: list[Any]) -> None:
        self.posts = list(value)

    def set_posts(self, posts: list[Any], page: int = 1, total_pages: int = 0) -> None:
        self.posts = list(posts)
        rows = [
            [
                str(getattr(p, "floor", "") or ""),
                str(getattr(p, "content", "") or ""),
                str(getattr(p, "author_show_name", "") or ""),
            ]
            for p in self.posts
        ]
        self.set_rows(rows, right_first=True)
        if page >= 1:
            self.set_page_info(page, total_pages)
        self.table.setCurrentCell(-1, -1)
        self.table.clearSelection()

    def on_goto(self, checked: bool = False) -> None:
        if self.tid == "":
            return
        page = atoi(self.page_edit.text())
        if page < 1:
            page = 1
        if self.total_pages > 0 and page > self.total_pages:
            page = self.total_pages
        self.page_edit.setText(str(page))
        if self.explorer is not None:
            self.explorer.load_posts(self.tid, page, async_=True)

    def on_tid_goto(self, checked: bool = False) -> None:
        tid = self.tid_edit.text().strip()
        self.tid = tid
        if tid == "":
            return
        page = atoi(self.page_edit.text())
        if page < 1:
            self.page_edit.setText("1")
            page = 1
        if self.explorer is not None:
            self.explorer.load_posts(tid, page, async_=True)


class ExploreLzlPage(ExplorePage):
    def __init__(self, explorer: "ExplorerDialog"):
        super().__init__(explorer, show_goto=False)
        self.lzls: list[Any] = []
        self.set_columns(["楼层", "内容", "作者"])
        self.goto_row.setVisible(False)
        self.tid_row.setVisible(False)

    @property
    def items(self) -> list[Any]:  # type: ignore[override]
        return self.lzls

    @items.setter
    def items(self, value: list[Any]) -> None:
        self.lzls = list(value)

    def set_lzls(self, lzls: list[Any]) -> None:
        self.lzls = list(lzls)
        rows = [
            [
                str(getattr(l, "floor", "") or ""),
                str(getattr(l, "content", "") or ""),
                str(getattr(l, "author_show_name", "") or ""),
            ]
            for l in self.lzls
        ]
        self.set_rows(rows, right_first=True)
        self.table.setCurrentCell(-1, -1)
        self.table.clearSelection()


class _FetchSignals(QObject):
    threads_done = Signal(int, object, int, str)  # page, threads|None, total_pages, error
    posts_done = Signal(str, int, object, object, int, str)  # tid, page, posts|None, lzls, total_pages, error


# ---------------------------------------------------------------------------
# Explorer dialog
# ---------------------------------------------------------------------------
class ExplorerDialog(QDialog):
    def __init__(
        self,
        parent: Optional[QWidget] = None,
        core: Any = None,
        *,
        api: Any = None,
        image_cache: Any = None,
        forum_name: Optional[str] = None,
        forum_id: Optional[str] = None,
        open_blacklist_callback: Optional[Callable[[str, str], None]] = None,
        open_rule_callback: Optional[Callable[[str], None]] = None,
        on_open_blacklist: Optional[Callable[[str, str], None]] = None,
        on_open_rule: Optional[Callable[[str], None]] = None,
        auto_load: bool = True,
    ):
        super().__init__(parent)
        self.core = core
        self.api = api if api is not None else getattr(core, "api", None)
        self.cfg = getattr(core, "cfg", None)
        self.image_cache = (
            image_cache if image_cache is not None else getattr(core, "image_cache", None)
        )
        operator = getattr(core, "operator", None)
        if forum_name is None:
            forum_name = str(getattr(operator, "_forum_name", "") or "")
        if not forum_name and self.cfg is not None:
            forum_name = str(getattr(self.cfg.user_config, "forum_name", "") or "")
        if forum_id is None:
            forum_id = str(getattr(operator, "_forum_id", "") or "")
        self.forum_name = str(forum_name or "")
        self.forum_id = str(forum_id or "")

        # callback hooks (public attributes, can be replaced after construction)
        self.on_open_blacklist = on_open_blacklist or open_blacklist_callback
        self.on_open_rule = on_open_rule or open_rule_callback

        self.image_view: Optional[ImageViewDialog] = None
        self.last_info_text: str = ""
        self.last_output_text: str = ""
        self.last_opened_url: str = ""
        self._log_html: str = ""
        self._log_start_time = datetime.now()

        self.setModal(False)
        self.setWindowTitle("贴吧浏览器-" + VERSION)
        icon_path = app_icon_path()
        if icon_path is not None:
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(900, 640)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        # top: tabs (keep 2/3 of the height for the main lists)
        self.tabs = QTabWidget(self)
        self.thread_page = ExploreThreadPage(self, self.forum_name)
        self.post_page = ExplorePostPage(self, self.forum_id)
        self.lzl_page = ExploreLzlPage(self)
        self.pages: list[ExplorePage] = [self.thread_page, self.post_page, self.lzl_page]
        self.tabs.addTab(self.thread_page, "主题")
        self.tabs.addTab(self.post_page, "帖子")
        self.tabs.addTab(self.lzl_page, "楼中楼")
        self.tab_widget = self.tabs
        self.m_tab = self.tabs
        root.addWidget(self.tabs, 2)

        # middle: info text + side buttons + isLZ label
        info_row = QHBoxLayout()
        info_row.setSpacing(6)
        # Use a read-only multi-line edit like IDC_EDIT1.
        self.info_edit = QPlainTextEdit(self)
        self.info_edit.setReadOnly(True)
        info_row.addWidget(self.info_edit, 1)

        side = QVBoxLayout()
        side.setSpacing(4)
        self.is_lz_label = QLabel("【 楼 主 】", self)
        self.is_lz_label.setProperty("themeRole", "accent")
        self.is_lz_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.is_lz_label.setVisible(False)
        side.addWidget(self.is_lz_label)
        self.delete_button = QPushButton("删除", self)
        self.ban_button = QPushButton("封禁", self)
        self.browser_button = QPushButton("浏览器", self)
        self.blacklist_button = QPushButton("打开黑名单", self)
        for b in (self.delete_button, self.ban_button, self.browser_button, self.blacklist_button):
            side.addWidget(b)
        side.addStretch(1)
        info_row.addLayout(side)
        root.addLayout(info_row, 1)

        # C++ member aliases
        self.m_edit = self.info_edit
        self.m_isLZ = self.is_lz_label
        self.m_deleteButton = self.delete_button
        self.m_banButton = self.ban_button
        self.m_explorerButton = self.browser_button
        self.m_addBlButton = self.blacklist_button
        self.m_exploreThreadPage = self.thread_page
        self.m_explorePostPage = self.post_page
        self.m_exploreLzlPage = self.lzl_page

        # signals
        self._signals = _FetchSignals(self)
        self._signals.threads_done.connect(self._on_threads_done)
        self._signals.posts_done.connect(self._on_posts_done)
        self.delete_button.clicked.connect(self.on_delete)
        self.ban_button.clicked.connect(self.on_ban)
        self.browser_button.clicked.connect(self.on_browser)
        self.blacklist_button.clicked.connect(self.on_add_blacklist)

        if auto_load and self.forum_name and self.api is not None:
            self.load_threads(1, async_=True)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    @property
    def plan(self) -> PlanConfig:
        if self.cfg is not None:
            return self.cfg.plan
        return PlanConfig()

    @property
    def cache(self) -> Any:
        return getattr(self.cfg, "cache", None) if self.cfg is not None else None

    def current_tab_index(self) -> int:
        return int(self.tabs.currentIndex())

    def current_page(self) -> ExplorePage:
        return self.pages[max(0, min(self.current_tab_index(), len(self.pages) - 1))]

    def selected_row(self) -> int:
        return self.current_page().selected_row()

    def _obj_at(self, tab_index: int, row: int) -> Any:
        if not (0 <= tab_index < len(self.pages)):
            return None
        items = self.pages[tab_index].items
        if 0 <= row < len(items):
            return items[row]
        return None

    def _current_obj(self) -> Any:
        tab = self.current_tab_index()
        return self._obj_at(tab, self.selected_row())

    def _endpoint(self) -> Any:
        core = self.core
        if core is not None and hasattr(core, "forum_endpoint"):
            try:
                endpoint = core.forum_endpoint()
                if endpoint:
                    return endpoint
            except Exception:
                pass
        operator = getattr(core, "operator", None)
        fid = getattr(operator, "_forum_id", "") if operator is not None else ""
        if fid:
            return fid
        if self.forum_id:
            return self.forum_id
        return self.forum_name

    def _set_info(self, text: str) -> None:
        self.last_info_text = text
        self.info_edit.setPlainText(text)

    # ------------------------------------------------------------------
    # fetching (sync + background thread)
    # ------------------------------------------------------------------
    def _fetch_threads(self, page: int) -> tuple[Optional[list[Any]], int, str]:
        api = self.api
        if api is None:
            return None, 0, "无网络接口"
        try:
            res = api.get_threads(self.forum_name, page, rn=50)
        except Exception as exc:
            return None, 0, str(exc)
        if res is None:
            return None, 0, str(getattr(api, "last_error", "") or "获取主题列表失败")
        try:
            threads = list(getattr(res, "threads", []) or [])
        except Exception:
            threads = []
        try:
            total_pages = int(getattr(res, "total_page", 0) or 0)
        except (TypeError, ValueError):
            total_pages = 0
        return threads, total_pages, ""

    def _fetch_posts(self, tid: str, page: int) -> tuple[Optional[list[Any]], list[Any], int, str]:
        api = self.api
        if api is None:
            return None, [], 0, "无网络接口"
        try:
            res = api.get_posts(tid, page, rn=30, comment_rn=5)
        except Exception as exc:
            return None, [], 0, str(exc)
        if res is None:
            return None, [], 0, str(getattr(api, "last_error", "") or "获取帖子失败")
        posts = list(getattr(res, "posts", []) or [])
        lzls = list(getattr(res, "lzls", []) or [])
        err = str(getattr(res, "error", "") or "")
        if err and not posts and not lzls:
            return None, [], 0, err
        try:
            total_pages = int(getattr(res, "page_count", 0) or 0)
        except (TypeError, ValueError):
            total_pages = 0
        if total_pages < 1:
            total_pages = 1
        return posts, lzls, total_pages, ""

    def load_threads(self, page: int = 1, *, async_: bool = True) -> None:
        page = max(1, int(page))
        if not self.forum_name or self.api is None:
            return
        self.thread_page.goto_button.setEnabled(False)
        self.thread_page.first_button.setEnabled(False)
        self.thread_page.prev_button.setEnabled(False)
        self.thread_page.next_button.setEnabled(False)
        self.thread_page.last_button.setEnabled(False)
        if not async_:
            threads, total_pages, err = self._fetch_threads(page)
            self._on_threads_done(page, threads, total_pages, err)
            return

        def worker() -> None:
            threads, total_pages, err = self._fetch_threads(page)
            try:
                self._signals.threads_done.emit(page, threads, total_pages, err)
            except RuntimeError:
                pass

        threading.Thread(target=worker, name="tbm-explorer-threads", daemon=True).start()

    def load_threads_sync(self, page: int = 1) -> None:
        self.load_threads(page, async_=False)

    def _on_threads_done(self, page: int, threads: Any, total_pages: int, err: str) -> None:
        try:
            self.thread_page.goto_button.setEnabled(True)
        except RuntimeError:
            return
        if err:
            self.thread_page.set_page_info(self.thread_page.page_number, self.thread_page.total_pages)
            error(self, err)
            return
        self._apply_threads(page, list(threads or []), total_pages)

    def _apply_threads(self, page: int, threads: list[Any], total_pages: int = 0) -> None:
        self.thread_page.set_threads(threads, page, total_pages)
        self._set_info("")
        self.is_lz_label.setVisible(False)

    def open_posts(self, tid: str) -> None:
        tid = str(tid or "").strip()
        self.post_page.tid = tid
        self.post_page.tid_edit.setText(tid)
        self.post_page.page_edit.setText("1")
        self.tabs.setCurrentIndex(1)
        if tid == "":
            return
        self.load_posts(tid, 1, async_=True)

    def load_posts(self, tid: str, page: int = 1, *, async_: bool = True) -> None:
        tid = str(tid or "").strip()
        if tid == "":
            return
        page = max(1, int(page))
        if self.api is None:
            return
        self.post_page.tid = tid
        self.post_page.goto_button.setEnabled(False)
        self.post_page.tid_goto_button.setEnabled(False)
        self.post_page.first_button.setEnabled(False)
        self.post_page.prev_button.setEnabled(False)
        self.post_page.next_button.setEnabled(False)
        self.post_page.last_button.setEnabled(False)
        if not async_:
            posts, lzls, total_pages, err = self._fetch_posts(tid, page)
            self._on_posts_done(tid, page, posts, lzls, total_pages, err)
            return

        def worker() -> None:
            posts, lzls, total_pages, err = self._fetch_posts(tid, page)
            try:
                self._signals.posts_done.emit(tid, page, posts, lzls, total_pages, err)
            except RuntimeError:
                pass

        threading.Thread(target=worker, name="tbm-explorer-posts", daemon=True).start()

    def load_posts_sync(self, tid: str, page: int = 1) -> None:
        self.load_posts(tid, page, async_=False)

    def _on_posts_done(
        self,
        tid: str,
        page: int,
        posts: Any,
        lzls: Any,
        total_pages: int,
        err: str,
    ) -> None:
        try:
            self.post_page.goto_button.setEnabled(True)
            self.post_page.tid_goto_button.setEnabled(True)
        except RuntimeError:
            return
        if err:
            self.post_page.set_page_info(self.post_page.page_number, self.post_page.total_pages)
            error(self, err)
            return
        self._apply_posts(tid, page, list(posts or []), list(lzls or []), total_pages)

    def _apply_posts(
        self,
        tid: str,
        page: int,
        posts: list[Any],
        lzls: list[Any],
        total_pages: int = 0,
    ) -> None:
        self.post_page.tid = tid
        self.post_page.set_posts(posts, page, total_pages)
        self.post_page.tid_edit.setText(tid)
        self.lzl_page.set_lzls(lzls)
        self._set_info("")
        self.is_lz_label.setVisible(False)

    # ------------------------------------------------------------------
    # selection
    # ------------------------------------------------------------------
    def _handle_page_selection(self, page: ExplorePage) -> None:
        if page not in self.pages:
            return
        row = page.selected_row()
        if row < 0:
            return
        tab_index = self.pages.index(page)
        # Ignore stale selections from a tab that is not the visible one?  The
        # C++ pages all update the common info edit; however the active tab's
        # content is what the user sees.  If another page was populated and
        # auto-selected by Qt, only accept the current tab once the user has
        # touched it.  Selections triggered by user interaction always come
        # from the visible tab.
        obj = self._obj_at(tab_index, row)
        if obj is None:
            return
        if tab_index == 0:
            tid = str(getattr(obj, "tid", "") or "")
            self.thread_page.tid_edit.setText(tid)
            text = thread_info_text(obj)
        elif tab_index == 1:
            text = post_info_text(obj)
        else:
            text = lzl_info_text(obj)
        self._set_info(text)
        self.is_lz_label.setVisible(bool(getattr(obj, "is_tid_author", False)))
        try:
            urls = list(obj.get_image_urls())
        except Exception:
            urls = []
        self._view_images(urls)

    def _view_images(self, urls: list[str]) -> None:
        if self.image_view is None:
            self.image_view = ImageViewDialog(self, image_cache=self.image_cache)
        self.image_view.set_images(urls)
        if self.isVisible():
            self.image_view.show()

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------
    def on_delete(self, checked: bool = False) -> None:
        tab = self.current_tab_index()
        row = self.selected_row()
        obj = self._obj_at(tab, row)
        api = self.api
        if obj is None or api is None:
            return
        endpoint = self._endpoint()
        try:
            if tab == 0:
                code = api.del_thread(endpoint, str(obj.tid))
            elif tab == 1:
                tid = self.post_page.tid or str(getattr(obj, "tid", ""))
                code = api.del_post(endpoint, tid, str(obj.pid))
            else:
                tid = self.post_page.tid or str(getattr(obj, "tid", ""))
                code = api.del_lzl(endpoint, tid, str(obj.cid))
        except Exception as exc:
            code = str(exc)
        code_str = "" if code is None else str(code)
        if code_str != "0":
            error(self, f"删除失败，错误代码{code_str}({get_error_text(code_str)})")
            return
        if tab == 0:
            cache = self.cache
            if cache is not None:
                try:
                    cache.deleted_tid.add(int(obj.tid))
                except (TypeError, ValueError, AttributeError):
                    pass
        if bool(getattr(self.plan, "play_sound", True)):
            try:
                play_sound("删贴.wav")
            except Exception:
                pass

    def on_ban(self, checked: bool = False) -> None:
        tab = self.current_tab_index()
        row = self.selected_row()
        obj = self._obj_at(tab, row)
        api = self.api
        if obj is None or api is None:
            return
        author = str(getattr(obj, "author", "") or "")
        portrait = get_portrait_from_string(getattr(obj, "author_portrait_url", "") or "")
        plan = self.plan
        try:
            code = api.block(
                self._endpoint(),
                author,
                day=int(getattr(plan, "ban_duration", 1) or 1),
                reason=str(getattr(plan, "ban_reason", "") or ""),
                portrait=portrait,
            )
        except Exception as exc:
            code = str(exc)
        code_str = "" if code is None else str(code)
        if code_str != "0":
            error(self, f"封禁失败，错误代码{code_str}({get_error_text(code_str)})")
            return
        if bool(getattr(plan, "play_sound", True)):
            try:
                play_sound("封号.wav")
            except Exception:
                pass

    def on_browser(self, checked: bool = False) -> None:
        tab = self.current_tab_index()
        if tab == 0:
            row = self.thread_page.selected_row()
            obj = self._obj_at(0, row)
            if obj is None:
                return
            url = "https://tieba.baidu.com/p/" + str(obj.tid)
        else:
            tid = self.post_page.tid or str(getattr(self._obj_at(1, self.post_page.selected_row()), "tid", "") or "")
            if not tid:
                row = self.thread_page.selected_row()
                thread = self._obj_at(0, row)
                if thread is not None:
                    tid = str(getattr(thread, "tid", "") or "")
            if not tid:
                return
            page = self.thread_page.page_edit.text().strip() or "1"
            url = f"https://tieba.baidu.com/p/{tid}?pn={page}"
        self.last_opened_url = url
        QDesktopServices.openUrl(QUrl(url))

    def on_add_blacklist(self, checked: bool = False) -> None:
        tab = self.current_tab_index()
        row = self.selected_row()
        obj = self._obj_at(tab, row)
        if obj is None:
            return
        nick_name = str(getattr(obj, "author_show_name", "") or "")
        portrait = get_portrait_from_string(getattr(obj, "author_portrait_url", "") or "")
        cb = self.on_open_blacklist
        if callable(cb):
            try:
                cb(nick_name, portrait)
            except Exception:
                pass

    # C++ button handler names
    OnBnClickedButton1 = on_delete
    OnBnClickedButton2 = on_ban
    OnBnClickedButton3 = on_browser
    OnBnClickedButtonAddBl = on_add_blacklist
    ViewImages = _view_images

    # ------------------------------------------------------------------
    # log (kept as a lightweight API; the log pane was removed from the UI)
    # ------------------------------------------------------------------
    def log(self, content: str) -> str:
        now = datetime.now()
        line = f"{now.hour:02d}:{now.minute:02d}:{now.second:02d} {content}<br />"
        self._log_html += line
        return line

    Log = log

    def clear_log(self) -> None:
        self._log_html = ""
        self._log_start_time = datetime.now()

    Clear = clear_log

    def save_log(self, folder: str | os.PathLike[str]) -> str:
        return write_log_html(folder, self._log_start_time, self._log_html)

    Save = save_log
