"""Rule conditions ported from TBMCoreRules.cpp / ImageCondition.cpp.

Each condition parameter is stored in XML below an ``<item>`` element::

    <item>
      <value>
        <Name>关键词条件</Name>
        <Range>5</Range>
        <Not>0</Not>
        <Include>1</Include>
        <Keyword>
          <IsRegex>0</IsRegex>
          <IgnoreCase>0</IgnoreCase>
          <Text>广告</Text>
        </Keyword>
      </value>
    </item>

Matching functions mirror the C++ logic (including the range offsets used for
highlighting inside the confirm dialog).
"""

from __future__ import annotations

import copy
import math
import os
import xml.etree.ElementTree as ET
from typing import Any, Optional, Protocol
from ..config import xmlstore as xs
from ..models import LzlInfo, PostInfo, TBObject, ThreadInfo
from ..utils import (
    RegexText,
    atoi,
    format_datetime,
    format_clock,
    format_yyyymmdd_hhmmss,
    get_time_diff_in_s,
)

Obj = Any  # ThreadInfo | PostInfo | LzlInfo


# --------------------------------------------------------------------------
# Image provider interface (implemented by core.imagecache.ImageContext)
# --------------------------------------------------------------------------
class ImageContext(Protocol):
    def get_image(self, url: str) -> Any: ...  # returns numpy BGR image or None
    def get_img_head(self, url: str) -> str: ...
    def qr_scan(self, url: str) -> tuple[bool, str]: ...
    def log(self, html: str) -> None: ...


class NullImageContext:
    """Fallback used when image rules are evaluated without a cache."""

    def get_image(self, url: str) -> Any:
        return None

    def get_img_head(self, url: str) -> str:
        return ""

    def qr_scan(self, url: str) -> tuple[bool, str]:
        return False, ""

    def log(self, html: str) -> None:
        pass


# --------------------------------------------------------------------------
# Base class
# --------------------------------------------------------------------------
class ConditionParam:
    name: str = ""

    def match_thread(self, thread: ThreadInfo, pos: int, length: int, ctx: Optional[ImageContext] = None):
        return False, pos, length

    def match_post(self, post: PostInfo, pos: int, length: int, ctx: Optional[ImageContext] = None):
        return False, pos, length

    def match_lzl(self, lzl: LzlInfo, pos: int, length: int, ctx: Optional[ImageContext] = None):
        return False, pos, length

    def match(self, obj: TBObject, pos: int, length: int, ctx: Optional[ImageContext] = None):
        if isinstance(obj, ThreadInfo):
            return self.match_thread(obj, pos, length, ctx)
        if isinstance(obj, LzlInfo):
            return self.match_lzl(obj, pos, length, ctx)
        return self.match_post(obj, pos, length, ctx)

    def describe(self) -> str:
        return f"未知条件：{self.name}"

    def clone(self) -> "ConditionParam":
        return copy.deepcopy(self)

    # -- XML ---------------------------------------------------------------
    def _write_params(self, value: ET.Element) -> None:
        pass

    def write_xml(self, item: ET.Element) -> None:
        value = ET.SubElement(item, "value")
        xs.write_str(value, "Name", self.name)
        self._write_params(value)

    @classmethod
    def from_xml(cls, value: ET.Element) -> "ConditionParam":
        return cls()


