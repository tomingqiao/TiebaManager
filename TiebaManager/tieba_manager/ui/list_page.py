"""Reusable list pages (port of Helper ListPage.cpp / NormalListPage.cpp)."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import xml_files
from .common import ask_yes_no, browse_open, browse_save, error

LIST_FILE_FILTER = "XML文件 (*.xml)|*.xml|TXT文件 (*.txt)|*.txt|所有文件 (*.*)|*.*||"


class BaseListPage(QWidget):
    """Common behaviour of a CRulePages / CListPage style list editor."""

    changed = Signal()
    clear_scan_cache_requested = Signal()

    def __init__(
        self,
        hint: str = "",
        parent: Optional[QWidget] = None,
        file_type: str = LIST_FILE_FILTER,
    ):
        super().__init__(parent)
        self.file_type = file_type
        self._columns: list[str] = []
        self._column_widths: list[int] = []
        self._suppress_selection = False

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)

        self.static = QLabel(hint, self)
        self.static.setProperty("themeRole", "danger")
        root.addWidget(self.static)

        self.table = QTableWidget(0, 1, self)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setAlternatingRowColors(False)
        self.table.cellDoubleClicked.connect(self._on_double_clicked)
        root.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        self.add_button = QPushButton("添加", self)
        self.add_button.clicked.connect(self.on_add_clicked)
        buttons.addWidget(self.add_button)
        self.delete_button = QPushButton("删除", self)
        self.delete_button.clicked.connect(self.on_delete_clicked)
        buttons.addWidget(self.delete_button)
        self.change_button = QPushButton("修改", self)
        self.change_button.clicked.connect(self.on_change_clicked)
        buttons.addWidget(self.change_button)
        self.export_button = QPushButton("导出", self)
        self.export_button.clicked.connect(self.on_export_clicked)
        buttons.addWidget(self.export_button)
        self.import_button = QPushButton("导入", self)
        self.import_button.clicked.connect(self.on_import_clicked)
        buttons.addWidget(self.import_button)
        self.clear_button = QPushButton("清除", self)
        self.clear_button.clicked.connect(self.on_clear_clicked)
        buttons.addWidget(self.clear_button)
        buttons.addStretch(1)
        root.addLayout(buttons)

        # compatibility aliases for tests / code mirroring C++ control names
        self.m_list = self.table
        self.m_static = self.static
        self.m_addButton = self.add_button
        self.m_deleteButton = self.delete_button
        self.m_changeButton = self.change_button
        self.m_exportButton = self.export_button
        self.m_importButton = self.import_button
        self.m_clearButton = self.clear_button

    # ------------------------------------------------------------------
    # table setup helpers
    # ------------------------------------------------------------------
    def set_columns(self, headers: list[str], widths: Optional[list[int]] = None) -> None:
        self._columns = list(headers)
        self._column_widths = list(widths or [])
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        if widths:
            for col, width in enumerate(widths):
                self.table.setColumnWidth(col, width)
        if len(headers) <= 1:
            self.table.horizontalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(bool(widths) and len(widths) >= len(headers))

    def _ensure_columns(self) -> None:
        if self.table.columnCount() == 0:
            self.table.setColumnCount(1)

    def _insert_empty_row(self, index: int) -> None:
        self._ensure_columns()
        self.table.insertRow(index)
        for col in range(self.table.columnCount()):
            self.table.setItem(index, col, QTableWidgetItem(""))

    def set_item_text(self, row: int, col: int, text: object) -> None:
        item = self.table.item(row, col)
        if item is None:
            item = QTableWidgetItem()
            self.table.setItem(row, col, item)
        item.setText("" if text is None else str(text))

    def item_text(self, row: int, col: int = 0) -> str:
        item = self.table.item(row, col)
        return item.text() if item is not None else ""

    def row_count(self) -> int:
        return self.table.rowCount()

    def current_row(self) -> int:
        row = self.table.currentRow()
        if row < 0:
            rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
            if rows:
                row = rows[0].row()
        if row < 0 or row >= self.table.rowCount():
            return -1
        return row

    # ------------------------------------------------------------------
    # virtual hooks
    # ------------------------------------------------------------------
    def set_item(self, index: int) -> bool:  # pragma: no cover - abstract
        return False

    def on_add(self, index: int) -> None:
        pass

    def on_delete(self, index: int) -> None:
        pass

    # compatibility aliases
    def SetItem(self, index: int) -> bool:  # noqa: N802
        return self.set_item(index)

    # ------------------------------------------------------------------
    # actions (CListPage)
    # ------------------------------------------------------------------
    def on_add_clicked(self) -> None:
        index = self.current_row() + 1
        self._insert_empty_row(index)
        self.on_add(index)
        if self.set_item(index):
            self.set_selected_row(index)
            self.changed.emit()
        else:
            self.on_delete(index)
            self.table.removeRow(index)

    def on_delete_clicked(self) -> None:
        index = self.current_row()
        if index < 0:
            return
        self.table.removeRow(index)
        self.on_delete(index)
        if self.table.rowCount() > 0:
            new_index = index - 1 if index > 0 else 0
            if new_index >= self.table.rowCount():
                new_index = self.table.rowCount() - 1
            self.set_selected_row(new_index)
        self.changed.emit()

    def on_change_clicked(self) -> None:
        index = self.current_row()
        if index < 0:
            return
        if self.set_item(index):
            self.on_add(index)
            self.changed.emit()

    def on_clear_clicked(self) -> None:
        if not ask_yes_no(self, "清除列表？"):
            return
        self.table.setRowCount(0)
        self.on_delete(-1)
        self.changed.emit()

    def _on_double_clicked(self, row: int, _col: int) -> None:
        if row < 0 or row >= self.table.rowCount():
            return
        self.set_selected_row(row)
        self.on_change_clicked()

    # ------------------------------------------------------------------
    # export / import
    # ------------------------------------------------------------------
    def export(self, path: str) -> bool:  # pragma: no cover - virtual
        return False

    def import_path(self, path: str) -> bool:  # pragma: no cover - virtual
        return False

    def on_export_clicked(self) -> None:
        path = browse_save(self, "导出", "", self.file_type)
        if not path:
            return
        if not self.export(path):
            error(self, "保存失败！")

    def on_import_clicked(self) -> None:
        path = browse_open(self, "导入", self.file_type)
        if not path:
            return
        if not self.import_path(path):
            error(self, "读取失败！")
        else:
            self.on_add(-1)
            self.changed.emit()

    # compatibility aliases
    def Export(self, path: str) -> bool:  # noqa: N802
        return self.export(path)

    def Import(self, path: str) -> bool:  # noqa: N802
        return self.import_path(path)

    # ------------------------------------------------------------------
    # selection / searching
    # ------------------------------------------------------------------
    def set_selected_row(self, index: int) -> None:
        if index < 0 or index >= self.table.rowCount():
            return
        self.table.selectRow(index)
        item = self.table.item(index, 0)
        if item is not None:
            self.table.scrollToItem(item)
        self.table.setCurrentCell(index, 0)

    SetSelectedRow = set_selected_row  # type: ignore[assignment]

    def scroll_to_index(self, index: int) -> None:
        if index < 0 or index >= self.table.rowCount():
            return
        item = self.table.item(index, 0)
        if item is not None:
            self.table.scrollToItem(item)

    ScrollToIndex = scroll_to_index  # type: ignore[assignment]

    def find_index_from_str(self, key: str) -> int:
        key_ = (key or "").replace("\xa0", " ")
        for i in range(self.table.rowCount()):
            if self.item_text(i, 0) == key_:
                return i
        return -1

    def find_index_from_second_str(self, key: str) -> int:
        key_ = (key or "").replace("\xa0", " ")
        for i in range(self.table.rowCount()):
            if self.item_text(i, 1) == key_:
                return i
        return -1

    FindIndexFromStr = find_index_from_str  # type: ignore[assignment]
    FindIndexFromSecondStr = find_index_from_second_str  # type: ignore[assignment]


class NormalListPage(BaseListPage):
    """Port of ``CNormalListPage`` (one text item per row)."""

    def __init__(self, input_title: str = "", parent: Optional[QWidget] = None):
        super().__init__("", parent)
        self.input_title = input_title
        self.set_columns([""])
        self.table.horizontalHeader().setVisible(False)

    # prompt used by set_item; replaceable in tests
    def ask_text(self, title: str, initial: str) -> tuple[str, bool]:
        text, ok = QInputDialog.getText(
            self,
            title,
            title,
            QLineEdit.EchoMode.Normal,
            initial,
        )
        return text, ok

    def set_item(self, index: int) -> bool:
        if index < 0 or index >= self.table.rowCount():
            return False
        content = self.item_text(index, 0)
        text, ok = self.ask_text(self.input_title, content)
        if ok and text != "":
            self.set_item_text(index, 0, text)
            return True
        return False

    def export(self, path: str) -> bool:
        values = self.apply_list_vector()
        if not path.lower().endswith(".xml"):
            return xml_files.write_text_list(path, values)
        return xml_files.write_normal_list_file(path, values)

    def import_path(self, path: str) -> bool:
        if not path.lower().endswith(".xml"):
            values = xml_files.read_text_list(path)
            if values is None:
                return False
            self.show_list(values)
            return True
        values = xml_files.read_normal_list_file(path)
        if values is None:
            return False
        self.show_list(values)
        return True

    def show_list(self, values) -> None:
        if isinstance(values, (set, frozenset)):
            values = sorted(str(v) for v in values)
        else:
            values = [str(v) for v in values]
        self.table.setRowCount(0)
        self.table.setRowCount(len(values))
        for i, value in enumerate(values):
            self.set_item_text(i, 0, value)

    def apply_list_vector(self) -> list[str]:
        return [self.item_text(i, 0) for i in range(self.table.rowCount())]

    def apply_list_set(self) -> set[str]:
        return {self.item_text(i, 0) for i in range(self.table.rowCount())}

    ShowList = show_list  # type: ignore[assignment]
    ApplyList = apply_list_vector  # type: ignore[assignment]
