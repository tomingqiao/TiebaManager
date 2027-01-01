"""Small helpers ported from Helper/StringHelper.cpp."""

from __future__ import annotations

import datetime as _dt
import re
import urllib.parse
from typing import Optional

AUTHOR_PORTRAIT_LEFT = "/portrait/item/"
AUTHOR_PORTRAIT_RIGHT = "?t="
AUTHOR_PORTRAIT_URL_PREFIX = "http://tb.himg.baidu.com/sys/portrait/item/"
AUTHOR_PORTRAIT_URL_PREFIX_BIG = "http://tb.himg.baidu.com/sys/portraith/item/"


# --------------------------------------------------------------------------
# C-style numeric parsing / formatting
# --------------------------------------------------------------------------
_INT_RE = re.compile(r"^\s*([+-]?\d+)")


def atoi(value: object, default: int = 0) -> int:
    """Mimic C ``atoi`` / MFC ``_ttoi``."""
    if value is None:
        return default
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    m = _INT_RE.match(str(value))
    if not m:
        return default
    try:
        return int(m.group(1))
    except ValueError:
        return default


def atof(value: object, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        m = re.match(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)", str(value))
        if m:
            try:
                return float(m.group(1))
            except ValueError:
                pass
        return default


def format_float(value: float) -> str:
    """Equivalent of sprintf("%f", value) used by the C++ config writer."""
    return f"{float(value):.6f}"


# --------------------------------------------------------------------------
# HTML helpers
# --------------------------------------------------------------------------
def html_escape(src: str) -> str:
    """Port of HTMLEscape (note: spaces become &nbsp;)."""
    return (
        str(src)
        .replace("&", "&amp;")
        .replace(" ", "&nbsp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def get_string_before(src: str, right: str, start_pos: int = 0) -> str:
    """Port of C++ ``GetStringBefore``: empty string when ``right`` is absent."""
    right_pos = src.find(right, start_pos)
    if right_pos == -1:
        return ""
    return src[:right_pos]


def get_string_between(src: str, left: str, right: str, start_pos: int = 0) -> str:
    left_pos = src.find(left, start_pos)
    if left_pos == -1:
        return ""
    left_pos += len(left)
    right_pos = src.find(right, left_pos)
    if right_pos == -1:
        return ""
    return src[left_pos:right_pos]


def get_string_between2(src: str, left: str, right: str, start_pos: int = 0) -> str:
    left_pos = src.find(left, start_pos)
    if left_pos == -1:
        return ""
    right_pos = src.find(right, left_pos + len(left))
    if right_pos == -1:
        return ""
    right_pos += len(right)
    return src[left_pos:right_pos]


def get_string_after(src: str, left: str, start_pos: int = 0) -> str:
    left_pos = src.find(left, start_pos)
    if left_pos == -1:
        return ""
    left_pos += len(left)
    return src[left_pos:]


def get_portrait_from_string(src: str) -> str:
    """Port of GetPortraitFromString (handles 3 historical formats)."""
    if not src:
        return ""
    tmp = get_string_between(src, AUTHOR_PORTRAIT_LEFT, AUTHOR_PORTRAIT_RIGHT)
    if tmp == "":
        tmp = get_string_after(src, AUTHOR_PORTRAIT_LEFT)
        if tmp == "":
            if src.find(AUTHOR_PORTRAIT_LEFT) == -1:
                tmp = src
    return tmp


def encode_uri_component(src: str) -> str:
    """Equivalent of JavaScript encodeURIComponent."""
    return urllib.parse.quote(str(src), safe="-_.!~*'()")


# --------------------------------------------------------------------------
# Time helpers
# --------------------------------------------------------------------------
def get_local_tm(timestamp: int) -> _dt.datetime:
    return _dt.datetime.fromtimestamp(int(timestamp))


def format_yyyymmdd(timestamp: Optional[int] = None) -> str:
    """``%y-%m-%d`` in C++ strftime terms -> actually full year-%m-%d."""
    dt = _dt.datetime.now() if timestamp is None else _dt.datetime.fromtimestamp(int(timestamp))
    return f"{dt.year:02d}-{dt.month:02d}-{dt.day:02d}"


def format_yyyymmdd_hhmmss(timestamp: Optional[int] = None) -> str:
    dt = _dt.datetime.now() if timestamp is None else _dt.datetime.fromtimestamp(int(timestamp))
    return (
        f"{dt.year:02d}-{dt.month:02d}-{dt.day:02d} "
        f"{dt.hour:02d}:{dt.minute:02d}:{dt.second:02d}"
    )


def format_clock(timestamp: int) -> str:
    dt = _dt.datetime.fromtimestamp(int(timestamp))
    return f"{dt.hour:02d}:{dt.minute:02d}:{dt.second:02d}"


def format_datetime(timestamp: int) -> str:
    dt = _dt.datetime.fromtimestamp(int(timestamp))
    return (
        f"{dt.year:02d}-{dt.month:02d}-{dt.day:02d} "
        f"{dt.hour:02d}:{dt.minute:02d}:{dt.second:02d}"
    )


def get_time_diff_in_s(time_1: int, time_2: int) -> int:
    """Port of GetTimeDiffInS: difference of time-of-day in seconds (t2 - t1)."""
    tm1 = _dt.datetime.fromtimestamp(int(time_1))
    tm2 = _dt.datetime.fromtimestamp(int(time_2))
    return (
        (tm2.hour - tm1.hour) * 3600
        + (tm2.minute - tm1.minute) * 60
        + (tm2.second - tm1.second)
    )


# --------------------------------------------------------------------------
# RegexText (port of StringHelper.h RegexText + StringIncludes/StringMatchs)
# --------------------------------------------------------------------------
class RegexText:
    """Text or regular expression, compatible with the C++ ``RegexText``."""

    __slots__ = ("text", "is_regex", "ignore_case", "error", "_compiled")

    def __init__(self, text: str = "", is_regex: bool = False, ignore_case: bool = False):
        self.text = text or ""
        self.is_regex = bool(is_regex)
        self.ignore_case = bool(ignore_case)
        self.error: Optional[str] = None
        self._compiled: Optional[re.Pattern[str]] = None
        self._compile()

    def _compile(self) -> None:
        self._compiled = None
        self.error = None
        if not self.is_regex:
            return
        flags = re.IGNORECASE if self.ignore_case else 0
        try:
            self._compiled = re.compile(self.text, flags)
        except re.error as exc:  # invalid regex -> behaves like C++ (message box, no match)
            self.error = str(exc)

    def set(self, text: str, is_regex: bool = False, ignore_case: bool = False) -> None:
        self.text = text or ""
        self.is_regex = bool(is_regex)
        self.ignore_case = bool(ignore_case)
        self._compile()

    def clone(self) -> "RegexText":
        return RegexText(self.text, self.is_regex, self.ignore_case)

    # -- reading / writing -------------------------------------------------
    @classmethod
    def from_xml(cls, parent, name: str) -> "RegexText":
        node = parent.find(name)
        if node is None:
            return cls()
        from .config.xmlstore import read_bool, read_str

        return cls(
            text=read_str(node, "Text", ""),
            is_regex=read_bool(node, "IsRegex", False),
            ignore_case=read_bool(node, "IgnoreCase", False),
        )

    def to_xml(self, parent, name: str):
        from .config.xmlstore import new_child, write_bool, write_str

        node = new_child(parent, name)
        write_bool(node, "IsRegex", self.is_regex)
        write_bool(node, "IgnoreCase", self.ignore_case)
        write_str(node, "Text", self.text)
        return node

    # -- matching ----------------------------------------------------------
    def includes(self, s: str) -> tuple[bool, int, int]:
        """Port of StringIncludes(str, RegexText, &pos, &length)."""
        if self.is_regex:
            if self._compiled is None:
                return False, 0, 0
            try:
                m = self._compiled.search(s)
            except re.error:
                return False, 0, 0
            if not m:
                return False, 0, 0
            return True, m.start(), m.end() - m.start()
        if self.ignore_case:
            hay = s.lower()
            needle = self.text.lower()
        else:
            hay = s
            needle = self.text
        if needle == "":
            # CString::Find("") returns 0
            return True, 0, 0
        pos = hay.find(needle)
        if pos == -1:
            return False, 0, 0
        return True, pos, len(self.text)

    def matches(self, s: str) -> bool:
        """Port of StringMatchs(str, RegexText) (full-string match)."""
        if self.is_regex:
            if self._compiled is None:
                return False
            try:
                return self._compiled.fullmatch(s) is not None
            except re.error:
                return False
        if self.ignore_case:
            return s.lower() == self.text.lower()
        return s == self.text

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        kind = "regex" if self.is_regex else "text"
        return f"RegexText({self.text!r}, {kind}, ignore_case={self.ignore_case})"