# --------------------------------------------------------------------------
# Keyword condition
# --------------------------------------------------------------------------
class KeywordParam(ConditionParam):
    name = "关键词条件"

    RANGE_TITLE = 0
    RANGE_PREVIEW = 1
    RANGE_POST_CONTENT = 2
    RANGE_LZL_CONTENT = 3
    RANGE_AUTHOR = 4
    RANGE_ALL_CONTENT = 5
    RANGE_UID = 6
    RANGE_PORTRAIT = 7
    RANGE_TID = 8
    RANGE_CUSTOM_STATE = 9
    RANGE_IP_ADDRESS = 10

    RANGE_DESC = [
        "主题标题", "主题预览", "帖子内容", "楼中楼内容", "作者显示名",
        "所有内容", "作者名", "头像ID(Portirt)", "主题帖号(Tid)", "虚拟形象心情", "IP",
    ]

    def __init__(
        self,
        range: int = RANGE_ALL_CONTENT,
        not_: bool = False,
        include: bool = True,
        keyword: Optional[RegexText] = None,
    ):
        self.range = int(range)
        self.not_ = bool(not_)
        self.include = bool(include)
        self.keyword = keyword or RegexText()

    def clone(self) -> "KeywordParam":
        return KeywordParam(self.range, self.not_, self.include, self.keyword.clone())

    def describe(self) -> str:
        desc = self.RANGE_DESC[self.range] if 0 <= self.range < len(self.RANGE_DESC) else "未知范围"
        res = desc
        if self.not_:
            res += "不"
        res += "含有" if self.include else "匹配"
        res += '正则表达式"' if self.keyword.is_regex else '"'
        res += self.keyword.text
        res += '"'
        if self.keyword.ignore_case:
            res += "，忽略大小写"
        return res

    # -- XML ---------------------------------------------------------------
    @classmethod
    def from_xml(cls, value: ET.Element) -> "KeywordParam":
        return cls(
            range=xs.read_int(value, "Range", cls.RANGE_ALL_CONTENT, min_value=0, max_value=10),
            not_=xs.read_bool(value, "Not", False),
            include=xs.read_bool(value, "Include", True),
            keyword=RegexText.from_xml(value, "Keyword"),
        )

    def _write_params(self, value: ET.Element) -> None:
        xs.write_int(value, "Range", self.range)
        xs.write_bool(value, "Not", self.not_)
        xs.write_bool(value, "Include", self.include)
        self.keyword.to_xml(value, "Keyword")

    # -- matching ----------------------------------------------------------
    def _match_text(self, content: str, start_pos: int, pos: int, length: int):
        if self.include:
            res, p, l = self.keyword.includes(content)
            p += start_pos
        else:
            res = self.keyword.matches(content)
            p = start_pos
            l = len(content)
        if not self.not_:
            pos = p
            length = l
        if self.not_:
            res = not res
        return res, pos, length

    def match_thread(self, thread: ThreadInfo, pos: int, length: int, ctx=None):
        r = self.range
        c = thread.get_content()
        if r == self.RANGE_TITLE:
            start, content = 0, thread.title
        elif r == self.RANGE_PREVIEW:
            start, content = len(thread.title) + 2, thread.preview
        elif r == self.RANGE_AUTHOR:
            start, content = len(c) + 10, thread.author_show_name
        elif r == self.RANGE_ALL_CONTENT:
            start, content = 0, c
        elif r == self.RANGE_UID:
            start = len(c) + 10 + len(thread.author_show_name) + 5 + len(thread.author_level) + 8
            content = thread.author
        elif r == self.RANGE_PORTRAIT:
            start = (
                len(c) + 10 + len(thread.author_show_name) + 5 + len(thread.author_level) + 8
                + len(thread.author) + 17
            )
            content = thread.portrait
        elif r == self.RANGE_CUSTOM_STATE:
            start = (
                len(c) + 10 + len(thread.author_show_name) + 5 + len(thread.author_level) + 8
                + len(thread.author) + 17 + len(thread.portrait) + 9
            )
            content = thread.custom_state
        elif r == self.RANGE_TID:
            start = (
                len(c) + 10 + len(thread.author_show_name) + 5 + len(thread.author_level) + 8
                + len(thread.author) + 17 + len(thread.portrait) + 9
                + len(thread.custom_state) + 15
                + len(format_yyyymmdd_hhmmss(thread.timestamp)) + 8
            )
            content = thread.tid
        else:
            return False, pos, length
        return self._match_text(content, start, pos, length)

    def match_post(self, post: PostInfo, pos: int, length: int, ctx=None):
        r = self.range
        c = post.content
        if r == self.RANGE_POST_CONTENT:
            start, content = 0, c
        elif r == self.RANGE_AUTHOR:
            start, content = len(c) + 10, post.author_show_name
        elif r == self.RANGE_ALL_CONTENT:
            start, content = 0, c
        elif r == self.RANGE_UID:
            start = len(c) + 10 + len(post.author_show_name) + 5 + len(post.author_level) + 5 + len(post.floor) + 8
            content = post.author
        elif r == self.RANGE_PORTRAIT:
            start = (
                len(c) + 10 + len(post.author_show_name) + 5 + len(post.author_level) + 5
                + len(post.author_g_level) + 7 + len(post.floor) + 8 + len(post.author) + 17
            )
            content = post.portrait
        elif r == self.RANGE_CUSTOM_STATE:
            start = (
                len(c) + 10 + len(post.author_show_name) + 5 + len(post.author_level) + 5
                + len(post.author_g_level) + 7 + len(post.floor) + 8 + len(post.author) + 17
                + len(post.portrait) + 9
            )
            content = post.custom_state
        elif r == self.RANGE_IP_ADDRESS:
            start = (
                len(c) + 10 + len(post.author_show_name) + 5 + len(post.author_level) + 5
                + len(post.author_g_level) + 7 + len(post.floor) + 8 + len(post.author) + 17
                + len(post.portrait) + 9 + len(post.custom_state) + 5
            )
            content = post.ip_address
        elif r == self.RANGE_TID:
            start = (
                len(c) + 10 + len(post.author_show_name) + 5 + len(post.author_level) + 5
                + len(post.author_g_level) + 7 + len(post.floor) + 8 + len(post.author) + 17
                + len(post.portrait) + 9 + len(post.custom_state) + 15 + len(post.ip_address) + 5
                + len(format_yyyymmdd_hhmmss(post.timestamp)) + 8
            )
            content = post.tid
        else:
            return False, pos, length
        return self._match_text(content, start, pos, length)

    def match_lzl(self, lzl: LzlInfo, pos: int, length: int, ctx=None):
        r = self.range
        c = lzl.content
        if r == self.RANGE_LZL_CONTENT:
            start, content = 0, c
        elif r == self.RANGE_AUTHOR:
            start, content = len(c) + 10, lzl.author_show_name
        elif r == self.RANGE_ALL_CONTENT:
            start, content = 0, c
        elif r == self.RANGE_UID:
            start = len(c) + 7 + len(lzl.author_level) + 5 + len(lzl.floor) + 10 + len(lzl.author_show_name) + 8
            content = lzl.author
        elif r == self.RANGE_PORTRAIT:
            start = (
                len(c) + 7 + len(lzl.author_level) + 5 + len(lzl.author_g_level) + 7
                + len(lzl.floor) + 10 + len(lzl.author_show_name) + 8 + len(lzl.author) + 17
            )
            content = lzl.portrait
        elif r == self.RANGE_IP_ADDRESS:
            start = (
                len(c) + 7 + len(lzl.author_level) + 5 + len(lzl.author_g_level) + 7
                + len(lzl.floor) + 10 + len(lzl.author_show_name) + 8 + len(lzl.author) + 17
                + len(lzl.portrait) + 5
            )
            content = lzl.ip_address
        elif r == self.RANGE_TID:
            start = (
                len(c) + 7 + len(lzl.author_level) + 5 + len(lzl.author_g_level) + 7
                + len(lzl.floor) + 10 + len(lzl.author_show_name) + 8 + len(lzl.author) + 17
                + len(lzl.ip_address) + 5
            )
            content = lzl.tid
        else:
            # CUSTOM_STATE not supported for lzl in the C++ implementation
            return False, pos, length
        return self._match_text(content, start, pos, length)


