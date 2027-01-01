"""Data models mirroring Include/TiebaClawer.h and TBMOperate.h."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Optional

from .utils import (
    AUTHOR_PORTRAIT_URL_PREFIX,
    AUTHOR_PORTRAIT_URL_PREFIX_BIG,
    get_portrait_from_string,
)

# Image URL extraction regexes from TBMCoreImageHelper.cpp
_THREAD_IMG_REG = re.compile(r'<img .*?bpic="(.*?)".*?/>')
_POST_IMG_REG = re.compile(r'<img .*?class="(BDE_Image|j_user_sign)".*?src="(.*?)".*?>')


class ObjType(IntEnum):
    THREAD = 0
    POST = 1
    LZL = 2


# Rule types (TBMCoreGlobal.h)
RULE_TYPE_ILLEGA_RULE = 0
RULE_TYPE_BLACK_LIST = 1
RULE_TYPE_DELETE_ONLY = 2
RULE_TYPE_BAN_DIRECTLY = 3
RULE_TYPE_IGNORE_TID = 4
RULE_TYPE_IGNORE_POR = 5
RULE_TYPE_CHECK_D2F = 16
RULE_TYPE_ILLEGA_RULE_DEL_LZ = 32
RULE_TYPE_ILLEGA_RULE_CANCEL_DEL_LZ = 33


@dataclass
class TBObject:
    type: ObjType = ObjType.THREAD
    raw_data: str = ""
    tid: str = ""
    author: str = ""                 # user name (username / user_id)
    author_show_name: str = ""       # display name (nickname when available)
    author_id: str = ""              # author id used for defriend (usually same as author)
    author_g_level: str = ""         # growth level
    author_portrait_url: str = ""
    custom_state: str = ""
    ip_address: str = ""
    is_tid_author: bool = False
    timestamp: int = 0
    attached_info: str = ""

    # ---- helpers ---------------------------------------------------------
    @property
    def portrait(self) -> str:
        return get_portrait_from_string(self.author_portrait_url)

    def get_content(self) -> str:
        raise NotImplementedError

    def get_image_urls(self, ignore_portrait: bool = False, big_portrait: bool = False) -> list[str]:
        """Port of GetImageUrls()."""
        urls: list[str] = []
        if self.type == ObjType.THREAD:
            preview = getattr(self, "preview", "")
            for m in _POST_IMG_REG.finditer(preview):
                urls.append(m.group(2))
        else:
            content = self.get_content()
            for m in _POST_IMG_REG.finditer(content):
                urls.append(m.group(2))
        if self.author_portrait_url and not ignore_portrait:
            if big_portrait:
                urls.append(
                    self.author_portrait_url.replace(
                        AUTHOR_PORTRAIT_URL_PREFIX, AUTHOR_PORTRAIT_URL_PREFIX_BIG
                    )
                )
            else:
                urls.append(self.author_portrait_url)
        return urls


@dataclass
class ThreadInfo(TBObject):
    type: ObjType = field(default=ObjType.THREAD, init=False)
    reply: int = 0
    title: str = ""
    author_level: str = ""
    preview: str = ""
    last_author: str = ""
    fid: int = 0
    page_count: int = 1

    def get_content(self) -> str:
        return self.title + "\r\n" + self.preview


@dataclass
class PostInfo(TBObject):
    type: ObjType = field(default=ObjType.POST, init=False)
    pid: str = ""
    floor: str = ""
    author_level: str = ""
    content: str = ""

    def get_content(self) -> str:
        return self.content


@dataclass
class LzlInfo(TBObject):
    type: ObjType = field(default=ObjType.LZL, init=False)
    cid: str = ""
    floor: str = ""
    author_level: str = ""
    content: str = ""

    def get_content(self) -> str:
        return self.content


@dataclass
class UserInfo:
    """Black-list rule entry (CUserInfo)."""

    uid: str = ""
    portrait: str = ""
    trig_count: int = 0
    note: str = ""
    day2_free: str = ""

    def match(self, uid: str, portrait: str) -> bool:
        """Port of CUserInfo::Match: portrait takes priority when set."""
        if self.portrait:
            return self.portrait == portrait
        if self.uid:
            return self.uid == uid
        return False

    def match_object(self, obj: TBObject) -> bool:
        return self.match(obj.author, obj.portrait)


@dataclass
class Operation:
    """Queued operation (C++ ``Operation`` in TBMOperate.h)."""

    obj: TBObject
    title: str = ""
    rule_name: str = ""
    rule_type: int = RULE_TYPE_ILLEGA_RULE
    force_to_confirm: bool = False
    pos: int = 0
    length: int = 0
    is_delete_thread: bool = False
    is_bl_user: bool = False
    confirm_queue_left: int = 0
    rule_break_count: int = 0
    created_at: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        # Port of the C++ Operation constructor: 联动删除 is encoded as
        # RULE_TYPE_ILLEGA_RULE_DEL_LZ on the wire and normalised here.
        if self.rule_type == RULE_TYPE_ILLEGA_RULE_DEL_LZ:
            self.rule_type = RULE_TYPE_ILLEGA_RULE
            self.is_delete_thread = True
        self.is_delete_thread = bool(self.is_delete_thread)
        self.is_bl_user = bool(self.is_bl_user)
        self.force_to_confirm = bool(self.force_to_confirm)

    def clone(self) -> "Operation":
        import copy

        return copy.deepcopy(self)


# 校验封禁状态 (D2F) markers, kept identical to Include/TiebaOperate.h so the
# d2f column in blacklist XML stays readable by the C++ build.
D2F_RET_ADDED = "[校验中]"
D2F_RET_TIME_OUT = "[超时]"
D2F_RET_ERROR = "[百度抽风/参数错误]"
D2F_RET_NORMAL = "[正常]"
D2F_RET_BAN = "[全吧封禁] 剩:"
D2F_RET_DELETE = "[账号注销,回复不消失]"
D2F_TAG_NEXT = "[校验TAG]"
D2F_TAG_TIME = " [校验:%s]"

D2F_INT_TIME_OUT = -1
D2F_INT_ERROR = -2
D2F_INT_DELETE = -3


@dataclass
class ForumCache:
    """CforumCache."""

    forum_id: str = ""
    forum_name: str = ""
    user_name: str = ""
    cache_time: int = field(default_factory=lambda: int(time.time()))


@dataclass
class ScanResultStats:
    threads_scanned: int = 0
    posts_scanned: int = 0
    lzls_scanned: int = 0
    matched: int = 0
    no_new_reply: bool = True
