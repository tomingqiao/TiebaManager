"""Rule / blacklist list dialogs and pages.

Python port of ``InputRuleDlg.cpp``, ``InputIllegalRuleDlg.cpp``,
``RulesPage.cpp``, ``IllegalRulesPage.cpp`` and ``BlackListRulesPage.cpp``.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from ..core import rules as rule_core
from ..core.rules import (
    CONDITION_TYPES,
    ConditionParam,
    IllegalRule,
    Rule,
)
from ..models import UserInfo
from . import xml_files
from .common import XML_OPEN_FILTER, ask_yes_no, browse_open, browse_save, error, info, warn
from .list_page import LIST_FILE_FILTER, BaseListPage, NormalListPage
from .user_info_dialog import UserInfoInputDialog

BLACKLIST_FILE_FILTER = "XML文件 (*.xml)|*.xml|所有文件 (*.*)|*.*||"

DELETE_IF_LZ_WARNING = (
    "勾选后，如果违规的用户是楼主\n\r"
    "则同时删除整个主题帖\n\r"
    "可以在设置中关闭本提醒\n\r\n\r"
    "是否开启？"
)


# ==========================================================================
# Condition chooser
# ==========================================================================
class ConditionTypeDialog(QDialog):
    """Small stand-in for C++ ``CComboDlg`` (title ``条件类型：``)."""

    def __init__(
        self,
        conditions: list[str],
        parent: Optional[QWidget] = None,
        title: str = "条件类型：",
        index: int = 0,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self._conditions = list(conditions)
        root = QVBoxLayout(self)
        from PySide6.QtWidgets import QListWidget

        self.list = QListWidget(self)
        self.list.addItems(self._conditions)
        if 0 <= index < self.list.count():
            self.list.setCurrentRow(index)
        root.addWidget(self.list)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.ok_button = QPushButton("确定", self)
        self.ok_button.setDefault(True)
        self.ok_button.clicked.connect(self._on_ok)
        buttons.addWidget(self.ok_button)
        self.cancel_button = QPushButton("取消", self)
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)
        root.addLayout(buttons)
        self.list.itemDoubleClicked.connect(lambda _item: self._on_ok())

    def _on_ok(self) -> None:
        if self.list.currentRow() >= 0:
            self.accept()

    def selected_condition(self) -> Optional[str]:
        row = self.list.currentRow()
        if 0 <= row < len(self._conditions):
            return self._conditions[row]
        return None


# ==========================================================================
# Input rule dialog (CRule / CIllegalRule)
# ==========================================================================
class InputRuleDialog(QDialog):
    """Port of ``CInputRuleDlg<RuleType>`` / ``CInputIllegalRuleDlg``."""

    changed = Signal()

    def __init__(
        self,
        rule: Rule,
        parent: Optional[QWidget] = None,
        plan: Any = None,
        image_cache: Any = None,
        base_dirs: Optional[list[str]] = None,
        is_illegal: Optional[bool] = None,
    ):
        super().__init__(parent)
        if is_illegal is None:
            is_illegal = isinstance(rule, IllegalRule)
        self.is_illegal = bool(is_illegal)
        self.rule = rule
        self.rule_copy: Rule = rule.clone()
        self.plan = plan
        self.image_cache = image_cache
        self.base_dirs = list(base_dirs) if base_dirs else None
        self._conditions: list[Optional[ConditionParam]] = []
        self.last_balloon = ""
        self.balloon_history: list[str] = []
        self.submitted = False

        self.setWindowTitle("编辑规则")
        self.setModal(True)
        self.resize(560, 420)

        root = QVBoxLayout(self)

        # --- rule name row at the top ---
        name_row = QHBoxLayout()
        self.name_label = QLabel("规则名：", self)
        self.name_edit = QLineEdit(self)
        name_row.addWidget(self.name_label)
        name_row.addWidget(self.name_edit, 1)
        root.addLayout(name_row)

        # --- conditions list ---
        self.table = QTableWidget(0, 1, self)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.cellDoubleClicked.connect(self._on_double_clicked)
        root.addWidget(self.table, 1)

        # --- list buttons ---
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

        # --- hint ---
        self.static = QLabel("当所有条件成立时才匹配规则", self)

        # --- illegal-rule checkboxes ---
        self.delete_if_lz_check: Optional[QCheckBox] = None
        self.force_confirm_check: Optional[QCheckBox] = None
        if self.is_illegal:
            self.delete_if_lz_check = QCheckBox("如为主题帖作者,删除主题帖", self)
            self.delete_if_lz_check.clicked.connect(self.on_delete_if_lz_clicked)
            root.addWidget(self.delete_if_lz_check)
            self.force_confirm_check = QCheckBox("操作前确认", self)
            root.addWidget(self.force_confirm_check)

        root.addWidget(self.static)

        # --- OK / Cancel ---
        ok_row = QHBoxLayout()
        ok_row.addStretch(1)
        self.ok_button = QPushButton("确定", self)
        self.ok_button.setDefault(True)
        self.ok_button.clicked.connect(self.on_ok)
        ok_row.addWidget(self.ok_button)
        self.cancel_button = QPushButton("取消", self)
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self.reject)
        ok_row.addWidget(self.cancel_button)
        root.addLayout(ok_row)

        # compatibility aliases mirroring C++ / BaseListPage names
        self.m_list = self.table
        self.m_addButton = self.add_button
        self.m_deleteButton = self.delete_button
        self.m_changeButton = self.change_button
        self.m_exportButton = self.export_button
        self.m_importButton = self.import_button
        self.m_clearButton = self.clear_button
        self.m_static = self.static
        self.m_ruleNameEdit = self.name_edit
        self.m_okButton = self.ok_button
        self.m_cancelButton = self.cancel_button

        self.show_list(self.rule_copy)

        # focus the name edit only after list is populated (mirrors dialog init)
        self.name_edit.setFocus()

    # ------------------------------------------------------------------
    # small list-page helpers (mirrors BaseListPage subset)
    # ------------------------------------------------------------------
    def _insert_empty_row(self, index: int) -> None:
        self.table.insertRow(index)
        self.table.setItem(index, 0, QTableWidgetItem(""))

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
            selected = (
                self.table.selectionModel().selectedRows()
                if self.table.selectionModel() is not None
                else []
            )
            if selected:
                row = selected[0].row()
        if row < 0 or row >= self.table.rowCount():
            return -1
        return row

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
    # helpers / state
    # ------------------------------------------------------------------
    def _current_plan(self) -> Any:
        return self.plan

    def _sync_name_from_edit(self) -> None:
        self.rule_copy.name = self.name_edit.text()

    def _sync_copy_from_ui(self) -> None:
        self._sync_name_from_edit()
        self.rule_copy.conditions = [c for c in self._conditions if c is not None]
        if self.is_illegal:
            if self.force_confirm_check is not None:
                self.rule_copy.force_to_confirm = self.force_confirm_check.isChecked()
            if self.delete_if_lz_check is not None:
                self.rule_copy.delete_if_is_lz = self.delete_if_lz_check.isChecked()

    def _refresh_table(self) -> None:
        self.table.setRowCount(len(self._conditions))
        for i, cond in enumerate(self._conditions):
            self.set_item_text(i, 0, cond.describe() if cond is not None else "")

    def _balloon(self, widget: QWidget, text: str) -> None:
        self.last_balloon = text
        self.balloon_history.append(text)
        widget.setToolTip(text)
        try:
            if widget.isVisible():
                QToolTip.showText(
                    widget.mapToGlobal(widget.rect().bottomLeft()), text, widget
                )
        except Exception:
            pass

    # ------------------------------------------------------------------
    # list editing hooks
    # ------------------------------------------------------------------
    def show_list(self, rule_or_conditions) -> None:
        if isinstance(rule_or_conditions, Rule):
            self.rule_copy = rule_or_conditions.clone()
            self.name_edit.setText(self.rule_copy.name)
            self._conditions = list(self.rule_copy.conditions)
            if self.is_illegal:
                if self.force_confirm_check is not None:
                    self.force_confirm_check.setChecked(
                        bool(getattr(self.rule_copy, "force_to_confirm", False))
                    )
                if self.delete_if_lz_check is not None:
                    self.delete_if_lz_check.setChecked(
                        bool(getattr(self.rule_copy, "delete_if_is_lz", False))
                    )
        else:
            self._conditions = list(rule_or_conditions)
        self._refresh_table()

    ShowList = show_list  # type: ignore[assignment]

    def on_add(self, index: int) -> None:
        if index >= 0 and len(self._conditions) != self.table.rowCount():
            self._conditions.insert(index, None)

    def on_delete(self, index: int) -> None:
        if index >= 0:
            if 0 <= index < len(self._conditions):
                del self._conditions[index]
        else:
            self._conditions.clear()

    def choose_condition_type(self) -> Optional[str]:
        conditions = list(CONDITION_TYPES.keys())
        dlg = ConditionTypeDialog(conditions, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            return dlg.selected_condition()
        return None

    def create_condition_dialog(
        self,
        condition_name: str,
        param: Optional[ConditionParam],
    ) -> Optional[QDialog]:
        from .condition_dialogs import create_condition_dialog

        return create_condition_dialog(
            condition_name,
            param,
            self,
            base_dirs=self.base_dirs,
            image_cache=self.image_cache,
        )

    def set_item(self, index: int) -> bool:
        if index < 0 or index >= len(self._conditions):
            return False
        param = self._conditions[index]
        if param is None:
            condition_name = self.choose_condition_type()
            if not condition_name:
                return False
        else:
            condition_name = getattr(param, "name", "")
            if condition_name not in CONDITION_TYPES:
                # Unknown condition (C++ GetConditionGUIIndex == -1)
                return False

        dlg = self.create_condition_dialog(condition_name, param)
        if dlg is None:
            return False
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False
        new_param = getattr(dlg, "param", None)
        if new_param is None:
            return False
        self._conditions[index] = new_param
        self.set_item_text(index, 0, new_param.describe())
        if self.is_illegal:
            # CInputIllegalRuleDlg::SetItem resets the trigger counter
            self.rule_copy.trig_count = 0
        return True

    SetItem = set_item  # type: ignore[assignment]

    # ------------------------------------------------------------------
    # export / import
    # ------------------------------------------------------------------
    def export(self, path: str) -> bool:
        if not str(path).lower().endswith(".xml"):
            return False
        self._sync_copy_from_ui()
        return xml_files.write_rule_file(path, self.rule_copy)

    def import_path(self, path: str) -> bool:
        if not str(path).lower().endswith(".xml"):
            return False
        rule_cls = IllegalRule if self.is_illegal else Rule
        loaded = xml_files.read_rule_file(path, rule_cls)
        if loaded is None:
            return False
        self.show_list(loaded)
        return True

    Export = export  # type: ignore[assignment]
    Import = import_path  # type: ignore[assignment]

    def on_export_clicked(self) -> None:
        path = browse_save(self, "导出", "", XML_OPEN_FILTER)
        if not path:
            return
        if not self.export(path):
            error(self, "保存失败！")

    def on_import_clicked(self) -> None:
        path = browse_open(self, "导入", XML_OPEN_FILTER)
        if not path:
            return
        if not self.import_path(path):
            error(self, "读取失败！")

    # ------------------------------------------------------------------
    # illegal rule hooks
    # ------------------------------------------------------------------
    def _confirm_delete_if_lz(self) -> bool:
        return ask_yes_no(self, DELETE_IF_LZ_WARNING)

    def on_delete_if_lz_clicked(self, checked: Optional[bool] = None) -> None:
        if self.delete_if_lz_check is None:
            return
        if not self.delete_if_lz_check.isChecked():
            return
        plan = self._current_plan()
        if plan is not None and getattr(plan, "info_no_ace_del", False):
            return
        if not self._confirm_delete_if_lz():
            self.delete_if_lz_check.setChecked(False)

    # ------------------------------------------------------------------
    # OK / Cancel
    # ------------------------------------------------------------------
    def _commit(self) -> None:
        self.rule_copy.name = self.name_edit.text()
        conditions = [c for c in self._conditions if c is not None]
        self.rule_copy.conditions = list(conditions)
        self.rule.name = self.rule_copy.name
        self.rule.conditions = list(conditions)
        if isinstance(self.rule, IllegalRule) and isinstance(self.rule_copy, IllegalRule):
            self.rule.force_to_confirm = bool(self.rule_copy.force_to_confirm)
            self.rule.delete_if_is_lz = bool(self.rule_copy.delete_if_is_lz)
            self.rule.trig_count = int(self.rule_copy.trig_count)

    def on_ok(self) -> None:
        if self.is_illegal:
            if self.force_confirm_check is not None:
                self.rule_copy.force_to_confirm = self.force_confirm_check.isChecked()
            if self.delete_if_lz_check is not None:
                self.rule_copy.delete_if_is_lz = self.delete_if_lz_check.isChecked()

        if not self._conditions or any(c is None for c in self._conditions):
            warn(self, "请添加至少一条规则")
            return
        if self.name_edit.text() == "":
            self._balloon(self.name_edit, "规则名不可为空")
            return

        self._commit()
        self.submitted = True
        self.accept()

    OnOK = on_ok  # type: ignore[assignment]

    def done(self, result: int) -> None:  # noqa: D401
        super().done(result)


# Backwards/compat aliases
InputIllegalRuleDialog = InputRuleDialog


# ==========================================================================
# Rules page (CRulesPage<RuleType>)
# ==========================================================================
class RulesPage(BaseListPage):
    """Port of ``CRulesPage<RuleType>`` (used for trusted & illegal rules)."""

    clear_scan_cache_requested = Signal()

    def __init__(
        self,
        rule_cls: type = Rule,
        hint: str = "",
        parent: Optional[QWidget] = None,
        plan_getter: Optional[Callable[[], Any]] = None,
        image_cache: Any = None,
        base_dirs: Optional[list[str]] = None,
        dialog_factory: Optional[Callable[["RulesPage", Rule], Any]] = None,
    ):
        super().__init__(hint, parent, LIST_FILE_FILTER)
        self.rule_cls = rule_cls
        self.rules: list[Rule] = []
        self.m_rules = self.rules  # alias mirrors C++
        self.plan = None
        self.plan_getter = plan_getter
        self.image_cache = image_cache
        self.base_dirs = base_dirs
        self.dialog_factory = dialog_factory
        self._subwin_lock = False
        self.set_columns([""])
        self.table.horizontalHeader().setVisible(False)

    # ------------------------------------------------------------------
    def _current_plan(self) -> Any:
        if self.plan is not None:
            return self.plan
        if callable(self.plan_getter):
            try:
                return self.plan_getter()
            except Exception:
                return None
        return None

    def _get_image_cache(self) -> Any:
        if self.image_cache is not None:
            return self.image_cache
        plan_getter = self.plan_getter
        core = getattr(plan_getter, "__self__", None)
        return getattr(core, "image_cache", None) if core is not None else None

    def create_rule_dialog(self, rule: Rule) -> InputRuleDialog:
        if self.dialog_factory is not None:
            return self.dialog_factory(self, rule)
        return InputRuleDialog(
            rule,
            self,
            plan=self._current_plan(),
            image_cache=self._get_image_cache(),
            base_dirs=self.base_dirs,
            is_illegal=(self.rule_cls is IllegalRule or issubclass(self.rule_cls, IllegalRule)),
        )

    # ------------------------------------------------------------------
    # C++ hooks
    # ------------------------------------------------------------------
    def set_item(self, index: int) -> bool:
        if index < 0 or index >= len(self.rules):
            return False
        if self.rule_cls is IllegalRule or issubclass(self.rule_cls, IllegalRule):
            if self._subwin_lock:
                return False
            self._subwin_lock = True
        try:
            dlg = self.create_rule_dialog(self.rules[index])
            result = dlg.exec()
            if result == QDialog.DialogCode.Accepted:
                self.set_item_text(index, 0, self.rules[index].name)
                self.on_update_rule(index)
                if self.rule_cls is IllegalRule or issubclass(self.rule_cls, IllegalRule):
                    self.clear_scan_cache_requested.emit()
                return True
            return False
        finally:
            if self.rule_cls is IllegalRule or issubclass(self.rule_cls, IllegalRule):
                self._subwin_lock = False

    SetItem = set_item  # type: ignore[assignment]

    def on_add(self, index: int) -> None:
        if index >= 0 and len(self.rules) != self.table.rowCount():
            self.rules.insert(index, self.rule_cls())

    def on_delete(self, index: int) -> None:
        if index >= 0:
            if 0 <= index < len(self.rules):
                del self.rules[index]
        else:
            self.rules.clear()

    def on_update_rule(self, index: int) -> None:
        """C++ virtual ``OnUpdateRule``; base class needs no extra columns."""

    OnUpdateRule = on_update_rule  # type: ignore[assignment]

    # ------------------------------------------------------------------
    # data
    # ------------------------------------------------------------------
    def show_list(self, values) -> None:
        self.rules[:] = list(values)
        self.table.setRowCount(len(self.rules))
        for i, rule in enumerate(self.rules):
            self.set_item_text(i, 0, getattr(rule, "name", ""))
            self.on_update_rule(i)

    ShowList = show_list  # type: ignore[assignment]

    def apply_list(self) -> list:
        return list(self.rules)

    ApplyList = apply_list  # type: ignore[assignment]

    # ------------------------------------------------------------------
    # export / import
    # ------------------------------------------------------------------
    def export(self, path: str) -> bool:
        if not str(path).lower().endswith(".xml"):
            # plain text: one rule name per line
            return xml_files.write_text_list(path, [r.name for r in self.rules])
        return xml_files.write_rule_list_file(path, self.rules)

    def import_path(self, path: str) -> bool:
        if not str(path).lower().endswith(".xml"):
            values = xml_files.read_text_list(path)
            if values is None:
                return False
            self.show_list([self.rule_cls(name=line) for line in values])
            if self.rule_cls is IllegalRule or issubclass(self.rule_cls, IllegalRule):
                self.clear_scan_cache_requested.emit()
            return True
        rules = xml_files.read_rule_list_file(path, self.rule_cls)
        if rules is None:
            return False
        self.show_list(rules)
        if self.rule_cls is IllegalRule or issubclass(self.rule_cls, IllegalRule):
            self.clear_scan_cache_requested.emit()
        return True

    Export = export  # type: ignore[assignment]
    Import = import_path  # type: ignore[assignment]


class IllegalRulesPage(RulesPage):
    """Port of ``CIllegalRulesPage``."""

    HINT = "匹配的帖子为违规帖"

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        plan_getter: Optional[Callable[[], Any]] = None,
        image_cache: Any = None,
        base_dirs: Optional[list[str]] = None,
        dialog_factory: Optional[Callable[["RulesPage", Rule], Any]] = None,
    ):
        super().__init__(
            rule_cls=IllegalRule,
            hint=self.HINT,
            parent=parent,
            plan_getter=plan_getter,
            image_cache=image_cache,
            base_dirs=base_dirs,
            dialog_factory=dialog_factory,
        )
        self.set_columns(
            ["规则名", "强制确认", "联动删除", "触发次数"],
            [280, 60, 60, 60],
        )
        self.table.horizontalHeader().setVisible(True)
        # keep the hint label at the top for the settings page (matches C++)
        self.static.setText(self.HINT)

    def on_update_rule(self, index: int) -> None:
        if index < 0 or index >= len(self.rules):
            return
        rule = self.rules[index]
        self.set_item_text(index, 1, "√" if getattr(rule, "force_to_confirm", False) else "")
        self.set_item_text(index, 2, "√" if getattr(rule, "delete_if_is_lz", False) else "")
        self.set_item_text(index, 3, str(getattr(rule, "trig_count", 0)))

    OnUpdateRule = on_update_rule  # type: ignore[assignment]


class TrustedRulesPage(RulesPage):
    """Trusted rule list page (``CRulesPage<CRule>`` with static hint)."""

    HINT = "匹配的帖子不会违规"

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        plan_getter: Optional[Callable[[], Any]] = None,
        image_cache: Any = None,
        base_dirs: Optional[list[str]] = None,
        dialog_factory: Optional[Callable[["RulesPage", Rule], Any]] = None,
    ):
        super().__init__(
            rule_cls=Rule,
            hint=self.HINT,
            parent=parent,
            plan_getter=plan_getter,
            image_cache=image_cache,
            base_dirs=base_dirs,
            dialog_factory=dialog_factory,
        )


# ==========================================================================
# Black list page
# ==========================================================================
class BlackListRulesPage(BaseListPage):
    """Port of ``CBlackListRulesPage``."""

    clear_scan_cache_requested = Signal()

    COL_UID = 0
    COL_PORTRAIT = 1
    COL_TRIG_COUNT = 2
    COL_NOTE = 3
    COL_BAN_STATUS = 4

    HINT = "黑名单用户，根据设置直接删帖或封禁。优先级低于信任规则，高于违规规则。"

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        plan_getter: Optional[Callable[[], Any]] = None,
        lookup_profile: Optional[Callable[[str], dict]] = None,
        check_d2f: Optional[Callable[[str], tuple[int, str, str]]] = None,
        user_dialog_factory: Optional[Callable[..., Any]] = None,
    ):
        super().__init__(self.HINT, parent, BLACKLIST_FILE_FILTER)
        self.rules: list[UserInfo] = []
        self.m_rules = self.rules
        self.plan = None
        self.plan_getter = plan_getter
        self.lookup_profile = lookup_profile
        self.check_d2f = check_d2f
        self.user_dialog_factory = user_dialog_factory
        self.prefill_info: Optional[UserInfo] = None
        self._subwin_lock = False

        self.set_columns(
            ["用户名/昵称", "头像ID(Portrait)", "触发次数", "备注", "全吧封禁状态"],
            [150, 120, 50, 200, 300],
        )

    # ------------------------------------------------------------------
    # hooks / dialog
    # ------------------------------------------------------------------
    def create_user_dialog(
        self,
        userinfo: UserInfo,
        pre_note: str,
        next_note: str,
        prefill: Optional[UserInfo],
    ) -> Any:
        if self.user_dialog_factory is not None:
            return self.user_dialog_factory(
                userinfo,
                pre_note=pre_note,
                next_note=next_note,
                prefill=prefill,
            )
        return UserInfoInputDialog(
            userinfo,
            self,
            pre_note=pre_note,
            next_note=next_note,
            prefill=prefill,
            lookup_profile=self.lookup_profile,
            check_d2f=self.check_d2f,
        )

    def set_item(self, index: int) -> bool:
        if index < 0 or index >= len(self.rules):
            return False
        if self._subwin_lock:
            return False
        self._subwin_lock = True
        try:
            pre_note = self.rules[index - 1].note if index > 0 else ""
            next_note = (
                self.rules[index + 1].note
                if index < len(self.rules) - 1
                else ""
            )
            dlg = self.create_user_dialog(
                self.rules[index], pre_note, next_note, self.prefill_info
            )
            accepted = dlg.exec() == QDialog.DialogCode.Accepted
            if accepted and self.rules[index].uid != "":
                rule = self.rules[index]
                for i in range(self.table.rowCount()):
                    if i == index:
                        continue
                    if rule.portrait != "":
                        if rule.portrait == self.item_text(i, self.COL_PORTRAIT):
                            info(self, rule.portrait + " 已经在列表中！")
                            self.set_selected_row(i)
                            self.scroll_to_index(i)
                            return False
                    else:
                        if rule.uid == self.item_text(i, self.COL_UID):
                            info(self, rule.uid + " 已经在列表中！")
                            self.set_selected_row(i)
                            self.scroll_to_index(i)
                            return False

                # update all cells
                self.set_item_text(index, self.COL_UID, rule.uid)
                self.set_item_text(index, self.COL_PORTRAIT, rule.portrait)
                self.set_item_text(index, self.COL_TRIG_COUNT, str(rule.trig_count))
                self.set_item_text(index, self.COL_NOTE, rule.note)
                self.set_item_text(index, self.COL_BAN_STATUS, rule.day2_free)

                self.prefill_info = None
                self.clear_scan_cache_requested.emit()
                return True
            return False
        finally:
            self._subwin_lock = False

    SetItem = set_item  # type: ignore[assignment]

    def on_add(self, index: int) -> None:
        if index >= 0 and len(self.rules) != self.table.rowCount():
            self.rules.insert(index, UserInfo())

    def on_delete(self, index: int) -> None:
        if index >= 0:
            if 0 <= index < len(self.rules):
                del self.rules[index]
        else:
            self.rules.clear()

    # ------------------------------------------------------------------
    # data
    # ------------------------------------------------------------------
    def show_list(self, values) -> None:
        self.rules[:] = list(values)
        self.table.setRowCount(len(self.rules))
        for i, rule in enumerate(self.rules):
            self.set_item_text(i, self.COL_UID, rule.uid)
            self.set_item_text(i, self.COL_PORTRAIT, rule.portrait)
            self.set_item_text(i, self.COL_TRIG_COUNT, str(rule.trig_count))
            self.set_item_text(i, self.COL_NOTE, rule.note)
            self.set_item_text(i, self.COL_BAN_STATUS, rule.day2_free)

    ShowList = show_list  # type: ignore[assignment]

    def apply_list(self) -> list[UserInfo]:
        return list(self.rules)

    ApplyList = apply_list  # type: ignore[assignment]

    def set_rule_d2y(self, portrait: str, d2f: str) -> None:
        index = self.find_index_from_second_str(portrait)
        if index != -1 and 0 <= index < len(self.rules):
            self.set_item_text(index, self.COL_BAN_STATUS, d2f)
            self.rules[index].day2_free = d2f

    setRuleD2Y = set_rule_d2y  # type: ignore[assignment]

    def set_prefill_info(self, author_show_name: str, portrait: str) -> None:
        self.prefill_info = UserInfo(uid=author_show_name, portrait=portrait)

    SetPreFillInfo = set_prefill_info  # type: ignore[assignment]

    # ------------------------------------------------------------------
    # export / import
    # ------------------------------------------------------------------
    def export(self, path: str) -> bool:
        return xml_files.write_blacklist_file(path, self.rules)

    def import_path(self, path: str) -> bool:
        values = xml_files.read_blacklist_file(path)
        if values is None:
            return False
        self.show_list(values)
        return True

    Export = export  # type: ignore[assignment]
    Import = import_path  # type: ignore[assignment]


# ==========================================================================
# Trusted threads page (CNormalListPage with "主题ID：" input)
# ==========================================================================
class TrustedThreadsPage(NormalListPage):
    HINT = "添加的主题不会扫描，主题ID是网址中\"p/\"后面跟的数字"

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__("主题ID：", parent)
        self.static.setText(self.HINT)

    def apply_list(self):
        return self.apply_list_set()

    ApplyList = apply_list  # type: ignore[assignment]