# --------------------------------------------------------------------------
# Level condition
# --------------------------------------------------------------------------
class LevelParam(ConditionParam):
    name = "等级条件"
    LESS = 0
    GREATER = 1
    LEVEL = 0
    G_LEVEL = 1

    def __init__(self, operator: int = LESS, level: int = 1, level_type: int = LEVEL):
        self.operator = int(operator)
        self.level = int(level)
        self.level_type = int(level_type)

    def describe(self) -> str:
        op_desc = ["等级 <= ", "等级 >= "][self.operator]
        if self.level_type == self.LEVEL:
            return f"{op_desc}{self.level}"
        return f"成长{op_desc}{self.level}"

    @classmethod
    def from_xml(cls, value: ET.Element) -> "LevelParam":
        return cls(
            operator=xs.read_int(value, "Operator", cls.LESS, min_value=0, max_value=1),
            level=xs.read_int(value, "Level", 1, min_value=1, max_value=18),
            level_type=xs.read_int(value, "lType", cls.LEVEL, min_value=0, max_value=1),
        )

    def _write_params(self, value: ET.Element) -> None:
        xs.write_int(value, "Operator", self.operator)
        xs.write_int(value, "Level", self.level)
        xs.write_int(value, "lType", self.level_type)

    def _match_level(self, level_str: str, glevel_str: str, pos: int, length: int):
        if self.level_type == self.G_LEVEL:
            if glevel_str == "":
                return False, pos, length
            level = atoi(glevel_str)
        else:
            if level_str == "":
                return False, pos, length
            level = atoi(level_str)
        if self.operator == self.LESS:
            return level <= self.level, pos, length
        if self.operator == self.GREATER:
            return level >= self.level, pos, length
        return False, pos, length

    def match_thread(self, thread: ThreadInfo, pos, length, ctx=None):
        return self._match_level(thread.author_level, thread.author_g_level, pos, length)

    def match_post(self, post: PostInfo, pos, length, ctx=None):
        return self._match_level(post.author_level, post.author_g_level, pos, length)

    def match_lzl(self, lzl: LzlInfo, pos, length, ctx=None):
        return self._match_level(lzl.author_level, lzl.author_g_level, pos, length)


