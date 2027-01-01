"""Image viewer dialog (port of ImageViewDlg.cpp)."""

from __future__ import annotations

import os
import threading
import urllib.parse
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .common import info, warn


class _LoadSignals(QObject):
    loaded = Signal(int, object)  # index, QImage | None
    failed = Signal(int, str)


def _qimage_from_url(url: str, image_cache: Any = None) -> tuple[Optional[QImage], str]:
    """Load an image URL / local path into a QImage (may block, run off-thread)."""
    if not url:
        return None, "图片地址为空"
    lower = url.lower()
    try:
        if lower.startswith("http://") or lower.startswith("https://"):
            if image_cache is not None and hasattr(image_cache, "get_image"):
                img = image_cache.get_image(url)
                if img is not None:
                    import numpy as np

                    h, w = img.shape[:2]
                    if img.ndim == 2:
                        qimg = QImage(img.data, w, h, img.strides[0], QImage.Format.Format_Grayscale8)
                    else:
                        rgb = np.ascontiguousarray(img[:, :, ::-1])  # BGR -> RGB
                        qimg = QImage(rgb.data, w, h, rgb.strides[0], QImage.Format.Format_RGB888)
                    return qimg.copy(), ""
            try:
                import httpx

                resp = httpx.get(
                    url,
                    timeout=15.0,
                    headers={"User-Agent": "Mozilla/5.0"},
                    follow_redirects=True,
                )
                if resp.status_code == 200:
                    qimg = QImage.fromData(resp.content)
                    if not qimg.isNull():
                        return qimg, ""
            except Exception as exc:
                return None, str(exc)
            return None, "图片加载失败"
        path = Path(url)
        if not path.is_file():
            return None, "图片文件不存在"
        qimg = QImage(str(path))
        if qimg.isNull():
            return None, "图片加载失败"
        return qimg, ""
    except Exception as exc:  # pragma: no cover - defensive
        return None, str(exc)


