"""Condition editor dialogs (port of Input*Dlg.cpp in TiebaManager/)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import QDateTime, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from ..core.imagecache import (
    decode_image_bytes,
    read_local_img_head,
)
from ..core.rules import (
    CONDITION_TYPES,
    FloorParam,
    ImageParam,
    ImgContentParam,
    KeywordParam,
    LevelParam,
    TimeParam,
)
from ..utils import RegexText, atof, atoi
from .common import IMAGE_OPEN_FILTER, browse_open

IMG_CONTENT_TEST_HINT = (
    '【图片文件头】判断图片的文件头类型。例如GIF图片是"GIF"，这里举例几个常见的文件类型'
    "（GIF=GIF、PNG=PN、JPG=ÿØÿ），删除一切GIF图片直接填写GIF。\r\n"
    "【二维码识别】当图片存在二维码时，至少返回一个结果，例：[1]httpxxxx。"
    "当出现多个结果时返回：[1]xxx[2]xxx...，删除一切二维码直接填写[1]。"
)

IMAGE_ALGORITHM_DESC = ["完全相同", "PSNR", "MSSIM", "模板匹配"]


def _info_box(parent: Optional[QWidget], text: str) -> None:
    QMessageBox.information(parent, "贴吧管理器", text)


def _error_box(parent: Optional[QWidget], text: str) -> None:
    QMessageBox.critical(parent, "贴吧管理器", text)


def _read_test_image(path: str):
    if not path:
        return None
    try:
        import cv2
        import numpy as np

        p = Path(path)
        if not p.is_file():
            return None
        arr = np.fromfile(str(p), dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        return img
    except Exception:
        return None


class BaseConditionDialog(QDialog):
    def __init__(self, param: Any = None, parent: Optional[QWidget] = None, base_dirs: Optional[list[str]] = None):
        super().__init__(parent)
        self.param = param
        self.base_dirs = list(base_dirs) if base_dirs else None
        self.last_error: str = ""
        self.last_test_message: str = ""
        self.setModal(True)

    def _ok(self) -> None:
        self.accept()

    def _cancel(self) -> None:
        self.reject()

    def show_error(self, text: str) -> None:
        self.last_error = text
        _error_box(self, text)

    def show_info(self, text: str) -> None:
        self.last_test_message = text
        _info_box(self, text)

    def add_ok_cancel(self, layout: QVBoxLayout) -> None:
        row = QHBoxLayout()
        row.addStretch(1)
        self.ok_button = QPushButton("确定", self)
        self.ok_button.setDefault(True)
        self.ok_button.clicked.connect(self.on_ok)
        row.addWidget(self.ok_button)
        self.cancel_button = QPushButton("取消", self)
        self.cancel_button.clicked.connect(self.reject)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)

    def on_ok(self) -> None:
        self._ok()


# ==========================================================================
# Keyword
# ==========================================================================
class InputKeywordDialog(BaseConditionDialog):
    def __init__(self, param: Optional[KeywordParam] = None, parent: Optional[QWidget] = None, **kwargs):
        super().__init__(param if param is not None else KeywordParam(), parent, **kwargs)
        p: KeywordParam = self.param
        self.setWindowTitle("编辑关键词条件")
        root = QVBoxLayout(self)

        row = QHBoxLayout()
        self.range_combo = QComboBox(self)
        self.range_combo.addItems(list(KeywordParam.RANGE_DESC))
        self.range_combo.setCurrentIndex(max(0, min(int(p.range), self.range_combo.count() - 1)))
        row.addWidget(self.range_combo)
        self.not_check = QCheckBox("不", self)
        self.not_check.setChecked(bool(p.not_))
        row.addWidget(self.not_check)
        self.include_combo = QComboBox(self)
        self.include_combo.addItems(["包含", "匹配"])
        self.include_combo.setCurrentIndex(0 if p.include else 1)
        row.addWidget(self.include_combo)
        self.regex_check = QCheckBox("正则表达式", self)
        self.regex_check.setChecked(bool(p.keyword.is_regex))
        row.addWidget(self.regex_check)
        self.ignore_case_check = QCheckBox("忽略大小写", self)
        self.ignore_case_check.setChecked(bool(p.keyword.ignore_case))
        row.addWidget(self.ignore_case_check)
        row.addStretch(1)
        root.addLayout(row)

        self.content_edit = QLineEdit(p.keyword.text, self)
        root.addWidget(self.content_edit)

        self.test_edit = QPlainTextEdit(self)
        self.test_edit.setPlainText("欲测试文本")
        self.test_edit.setFixedHeight(70)
        root.addWidget(self.test_edit)

        bottom = QHBoxLayout()
        self.test_button = QPushButton("测试匹配", self)
        self.test_button.clicked.connect(self.on_test)
        bottom.addWidget(self.test_button)
        bottom.addStretch(1)
        root.addLayout(bottom)
        self.add_ok_cancel(root)

        # alias
        self.keyword_edit = self.content_edit

    def _current_keyword(self) -> RegexText:
        return RegexText(
            self.content_edit.text(),
            self.regex_check.isChecked(),
            self.ignore_case_check.isChecked(),
        )

    def on_test(self) -> None:
        kw = self._current_keyword()
        test = self.test_edit.toPlainText()
        if self.include_combo.currentIndex() == 0:
            ok = kw.includes(test)[0]
        else:
            ok = kw.matches(test)
        self.show_info("匹配成功" if ok else "匹配失败")

    def on_ok(self) -> None:
        p: KeywordParam = self.param
        p.range = int(self.range_combo.currentIndex())
        p.not_ = self.not_check.isChecked()
        p.include = self.include_combo.currentIndex() == 0
        p.keyword.set(
            self.content_edit.text(),
            self.regex_check.isChecked(),
            self.ignore_case_check.isChecked(),
        )
        self.accept()


# ==========================================================================
# Level
# ==========================================================================
class InputLevelDialog(BaseConditionDialog):
    def __init__(self, param: Optional[LevelParam] = None, parent: Optional[QWidget] = None, **kwargs):
        super().__init__(param if param is not None else LevelParam(), parent, **kwargs)
        p: LevelParam = self.param
        self.setWindowTitle("编辑等级条件")
        root = QVBoxLayout(self)

        row = QHBoxLayout()
        row.addWidget(QLabel("等级", self))
        self.operator_combo = QComboBox(self)
        self.operator_combo.addItems(["等级<=", "等级>="])
        self.operator_combo.setCurrentIndex(max(0, min(int(p.operator), 1)))
        row.addWidget(self.operator_combo)
        self.level_edit = QLineEdit(str(p.level), self)
        row.addWidget(self.level_edit)
        root.addLayout(row)

        self.level_radio = QRadioButton("等级", self)
        self.g_level_radio = QRadioButton("成长等级", self)
        self.level_radio.setAutoExclusive(False)
        self.g_level_radio.setAutoExclusive(False)
        if int(p.level_type) == LevelParam.G_LEVEL:
            self.g_level_radio.setChecked(True)
        else:
            self.level_radio.setChecked(True)
        self.level_radio.toggled.connect(self._on_level_toggled)
        self.g_level_radio.toggled.connect(self._on_glevel_toggled)
        root.addWidget(self.level_radio)
        root.addWidget(self.g_level_radio)
        self.add_ok_cancel(root)

    def _on_level_toggled(self, checked: bool) -> None:
        if checked:
            self.g_level_radio.setChecked(False)

    def _on_glevel_toggled(self, checked: bool) -> None:
        if checked:
            self.level_radio.setChecked(False)

    def on_ok(self) -> None:
        p: LevelParam = self.param
        level = atoi(self.level_edit.text(), 0)
        if level < 1 or level > 18:
            self.show_error("等级范围1到18")
            return
        if self.level_radio.isChecked():
            level_type = LevelParam.LEVEL
        elif self.g_level_radio.isChecked():
            level_type = LevelParam.G_LEVEL
        else:
            self.show_error("请选择等级类型")
            return
        p.operator = int(self.operator_combo.currentIndex())
        p.level = level
        p.level_type = level_type
        self.accept()


# ==========================================================================
# Time
# ==========================================================================
class InputTimeDialog(BaseConditionDialog):
    def __init__(self, param: Optional[TimeParam] = None, parent: Optional[QWidget] = None, **kwargs):
        super().__init__(param if param is not None else TimeParam(), parent, **kwargs)
        p: TimeParam = self.param
        self.setWindowTitle("编辑时间条件")
        root = QVBoxLayout(self)

        row = QHBoxLayout()
        row.addWidget(QLabel("时间", self))
        self.operator_combo = QComboBox(self)
        self.operator_combo.addItems(["时间<=", "时间>="])
        self.operator_combo.setCurrentIndex(max(0, min(int(p.operator), 1)))
        row.addWidget(self.operator_combo)
        self.date_time_edit = QDateTimeEdit(self)
        self.date_time_edit.setCalendarPopup(True)
        try:
            dt = QDateTime.fromSecsSinceEpoch(int(p.time))
        except Exception:
            dt = QDateTime.currentDateTime()
        self.date_time_edit.setDateTime(dt)
        row.addWidget(self.date_time_edit)
        root.addLayout(row)

        radio_row = QHBoxLayout()
        self.date_time_radio = QRadioButton("yyyy-MM-dd HH:mm:ss", self)
        self.time_only_radio = QRadioButton("HH:mm:ss", self)
        self.date_time_radio.setAutoExclusive(False)
        self.time_only_radio.setAutoExclusive(False)
        if int(p.time_type) == TimeParam.TIME:
            self.time_only_radio.setChecked(True)
        else:
            self.date_time_radio.setChecked(True)
        self.date_time_radio.toggled.connect(self._on_date_radio)
        self.time_only_radio.toggled.connect(self._on_time_radio)
        radio_row.addWidget(self.date_time_radio)
        radio_row.addWidget(self.time_only_radio)
        radio_row.addStretch(1)
        root.addLayout(radio_row)
        self._apply_format()
        self.add_ok_cancel(root)

    def _on_date_radio(self, checked: bool) -> None:
        if checked:
            self.time_only_radio.setChecked(False)
            self.date_time_edit.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        else:
            self._apply_format()

    def _on_time_radio(self, checked: bool) -> None:
        if checked:
            self.date_time_radio.setChecked(False)
            self.date_time_edit.setDisplayFormat("HH:mm:ss")
        else:
            self._apply_format()

    def _apply_format(self) -> None:
        if self.date_time_radio.isChecked():
            self.date_time_edit.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        else:
            self.date_time_edit.setDisplayFormat("HH:mm:ss")

    def on_ok(self) -> None:
        p: TimeParam = self.param
        p.operator = int(self.operator_combo.currentIndex())
        p.time = int(self.date_time_edit.dateTime().toSecsSinceEpoch())
        p.time_type = TimeParam.DATE_TIME if self.date_time_radio.isChecked() else TimeParam.TIME
        self.accept()


# ==========================================================================
# Floor
# ==========================================================================
class InputFloorDialog(BaseConditionDialog):
    def __init__(self, param: Optional[FloorParam] = None, parent: Optional[QWidget] = None, **kwargs):
        super().__init__(param if param is not None else FloorParam(), parent, **kwargs)
        p: FloorParam = self.param
        self.setWindowTitle("编辑楼层条件")
        root = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("楼层", self))
        self.operator_combo = QComboBox(self)
        self.operator_combo.addItems(["<", "=", ">"])
        self.operator_combo.setCurrentIndex(max(0, min(int(p.operator), 2)))
        row.addWidget(self.operator_combo)
        self.floor_edit = QLineEdit(str(p.floor), self)
        row.addWidget(self.floor_edit)
        root.addLayout(row)
        self.add_ok_cancel(root)

    def on_ok(self) -> None:
        p: FloorParam = self.param
        floor = atoi(self.floor_edit.text(), 0)
        if floor < 1:
            self.show_error("楼层应大于或等于1")
            return
        p.operator = int(self.operator_combo.currentIndex())
        p.floor = floor
        self.accept()


# ==========================================================================
# Image
# ==========================================================================
class InputImageDialog(BaseConditionDialog):
    def __init__(self, param: Optional[ImageParam] = None, parent: Optional[QWidget] = None, **kwargs):
        super().__init__(param if param is not None else ImageParam(), parent, **kwargs)
        p: ImageParam = self.param
        self.setWindowTitle("编辑图片条件")
        root = QVBoxLayout(self)

        row1 = QHBoxLayout()
        row1.addWidget(QLabel("含有图片", self))
        self.image_edit = QLineEdit(p.path, self)
        row1.addWidget(self.image_edit)
        self.browse_button = QPushButton("浏览", self)
        self.browse_button.clicked.connect(self._on_browse_image)
        row1.addWidget(self.browse_button)
        root.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("算法", self))
        self.algorithm_combo = QComboBox(self)
        self.algorithm_combo.addItems(list(IMAGE_ALGORITHM_DESC))
        self.algorithm_combo.setCurrentIndex(max(0, min(int(p.algorithm), 3)))
        self.algorithm_combo.currentIndexChanged.connect(self._on_algorithm_changed)
        row2.addWidget(self.algorithm_combo)
        self.ignore_size_check = QCheckBox("忽略尺寸", self)
        self.ignore_size_check.setChecked(bool(p.ignore_size))
        row2.addWidget(self.ignore_size_check)
        row2.addWidget(QLabel("阈值", self))
        self.threshold_edit = QLineEdit(f"{float(p.threshold):.5f}", self)
        row2.addWidget(self.threshold_edit)
        row2.addStretch(1)
        root.addLayout(row2)

        row3 = QHBoxLayout()
        row3.addWidget(QLabel("测试图片", self))
        self.test_image_edit = QLineEdit(self)
        row3.addWidget(self.test_image_edit)
        self.test_browse_button = QPushButton("浏览", self)
        self.test_browse_button.clicked.connect(self._on_browse_test)
        row3.addWidget(self.test_browse_button)
        self.test_button = QPushButton("测试匹配", self)
        self.test_button.clicked.connect(self.on_test)
        row3.addWidget(self.test_button)
        root.addLayout(row3)

        hint = QLabel(
            "完全相同：每一像素相等\r\n"
            "PSNR、MSSIM：值越大相似度越高，忽略尺寸时会缩小到同一尺寸比较\r\n"
            "模板匹配：大图中寻找小图，结果为最小的归一化平方差\r\n"
            "建议先测试决定阈值取多少",
            self,
        )
        hint.setWordWrap(True)
        root.addWidget(hint)
        self._on_algorithm_changed()
        self.add_ok_cancel(root)

    def _on_browse_image(self) -> None:
        path = browse_open(self, "选择图片", IMAGE_OPEN_FILTER)
        if path:
            self.image_edit.setText(path)

    def _on_browse_test(self) -> None:
        path = browse_open(self, "选择测试图片", IMAGE_OPEN_FILTER)
        if path:
            self.test_image_edit.setText(path)

    def _on_algorithm_changed(self, *_args) -> None:
        sel = self.algorithm_combo.currentIndex()
        if not hasattr(self, "ignore_size_check"):
            return
        if sel == ImageParam.EQUAL:
            self.ignore_size_check.setEnabled(False)
            self.threshold_edit.setEnabled(False)
        else:
            self.ignore_size_check.setEnabled(sel in (ImageParam.PSNR, ImageParam.SSIM))
            self.threshold_edit.setEnabled(True)

    def _collect_param(self) -> ImageParam:
        p: ImageParam = self.param
        p.path = self.image_edit.text()
        p.algorithm = int(self.algorithm_combo.currentIndex())
        p.ignore_size = self.ignore_size_check.isChecked()
        p.threshold = atof(self.threshold_edit.text(), 0.0)
        return p

    def on_ok(self) -> None:
        p = self._collect_param()
        p.update_image(self.base_dirs)
        self.accept()

    def on_test(self) -> None:
        test_path = self.test_image_edit.text()
        test_img = _read_test_image(test_path)
        if test_img is None:
            self.show_error("加载测试图片失败！")
            return
        p = self._collect_param()
        # C++ applies the param into a temp object; use a copy so pending
        # dialog edits don't leak unexpectedly on cancel, except threshold etc.
        test_param = ImageParam(p.path, p.algorithm, p.ignore_size, p.threshold)
        test_param.update_image(self.base_dirs)
        if test_param._image is None:
            return
        res = test_param._compare_image(test_img)
        if res < 0.0:
            if -2.00001 < res < -1.99999:
                self.show_error("图片尺寸太小！")
            return
        if p.algorithm == ImageParam.EQUAL:
            msg = "图片相同，匹配成功" if res > 0.99 else "图片不相同，匹配失败"
        else:
            if p.algorithm in (ImageParam.PSNR, ImageParam.SSIM):
                succeeded = res > p.threshold
            else:
                succeeded = res < p.threshold
            msg = f"比较结果：{res:.5f}，匹配{'成功' if succeeded else '失败'}"
        self.show_info(msg)


# ==========================================================================
# Image content
# ==========================================================================
class InputImgContentDialog(BaseConditionDialog):
    def __init__(self, param: Optional[ImgContentParam] = None, parent: Optional[QWidget] = None, **kwargs):
        super().__init__(param if param is not None else ImgContentParam(), parent, **kwargs)
        p: ImgContentParam = self.param
        self.setWindowTitle("编辑图片内容条件")
        root = QVBoxLayout(self)

        row = QHBoxLayout()
        self.type_combo = QComboBox(self)
        self.type_combo.addItems(["图片文件头", "二维码识别"])
        self.type_combo.setCurrentIndex(max(0, min(int(p.content_type), 1)))
        row.addWidget(self.type_combo)
        self.not_check = QCheckBox("不", self)
        self.not_check.setChecked(bool(p.not_))
        row.addWidget(self.not_check)
        self.include_combo = QComboBox(self)
        self.include_combo.addItems(["包含", "匹配"])
        self.include_combo.setCurrentIndex(0 if p.include else 1)
        row.addWidget(self.include_combo)
        self.regex_check = QCheckBox("正则表达式", self)
        self.regex_check.setChecked(bool(p.keyword.is_regex))
        row.addWidget(self.regex_check)
        self.ignore_case_check = QCheckBox("忽略大小写", self)
        self.ignore_case_check.setChecked(bool(p.keyword.ignore_case))
        row.addWidget(self.ignore_case_check)
        self.ignore_portrait_check = QCheckBox("忽略头像", self)
        self.ignore_portrait_check.setChecked(bool(p.ignore_portrait))
        row.addWidget(self.ignore_portrait_check)
        row.addStretch(1)
        root.addLayout(row)

        self.content_edit = QLineEdit(p.keyword.text, self)
        root.addWidget(self.content_edit)
        self.keyword_edit = self.content_edit

        self.test_edit = QPlainTextEdit(self)
        self.test_edit.setPlainText(IMG_CONTENT_TEST_HINT)
        self.test_edit.setFixedHeight(70)
        root.addWidget(self.test_edit)

        bottom = QHBoxLayout()
        self.test_button = QPushButton("测试匹配", self)
        self.test_button.clicked.connect(self.on_test)
        bottom.addWidget(self.test_button)
        bottom.addStretch(1)
        root.addLayout(bottom)

        img_row = QHBoxLayout()
        self.image_test_edit = QLineEdit(self)
        img_row.addWidget(self.image_test_edit, 1)
        self.image_browse_button = QPushButton("浏览", self)
        self.image_browse_button.clicked.connect(self._on_browse_image)
        img_row.addWidget(self.image_browse_button)
        self.image_test_button = QPushButton("测试图片", self)
        self.image_test_button.clicked.connect(self.on_test_image)
        img_row.addWidget(self.image_test_button)
        root.addLayout(img_row)
        self.add_ok_cancel(root)

    def _current_keyword(self) -> RegexText:
        return RegexText(
            self.content_edit.text(),
            self.regex_check.isChecked(),
            self.ignore_case_check.isChecked(),
        )

    def on_test(self) -> None:
        kw = self._current_keyword()
        test = self.test_edit.toPlainText()
        if self.include_combo.currentIndex() == 0:
            ok = kw.includes(test)[0]
        else:
            ok = kw.matches(test)
        self.show_info("匹配成功" if ok else "匹配失败")

    def _on_browse_image(self) -> None:
        path = browse_open(self, "选择测试图片", IMAGE_OPEN_FILTER)
        if path:
            self.image_test_edit.setText(path)

    def _image_cache(self):
        if self.image_cache is not None:
            return self.image_cache
        # Lazily create a minimal ImageCache if caller did not provide one.
        try:
            from ..core.imagecache import ImageCache
            import tempfile

            cache = ImageCache(Path(tempfile.gettempdir()) / "tbm_ui_imagecache")
            self.image_cache = cache
            return cache
        except Exception:
            return None

    def on_test_image(self) -> None:
        path = self.image_test_edit.text().strip()
        if path == "" or len(path) < 5:
            self.show_error("请输入正确网址或本地路径")
            return
        content_type = int(self.type_combo.currentIndex())
        if path[:4].lower() == "http":
            cache = self._image_cache()
            if content_type == ImgContentParam.IMG_TYPE:
                ret = cache.get_img_head(path) if cache is not None else ""
                if ret:
                    self.test_edit.setPlainText("图片文件头：" + ret)
                else:
                    self.test_edit.setPlainText("图片文件头：获取失败，地址错误或未知原因")
            elif content_type == ImgContentParam.QR_CODE:
                ok, ret = cache.qr_scan(path) if cache is not None else (False, "")
                if ok:
                    self.test_edit.setPlainText("二维码识别结果：" + ret)
                else:
                    self.test_edit.setPlainText("二维码识别失败：图片地址错误或未知原因")
            else:
                self.show_error("规则参数异常")
            return
        # local file
        if os.path.isfile(path):
            if content_type == ImgContentParam.IMG_TYPE:
                ret = read_local_img_head(path)
                if ret:
                    self.test_edit.setPlainText("图片文件头：" + ret)
                else:
                    self.test_edit.setPlainText("图片文件头：文件打开失败或未知原因")
            elif content_type == ImgContentParam.QR_CODE:
                try:
                    data = Path(path).read_bytes()
                    img = decode_image_bytes(data)
                except OSError:
                    img = None
                cache = self._image_cache()
                if img is None or cache is None:
                    self.test_edit.setPlainText("二维码识别失败：文件打开失败或未知原因")
                else:
                    try:
                        ok, ret = cache.qr_scan_image(img)
                    except Exception:
                        ok, ret = False, ""
                    if ok:
                        self.test_edit.setPlainText("二维码识别结果：" + ret)
                    else:
                        self.test_edit.setPlainText("二维码识别失败：文件打开失败或未知原因")
            else:
                self.show_error("规则参数异常")
        else:
            self.test_edit.setPlainText("失败：文件不存在")

    def on_ok(self) -> None:
        p: ImgContentParam = self.param
        p.content_type = int(self.type_combo.currentIndex())
        p.not_ = self.not_check.isChecked()
        p.include = self.include_combo.currentIndex() == 0
        p.ignore_portrait = self.ignore_portrait_check.isChecked()
        p.keyword.set(
            self.content_edit.text(),
            self.regex_check.isChecked(),
            self.ignore_case_check.isChecked(),
        )
        self.accept()


# Allow passing image_cache to ImgContent dialog without changing each ctor.
_orig_img_content_init = InputImgContentDialog.__init__


def _img_content_init(self, param=None, parent=None, image_cache=None, **kwargs):  # type: ignore[no-untyped-def]
    self.image_cache = image_cache
    _orig_img_content_init(self, param, parent, **kwargs)


InputImgContentDialog.__init__ = _img_content_init  # type: ignore[method-assign]


CONDITION_DIALOG_CLASSES = {
    KeywordParam.name: InputKeywordDialog,
    LevelParam.name: InputLevelDialog,
    TimeParam.name: InputTimeDialog,
    ImageParam.name: InputImageDialog,
    ImgContentParam.name: InputImgContentDialog,
    FloorParam.name: InputFloorDialog,
}


def create_condition_dialog(
    condition_name: str,
    param: Any = None,
    parent: Optional[QWidget] = None,
    base_dirs: Optional[list[str]] = None,
    image_cache: Any = None,
) -> Optional[BaseConditionDialog]:
    cls = CONDITION_DIALOG_CLASSES.get(condition_name)
    if cls is None:
        return None
    if cls is InputImgContentDialog:
        return cls(param, parent, base_dirs=base_dirs, image_cache=image_cache)
    return cls(param, parent, base_dirs=base_dirs)