# --------------------------------------------------------------------------
# Time condition
# --------------------------------------------------------------------------
class TimeParam(ConditionParam):
    name = "时间条件"
    LESS = 0
    GREATER = 1
    TIME = 0
    DATE_TIME = 1

    def __init__(self, operator: int = GREATER, time: int = 0, time_type: int = DATE_TIME):
        self.operator = int(operator)
        self.time = int(time)
        self.time_type = int(time_type)

    def describe(self) -> str:
        op_desc = ["时间 <= ", "时间 >= "][self.operator]
        if self.time_type == self.DATE_TIME:
            return op_desc + format_datetime(self.time)
        return op_desc + format_clock(self.time)

    @classmethod
    def from_xml(cls, value: ET.Element) -> "TimeParam":
        return cls(
            operator=xs.read_int(value, "Operator", cls.GREATER, min_value=0, max_value=1),
            time=xs.read_int(value, "Time", 0),
            time_type=xs.read_int(value, "DT", cls.DATE_TIME, min_value=0, max_value=1),
        )

    def _write_params(self, value: ET.Element) -> None:
        xs.write_int(value, "Operator", self.operator)
        xs.write_int(value, "Time", self.time)
        xs.write_int(value, "DT", self.time_type)

    def _match_obj(self, obj: TBObject, pos, length):
        if obj.timestamp == 0:
            return False, pos, length
        if self.time_type == self.TIME:
            diff = get_time_diff_in_s(obj.timestamp, self.time)
            if self.operator == self.LESS:
                return diff >= 0, pos, length
            if self.operator == self.GREATER:
                return diff <= 0, pos, length
            return False, pos, length
        if self.operator == self.LESS:
            return obj.timestamp <= self.time, pos, length
        if self.operator == self.GREATER:
            return obj.timestamp >= self.time, pos, length
        return False, pos, length

    def match_thread(self, thread, pos, length, ctx=None):
        return self._match_obj(thread, pos, length)

    def match_post(self, post, pos, length, ctx=None):
        return self._match_obj(post, pos, length)

    def match_lzl(self, lzl, pos, length, ctx=None):
        return self._match_obj(lzl, pos, length)


# --------------------------------------------------------------------------
# Floor condition
# --------------------------------------------------------------------------
class FloorParam(ConditionParam):
    name = "楼层条件"
    LESS = 0
    EQUAL = 1
    GREATER = 2

    def __init__(self, operator: int = LESS, floor: int = 2):
        self.operator = int(operator)
        self.floor = int(floor)

    def describe(self) -> str:
        op_desc = ["楼层 <= ", "楼层 = ", "楼层 >= "][self.operator]
        return f"{op_desc}{self.floor}"

    @classmethod
    def from_xml(cls, value: ET.Element) -> "FloorParam":
        return cls(
            operator=xs.read_int(value, "Operator", cls.LESS, min_value=0, max_value=2),
            floor=xs.read_int(value, "Floor", 2, min_value=1),
        )

    def _write_params(self, value: ET.Element) -> None:
        xs.write_int(value, "Operator", self.operator)
        xs.write_int(value, "Floor", self.floor)

    def _match_floor(self, floor_str: str, pos, length):
        if floor_str == "":
            return False, pos, length
        fl = atoi(floor_str)
        if self.operator == self.LESS:
            return fl <= self.floor, pos, length
        if self.operator == self.EQUAL:
            return fl == self.floor, pos, length
        if self.operator == self.GREATER:
            return fl >= self.floor, pos, length
        return False, pos, length

    def match_thread(self, thread, pos, length, ctx=None):
        return False, pos, length

    def match_post(self, post, pos, length, ctx=None):
        return self._match_floor(post.floor, pos, length)

    def match_lzl(self, lzl, pos, length, ctx=None):
        return self._match_floor(lzl.floor, pos, length)


# --------------------------------------------------------------------------
# Image comparison helpers (ported from ImageCondition.cpp)
# --------------------------------------------------------------------------
def _image_equals(i1, i2) -> bool:
    import numpy as np

    if i1 is None or i2 is None:
        return False
    if i1.shape != i2.shape or i1.dtype != i2.dtype:
        return False
    return bool(np.array_equal(i1, i2))