class ImageViewDialog(QDialog):
    """Non-modal child window showing attached images with save support."""

    def __init__(self, parent: Optional[QWidget] = None, image_cache: Any = None):
        super().__init__(parent)
        self.setWindowTitle("查看图片")
        self.setModal(False)
        self.resize(640, 520)
        self.image_cache = image_cache
        self._urls: list[str] = []
        self._current_index = 0
        self._images: dict[int, QImage] = {}
        self._generation = 0
        self.last_saved_path: str = ""

        self._signals = _LoadSignals(self)
        self._signals.loaded.connect(self._on_loaded)
        self._signals.failed.connect(self._on_failed)

        layout = QVBoxLayout(self)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.image_label = QLabel(self.scroll)
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setText("")
        self.scroll.setWidget(self.image_label)
        layout.addWidget(self.scroll, 1)

        row1 = QHBoxLayout()
        row1.addWidget(QLabel("输入图片序号：", self))
        self.index_edit = QLineEdit("1", self)
        self.index_edit.setFixedWidth(60)
        row1.addWidget(self.index_edit)
        self.go_button = QPushButton("查看", self)
        self.go_button.clicked.connect(self._on_go)
        row1.addWidget(self.go_button)
        self.total_label = QLabel("总共 0 张", self)
        row1.addWidget(self.total_label)
        self.status_label = QLabel("", self)
        row1.addWidget(self.status_label, 1)
        layout.addLayout(row1)

        nav_row = QHBoxLayout()
        self.first_button = QPushButton("第一张", self)
        self.first_button.clicked.connect(self.on_first_image)
        nav_row.addWidget(self.first_button)
        self.prev_button = QPushButton("上一张", self)
        self.prev_button.clicked.connect(self.on_prev_image)
        nav_row.addWidget(self.prev_button)
        self.next_button = QPushButton("下一张", self)
        self.next_button.clicked.connect(self.on_next_image)
        nav_row.addWidget(self.next_button)
        self.last_button = QPushButton("最后一张", self)
        self.last_button.clicked.connect(self.on_last_image)
        nav_row.addWidget(self.last_button)
        nav_row.addStretch(1)
        layout.addLayout(nav_row)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("保存目录：", self))
        self.save_dir_edit = QLineEdit(os.getcwd(), self)
        row2.addWidget(self.save_dir_edit, 1)
        self.browse_button = QPushButton("浏览", self)
        self.browse_button.clicked.connect(self._on_browse_dir)
        row2.addWidget(self.browse_button)
        self.save_button = QPushButton("保存", self)
        self.save_button.clicked.connect(self.save_current)
        row2.addWidget(self.save_button)
        layout.addLayout(row2)

        self.index_edit.returnPressed.connect(self._on_go)
        self._update_nav_state()

    # ------------------------------------------------------------------
    def _update_nav_state(self) -> None:
        count = len(self._urls)
        index = self._current_index
        has_prev = count > 0 and index > 0
        has_next = count > 0 and index < count - 1
        self.first_button.setEnabled(has_prev)
        self.prev_button.setEnabled(has_prev)
        self.next_button.setEnabled(has_next)
        self.last_button.setEnabled(has_next)
        self.total_label.setText(f"总共 {count} 张")

    def _go_to_index(self, index: int) -> None:
        if not self._urls:
            return
        index = max(0, min(int(index), len(self._urls) - 1))
        self._current_index = index
        self.index_edit.setText(str(index + 1))
        self._update_nav_state()
        self._start_load(index)

    def on_first_image(self, checked: bool = False) -> None:
        if self._urls:
            self._go_to_index(0)

    def on_prev_image(self, checked: bool = False) -> None:
        if self._urls:
            self._go_to_index(self._current_index - 1)

    def on_next_image(self, checked: bool = False) -> None:
        if self._urls:
            self._go_to_index(self._current_index + 1)

    def on_last_image(self, checked: bool = False) -> None:
        if self._urls:
            self._go_to_index(len(self._urls) - 1)

    def set_images(self, urls: list[str]) -> None:
        self._urls = [str(u) for u in (urls or []) if u]
        self._images.clear()
        self._current_index = 0
        self._generation += 1
        self.index_edit.setText("1" if self._urls else "0")
        self._update_nav_state()
        if self._urls:
            self._start_load(0)
        else:
            self.image_label.setText("没有图片")
            self.status_label.setText("")

    def urls(self) -> list[str]:
        return list(self._urls)

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        if self._urls and self._current_index not in self._images:
            self._start_load(self._current_index)

    def _on_go(self) -> None:
        try:
            index = int(self.index_edit.text().strip())
        except ValueError:
            return
        if not self._urls:
            return
        if index < 1:
            index = 1
        if index > len(self._urls):
            index = len(self._urls)
        self._go_to_index(index - 1)

    def _on_browse_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "保存目录", self.save_dir_edit.text())
        if d:
            self.save_dir_edit.setText(d)

    def _start_load(self, index: int) -> None:
        if index < 0 or index >= len(self._urls):
            return
        gen = self._generation
        if index in self._images:
            self._display_image(self._images[index])
            return
        self.image_label.setText("正在加载图片...")
        url = self._urls[index]
        cache = self.image_cache

        def worker():
            qimg, err = _qimage_from_url(url, cache)
            if gen != self._generation:
                return
            try:
                if qimg is not None:
                    self._signals.loaded.emit(index, qimg)
                else:
                    self._signals.failed.emit(index, err)
            except RuntimeError:
                pass

        threading.Thread(target=worker, name="tbm-image-view", daemon=True).start()

    def _on_loaded(self, index: int, qimg: Any) -> None:
        if isinstance(qimg, QImage):
            self._images[index] = qimg
            if index == self._current_index:
                self._display_image(qimg)

    def _on_failed(self, index: int, message: str) -> None:
        if index == self._current_index:
            self.image_label.setText(message or "图片加载失败")
            self.status_label.setText(message or "图片加载失败")

    def _display_image(self, qimg: QImage) -> None:
        pix = QPixmap.fromImage(qimg)
        area = self.scroll.viewport().size()
        if area.width() > 20 and area.height() > 20:
            pix = pix.scaled(
                area,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        self.image_label.setPixmap(pix)
        self.status_label.setText(f"{self._current_index + 1}/{len(self._urls)}")

    # ------------------------------------------------------------------
    def save_current(self) -> Optional[str]:
        if not self._urls:
            return None
        index = self._current_index
        qimg = self._images.get(index)
        if qimg is None:
            # Give a directly driven test / caller a synchronous last chance.
            qimg, err = _qimage_from_url(self._urls[index], self.image_cache)
            if qimg is None:
                self.status_label.setText(err or "图片未加载")
                return None
            self._images[index] = qimg
        directory = self.save_dir_edit.text().strip() or os.getcwd()
        try:
            Path(directory).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            warn(self, f"保存图片失败：{exc}")
            return None
        url = self._urls[index]
        parsed = urllib.parse.urlparse(url)
        name = os.path.basename(parsed.path) or f"image_{index + 1}.jpg"
        if "." not in name:
            name += ".png"
        target = Path(directory) / name
        if not target.suffix:
            target = target.with_suffix(".png")
        ok = qimg.save(str(target))
        if not ok:
            warn(self, "保存图片失败！")
            return None
        self.last_saved_path = str(target)
        self.status_label.setText(f"已保存：{target}")
        return self.last_saved_path
