"""Plugin dialog (port of PluginDlg.cpp).

Shows the loaded plugins, their descriptions and opens the optional plugin
configuration callback.  Modeless window: ``show()`` is enough for normal use,
tests can construct it with a fake plugin manager.
"""

from __future__ import annotations

from typing import Any, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import VERSION
from .common import app_icon_path


class PluginDialog(QDialog):
    def __init__(self, plugin_manager: Any, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.plugin_manager = plugin_manager
        self.setModal(False)
        self.setWindowTitle("插件-" + VERSION)
        icon_path = app_icon_path()
        if icon_path is not None:
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(560, 360)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        row = QHBoxLayout()
        self.list_widget = QListWidget(self)
        self.list_widget.setFixedWidth(180)
        row.addWidget(self.list_widget)

        self.edit = QPlainTextEdit(self)
        self.edit.setReadOnly(True)
        row.addWidget(self.edit, 1)
        root.addLayout(row, 1)

        button_row = QHBoxLayout()
        self.config_button = QPushButton("设置", self)
        button_row.addWidget(self.config_button)
        button_row.addStretch(1)
        root.addLayout(button_row)

        self.list_widget.currentRowChanged.connect(self._on_current_row_changed)
        self.config_button.clicked.connect(self.on_config_clicked)

        # C++ member aliases
        self.m_list = self.list_widget
        self.m_edit = self.edit
        self.m_configButton = self.config_button

        self.refresh()

    # ------------------------------------------------------------------
    def plugins(self) -> list[Any]:
        pm = self.plugin_manager
        if pm is None:
            return []
        try:
            return list(pm.plugins())
        except Exception:
            return []

    def refresh(self) -> None:
        current = self.list_widget.currentRow()
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        for info in self.plugins():
            self.list_widget.addItem(str(getattr(info, "name", "") or ""))
        self.list_widget.blockSignals(False)
        if self.list_widget.count():
            row = current if 0 <= current < self.list_widget.count() else 0
            self.list_widget.setCurrentRow(row)
            self._on_current_row_changed(row)
        else:
            self.edit.clear()

    def current_plugin(self) -> Optional[Any]:
        row = self.list_widget.currentRow()
        plugins = self.plugins()
        if 0 <= row < len(plugins):
            return plugins[row]
        return None

    def _on_current_row_changed(self, row: int) -> None:
        plugins = self.plugins()
        if 0 <= row < len(plugins):
            info = plugins[row]
            self.edit.setPlainText(str(getattr(info, "description", "") or ""))
        elif row < 0:
            # keep previous text when selection is cleared by Qt during refresh
            pass
        else:
            self.edit.clear()

    OnLbnSelchangeList1 = _on_current_row_changed

    # ------------------------------------------------------------------
    def on_config_clicked(self) -> None:
        plugin = self.current_plugin()
        if plugin is None:
            return
        # PluginInfo carries the plugin object; a fake may pass the plugin
        # instance directly to the dialog in tests.
        obj = getattr(plugin, "plugin", plugin)
        if obj is None:
            return
        callback = getattr(obj, "on_config", None)
        if not callable(callback):
            return
        try:
            callback(parent=self)
        except TypeError:
            try:
                callback(self)
            except TypeError:
                callback()

    OnBnClickedButton1 = on_config_clicked