def _get_psnr(i1, i2) -> float:
    import numpy as np

    if i1.shape[0] != i2.shape[0] or i1.shape[1] != i2.shape[1]:
        return 0.0
    diff = np.abs(i1.astype(np.float32) - i2.astype(np.float32))
    sse = float(np.sum(diff * diff))
    if sse <= 1e-10:
        return 999999.0
    mse = sse / float(i1.shape[0] * i1.shape[1] * i1.shape[2] if i1.ndim == 3 else i1.shape[0] * i1.shape[1])
    return 10.0 * math.log10((255.0 * 255.0) / mse)


def _get_mssim(i1, i2) -> float:
    import cv2
    import numpy as np

    if i1.shape[0] != i2.shape[0] or i1.shape[1] != i2.shape[1]:
        return 0.0
    c1, c2 = 6.5025, 58.5225
    try:
        I1 = i1.astype(np.float32)
        I2 = i2.astype(np.float32)
        I2_2 = I2 * I2
        I1_2 = I1 * I1
        I1_I2 = I1 * I2

        mu1 = cv2.GaussianBlur(I1, (11, 11), 1.5)
        mu2 = cv2.GaussianBlur(I2, (11, 11), 1.5)
        mu1_2 = mu1 * mu1
        mu2_2 = mu2 * mu2
        mu1_mu2 = mu1 * mu2

        sigma1_2 = cv2.GaussianBlur(I1_2, (11, 11), 1.5) - mu1_2
        sigma2_2 = cv2.GaussianBlur(I2_2, (11, 11), 1.5) - mu2_2
        sigma12 = cv2.GaussianBlur(I1_I2, (11, 11), 1.5) - mu1_mu2

        t1 = 2 * mu1_mu2 + c1
        t2 = 2 * sigma12 + c2
        t3 = t1 * t2
        t1 = mu1_2 + mu2_2 + c1
        t2 = sigma1_2 + sigma2_2 + c2
        t1 = t1 * t2
        ssim_map = t3 / t1
        return float(cv2.mean(ssim_map)[0])
    except Exception:
        return 0.0


def _template_match(image, templ) -> float:
    import cv2

    if image is None or templ is None:
        return 999999.0
    if image.shape[1] < templ.shape[1] or image.shape[0] < templ.shape[0]:
        return 999999.0
    res = cv2.matchTemplate(image, templ, cv2.TM_SQDIFF_NORMED)
    min_val, _, _, _ = cv2.minMaxLoc(res)
    return float(min_val)


class ImageParam(ConditionParam):
    name = "图片条件"
    EQUAL = 0
    PSNR = 1
    SSIM = 2
    MATCH_TEMPLATE = 3

    def __init__(
        self,
        path: str = "",
        algorithm: int = PSNR,
        ignore_size: bool = False,
        threshold: float = 35.0,
    ):
        self.path = path
        self.algorithm = int(algorithm)
        self.ignore_size = bool(ignore_size)
        self.threshold = float(threshold)
        self._loaded_path: Optional[str] = None
        self._loaded_mtime: Optional[float] = None
        self._image: Any = None  # processed (grayscale for non-EQUAL)

    # -- image loading -----------------------------------------------------
    def update_image(self, base_dirs: Optional[list[str]] = None) -> None:
        """Load and preprocess the reference image (CImageCondition::UpdateImage)."""
        self._image = None
        self._loaded_path = self.path
        self._loaded_mtime = None
        if not self.path:
            return
        candidates = [self.path]
        if not os.path.isabs(self.path):
            for d in base_dirs or []:
                candidates.append(os.path.join(d, self.path))
        path = None
        for c in candidates:
            if os.path.isfile(c):
                path = c
                break
        if path is None:
            return
        try:
            import cv2

            img = cv2.imread(path, cv2.IMREAD_COLOR)
            if img is None:
                return
            if self.algorithm != self.EQUAL:
                img = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            self._image = img
            self._loaded_mtime = os.path.getmtime(path)
        except Exception:
            self._image = None

    def _get_image(self, base_dirs: Optional[list[str]] = None):
        # reload if the file changed (mirrors C++ reloading on load/change)
        if self._image is None:
            self.update_image(base_dirs)
        elif self.path and os.path.isfile(self.path):
            try:
                if os.path.getmtime(self.path) != self._loaded_mtime:
                    self.update_image(base_dirs)
            except OSError:
                pass
        return self._image

    # -- description -------------------------------------------------------
    def describe(self) -> str:
        res = f'含有图片"{self.path}"，'
        if self.algorithm == self.EQUAL:
            tmp = "完全相等"
        elif self.algorithm == self.PSNR:
            tmp = f"PSNR > {self.threshold:.5f}" + ("，忽略尺寸" if self.ignore_size else "")
        elif self.algorithm == self.SSIM:
            tmp = f"SSIM > {self.threshold:.5f}" + ("，忽略尺寸" if self.ignore_size else "")
        elif self.algorithm == self.MATCH_TEMPLATE:
            tmp = f"模板匹配最小差异 < {self.threshold:.5f}"
        else:
            tmp = ""
        return res + tmp

    @classmethod
    def from_xml(cls, value: ET.Element) -> "ImageParam":
        param = cls(
            path=xs.read_str(value, "Path", ""),
            algorithm=xs.read_int(value, "Algorithm", cls.PSNR, min_value=0, max_value=3),
            ignore_size=xs.read_bool(value, "IgnoreSize", False),
            threshold=xs.read_double(value, "Threshold", 35.0),
        )
        return param

    def _write_params(self, value: ET.Element) -> None:
        xs.write_str(value, "Path", self.path)
        xs.write_int(value, "Algorithm", self.algorithm)
        xs.write_bool(value, "IgnoreSize", self.ignore_size)
        xs.write_double(value, "Threshold", self.threshold)

    # -- matching ----------------------------------------------------------
    def _compare_image(self, img) -> float:
        param_img = self._image
        if param_img is None or img is None:
            return -1.0
        if self.algorithm == self.EQUAL:
            return 1.0 if _image_equals(img, param_img) else 0.0
        if param_img.shape[1] < 30 or img.shape[1] < 30:
            return -2.0
        try:
            import cv2

            if img.ndim == 3:
                gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            else:
                gray = img
            resized_param_img = param_img
            if self.ignore_size and self.algorithm in (self.PSNR, self.SSIM):
                if param_img.shape[0] * param_img.shape[1] < gray.shape[0] * gray.shape[1]:
                    # downscale target to reference size (same effective behaviour as C++)
                    gray = cv2.resize(gray, (param_img.shape[1], param_img.shape[0]))
                else:
                    # NOTE: the C++ code resizes the reference to its own size here
                    # (a no-op), so mismatched sizes yield 0 for PSNR/SSIM.  Ported as-is.
                    resized_param_img = cv2.resize(
                        param_img, (param_img.shape[1], param_img.shape[0])
                    )
            if self.algorithm == self.PSNR:
                return _get_psnr(gray, resized_param_img)
            if self.algorithm == self.SSIM:
                return _get_mssim(gray, resized_param_img)
            if self.algorithm == self.MATCH_TEMPLATE:
                return _template_match(gray, param_img)
            return -3.0
        except Exception:
            return -1.0

    def _match_obj(self, obj: TBObject, pos, length, ctx: Optional[ImageContext]):
        base_dirs = getattr(ctx, "base_dirs", None) if ctx is not None else None
        param_img = self._get_image(base_dirs)
        if param_img is None:
            return False, pos, length
        urls = obj.get_image_urls(ignore_portrait=False)
        for url in urls:
            img = ctx.get_image(url) if ctx is not None else None
            if img is None:
                continue
            cmp_res = self._compare_image(img)
            if cmp_res < 0.0:
                continue
            if self.algorithm == self.EQUAL:
                ok = cmp_res > 0.99
            elif self.algorithm in (self.PSNR, self.SSIM):
                ok = cmp_res > self.threshold
            elif self.algorithm == self.MATCH_TEMPLATE:
                ok = cmp_res < self.threshold
            else:
                ok = False
            if ok:
                return True, pos, length
        return False, pos, length

    def match_thread(self, thread, pos, length, ctx=None):
        return self._match_obj(thread, pos, length, ctx)

    def match_post(self, post, pos, length, ctx=None):
        return self._match_obj(post, pos, length, ctx)

    def match_lzl(self, lzl, pos, length, ctx=None):
        return self._match_obj(lzl, pos, length, ctx)


# --------------------------------------------------------------------------
# Image content condition
# --------------------------------------------------------------------------
class ImgContentParam(ConditionParam):
    name = "图片内容条件"
    IMG_TYPE = 0
    QR_CODE = 1

    def __init__(
        self,
        content_type: int = IMG_TYPE,
        not_: bool = False,
        include: bool = True,
        ignore_portrait: bool = True,
        keyword: Optional[RegexText] = None,
    ):
        self.content_type = int(content_type)
        self.not_ = bool(not_)
        self.include = bool(include)
        self.ignore_portrait = bool(ignore_portrait)
        self.keyword = keyword or RegexText()

    def clone(self) -> "ImgContentParam":
        return ImgContentParam(
            self.content_type, self.not_, self.include, self.ignore_portrait, self.keyword.clone()
        )

    def describe(self) -> str:
        range_desc = ["图片文件头 ", "二维码识别结果 "][self.content_type]
        res = range_desc
        if self.not_:
            res += "不"
        res += "含有" if self.include else "匹配"
        res += '正则表达式"' if self.keyword.is_regex else '"'
        res += self.keyword.text
        res += '"'
        if self.keyword.ignore_case:
            res += "，忽略大小写"
        return res

    @classmethod
    def from_xml(cls, value: ET.Element) -> "ImgContentParam":
        return cls(
            content_type=xs.read_int(value, "Type", cls.IMG_TYPE, min_value=0, max_value=1),
            not_=xs.read_bool(value, "Not", False),
            include=xs.read_bool(value, "Include", True),
            ignore_portrait=xs.read_bool(value, "IgPorti", True),
            keyword=RegexText.from_xml(value, "Keyword"),
        )

    def _write_params(self, value: ET.Element) -> None:
        xs.write_int(value, "Type", self.content_type)
        xs.write_bool(value, "Not", self.not_)
        xs.write_bool(value, "Include", self.include)
        xs.write_bool(value, "IgPorti", self.ignore_portrait)
        self.keyword.to_xml(value, "Keyword")

    def _match_obj(self, obj: TBObject, pos, length, ctx: Optional[ImageContext]):
        if ctx is None:
            return False, pos, length
        urls = obj.get_image_urls(ignore_portrait=self.ignore_portrait)
        rec_result = ""
        for url in urls:
            if self.content_type == self.IMG_TYPE:
                content = ctx.get_img_head(url)
                if content == "" or len(content) > 3:
                    from ..utils import html_escape

                    ctx.log(
                        f'<font color=red> 图片文件头获取失败，稍后重试 </font>{html_escape(url)} '
                        f'文件头："{html_escape(content)}"'
                    )
                    continue
                rec_result += "\r\n图片文件头：" + content
            elif self.content_type == self.QR_CODE:
                ok, content = ctx.qr_scan(url)
                if not ok:
                    from ..utils import html_escape

                    ctx.log(
                        f"<font color=red> 图片处理失败，稍后重试 </font>{html_escape(url)}, {self.content_type}"
                    )
                    continue
                rec_result += "\r\n二维码识别：" + content
            else:
                return False, pos, length

            if self.include:
                res, _, _ = self.keyword.includes(content)
            else:
                res = self.keyword.matches(content)
            if self.not_:
                res = not res
            if res:
                obj.attached_info += rec_result
                return True, pos, length
        return False, pos, length

    def match_thread(self, thread, pos, length, ctx=None):
        return self._match_obj(thread, pos, length, ctx)

    def match_post(self, post, pos, length, ctx=None):
        return self._match_obj(post, pos, length, ctx)

    def match_lzl(self, lzl, pos, length, ctx=None):
        return self._match_obj(lzl, pos, length, ctx)


# --------------------------------------------------------------------------
# Unknown condition (preserves raw XML like CDefaultConditionParam)
# --------------------------------------------------------------------------
class UnknownCondition(ConditionParam):
    def __init__(self, name: str, raw_element: Optional[ET.Element] = None):
        self.name = name
        self.raw_element = copy.deepcopy(raw_element) if raw_element is not None else None

    def describe(self) -> str:
        return f"未知条件：{self.name}"

    def write_xml(self, item: ET.Element) -> None:
        if self.raw_element is not None:
            item.append(copy.deepcopy(self.raw_element))
        else:
            super().write_xml(item)


# --------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------
CONDITION_TYPES: dict[str, type[ConditionParam]] = {
    KeywordParam.name: KeywordParam,
    LevelParam.name: LevelParam,
    TimeParam.name: TimeParam,
    ImageParam.name: ImageParam,
    ImgContentParam.name: ImgContentParam,
    FloorParam.name: FloorParam,
}


def condition_from_xml(item: ET.Element) -> ConditionParam:
    value = item.find("value")
    if value is None:
        return UnknownCondition("")
    name = xs.read_str(value, "Name", "")
    cls = CONDITION_TYPES.get(name)
    if cls is None:
        return UnknownCondition(name, value)
    return cls.from_xml(value)


def condition_to_xml(param: ConditionParam, item: ET.Element) -> None:
    param.write_xml(item)


# --------------------------------------------------------------------------
# Rules
# --------------------------------------------------------------------------
class Rule:
    """CRule: a named list of conditions (logical AND)."""

    def __init__(self, name: str = "", conditions: Optional[list[ConditionParam]] = None):
        self.name = name
        self.conditions: list[ConditionParam] = list(conditions or [])

    def clone(self) -> "Rule":
        return copy.deepcopy(self)

    def match(self, obj: TBObject, image_ctx: Optional[ImageContext] = None) -> tuple[bool, int, int]:
        if not self.conditions:
            return False, 0, 0
        pos, length = 0, 0
        for cond in self.conditions:
            ok, pos, length = cond.match(obj, pos, length, image_ctx)
            if not ok:
                return False, pos, length
        return True, pos, length

    def describe(self) -> str:
        if not self.conditions:
            return "(无条件)"
        return " 且 ".join(c.describe() for c in self.conditions)

    # -- XML ---------------------------------------------------------------
    def write_xml(self, item: ET.Element) -> None:
        """Write ``<item><value><Name>..</Name><Conditions>..</Conditions></value></item>``."""
        value = ET.SubElement(item, "value")
        xs.write_str(value, "Name", self.name)
        conditions_node = ET.SubElement(value, "Conditions")
        for cond in self.conditions:
            cond_item = ET.SubElement(conditions_node, "item")
            cond.write_xml(cond_item)

    @classmethod
    def read_from_value(cls, value: ET.Element) -> "Rule":
        rule = cls(name=xs.read_str(value, "Name", ""))
        conditions_node = value.find("Conditions")
        if conditions_node is not None:
            for cond_item in conditions_node.findall("item"):
                rule.conditions.append(condition_from_xml(cond_item))
        return rule


class IllegalRule(Rule):
    """CIllegalRule."""

    def __init__(
        self,
        name: str = "",
        conditions: Optional[list[ConditionParam]] = None,
        force_to_confirm: bool = False,
        delete_if_is_lz: bool = False,
        trig_count: int = 0,
    ):
        super().__init__(name, conditions)
        self.force_to_confirm = bool(force_to_confirm)
        self.delete_if_is_lz = bool(delete_if_is_lz)
        self.trig_count = int(trig_count)

    def clone(self) -> "IllegalRule":
        return copy.deepcopy(self)

    # -- XML ---------------------------------------------------------------
    def write_xml(self, item: ET.Element) -> None:
        value = ET.SubElement(item, "value")
        xs.write_str(value, "Name", self.name)
        conditions_node = ET.SubElement(value, "Conditions")
        for cond in self.conditions:
            cond_item = ET.SubElement(conditions_node, "item")
            cond.write_xml(cond_item)
        xs.write_bool(value, "ForceToConfirm", self.force_to_confirm)
        xs.write_bool(value, "AceDel", self.delete_if_is_lz)
        xs.write_int(value, "TrigCount", self.trig_count)

    @classmethod
    def read_from_value(cls, value: ET.Element) -> "IllegalRule":
        rule = cls(name=xs.read_str(value, "Name", ""))
        conditions_node = value.find("Conditions")
        if conditions_node is not None:
            for cond_item in conditions_node.findall("item"):
                rule.conditions.append(condition_from_xml(cond_item))
        rule.force_to_confirm = xs.read_bool(value, "ForceToConfirm", False)
        rule.delete_if_is_lz = xs.read_bool(value, "AceDel", False)
        rule.trig_count = xs.read_int(value, "TrigCount", 0)
        return rule


def read_rule_list(option_node: Optional[ET.Element], rule_cls):
    """Read ``<item><value>...</value></item>`` list of rules."""
    result = []
    if option_node is None:
        return result
    for item in option_node.findall("item"):
        value = item.find("value")
        if value is None:
            continue
        result.append(rule_cls.read_from_value(value))
    return result


def write_rule_list(parent: ET.Element, option_name: str, rules) -> ET.Element:
    option_node = ET.SubElement(parent, option_name)
    for rule in rules:
        item = ET.SubElement(option_node, "item")
        rule.write_xml(item)
    return option_node
