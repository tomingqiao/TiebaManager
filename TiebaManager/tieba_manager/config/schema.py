"""Configuration objects with XML layout compatible with the C++ version.

Class <-> C++ class mapping:
    GlobalConfig  <-> CGlobalConfig   (options.xml)
    UserConfig    <-> CUserConfig     (User/<name>/options.xml)
    CookieConfig  <-> CCookieConfig   (User/<name>/ck.xml)
    UserCache     <-> CUserCache      (User/<name>/cache.xml)
    PlanConfig    <-> CPlan           (Option/<plan>.xml)
"""

from __future__ import annotations

import copy
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from ..models import ForumCache, UserInfo
from ..utils import RegexText
from . import xmlstore as xs

if TYPE_CHECKING:  # pragma: no cover - avoid circular import at runtime
    from ..core.rules import IllegalRule, Rule


# ==========================================================================
# Global config (root <Global>)
# ==========================================================================
@dataclass
class GlobalConfig:
    first_run: bool = True
    current_user: str = "[NULL]"
    auto_update: bool = True
    scan_page: str = "1"
    theme: str = "light"
    forum_cache: list[ForumCache] = field(default_factory=list)

    @classmethod
    def load(cls, path: str | os.PathLike[str]) -> "GlobalConfig":
        cfg = cls()
        root = xs.load_root(path, "Global")
        if root is None:
            return cfg
        cfg.first_run = xs.read_bool(root, "FirstRun", True)
        cfg.current_user = xs.read_str(root, "UserName", "[NULL]")
        cfg.auto_update = xs.read_bool(root, "AutoUpdate", True)
        cfg.scan_page = xs.read_str(root, "ScanPage", "1")
        cfg.theme = xs.read_str(root, "Theme", "light") or "light"
        cfg.forum_cache = []
        fc_node = root.find("ForumCache")
        if fc_node is not None:
            for item in fc_node.findall("item"):
                value = item.find("value")
                if value is None:
                    continue
                cfg.forum_cache.append(
                    ForumCache(
                        forum_id=xs.read_str(value, "ForumID", ""),
                        forum_name=xs.read_str(value, "ForumName", ""),
                        user_name=xs.read_str(value, "UserName", ""),
                        cache_time=xs.read_int(value, "CacheTime", 0),
                    )
                )
        return cfg

    def save(self, path: str | os.PathLike[str]) -> bool:
        root = xs.new_document("Global")
        xs.write_bool(root, "FirstRun", self.first_run)
        xs.write_str(root, "UserName", self.current_user)
        xs.write_bool(root, "AutoUpdate", self.auto_update)
        xs.write_str(root, "ScanPage", self.scan_page)
        xs.write_str(root, "Theme", self.theme or "light")
        fc_node = ET.SubElement(root, "ForumCache")
        for fc in self.forum_cache:
            item = ET.SubElement(fc_node, "item")
            value = ET.SubElement(item, "value")
            xs.write_str(value, "ForumID", fc.forum_id)
            xs.write_str(value, "ForumName", fc.forum_name)
            xs.write_str(value, "UserName", fc.user_name)
            xs.write_int(value, "CacheTime", fc.cache_time)
        return xs.save_root(root, path)

    def find_forum_cache(self, user_name: str, forum_name: str) -> Optional[ForumCache]:
        for fc in self.forum_cache:
            if fc.user_name == user_name and fc.forum_name == forum_name and fc.forum_id:
                return fc
        return None

    def put_forum_cache(self, forum_id: str, forum_name: str, user_name: str) -> None:
        import time

        for fc in self.forum_cache:
            if fc.user_name == user_name and fc.forum_name == forum_name:
                fc.forum_id = forum_id
                fc.cache_time = int(time.time())
                return
        self.forum_cache.append(ForumCache(forum_id, forum_name, user_name, int(time.time())))


# ==========================================================================
# Per user config (root <User>)
# ==========================================================================
@dataclass
class UserConfig:
    plan: str = "默认"
    forum_name: str = ""

    @classmethod
    def load(cls, path: str | os.PathLike[str]) -> "UserConfig":
        cfg = cls()
        root = xs.load_root(path, "User")
        if root is None:
            return cfg
        cfg.plan = xs.read_str(root, "Plan", "默认")
        cfg.forum_name = xs.read_str(root, "ForumName", "")
        return cfg

    def save(self, path: str | os.PathLike[str]) -> bool:
        root = xs.new_document("User")
        xs.write_str(root, "Plan", self.plan)
        xs.write_str(root, "ForumName", self.forum_name)
        return xs.save_root(root, path)


# ==========================================================================
# Cookie (root <Cookie>)
# ==========================================================================
@dataclass
class CookieConfig:
    cookie: str = ""

    @classmethod
    def load(cls, path: str | os.PathLike[str]) -> "CookieConfig":
        cfg = cls()
        root = xs.load_root(path, "Cookie")
        if root is None:
            return cfg
        cfg.cookie = xs.read_str(root, "Cookie", "")
        return cfg

    def save(self, path: str | os.PathLike[str]) -> bool:
        root = xs.new_document("Cookie")
        xs.write_str(root, "Cookie", self.cookie)
        return xs.save_root(root, path)


# ==========================================================================
# User cache (root <Cache>)
# ==========================================================================
@dataclass
class UserCache:
    ignored_tid: set[int] = field(default_factory=set)
    ignored_pid: set[int] = field(default_factory=set)
    ignored_lzl_id: set[int] = field(default_factory=set)
    reply: dict[int, int] = field(default_factory=dict)
    last_author: dict[int, str] = field(default_factory=dict)
    user_trig_count: dict[str, int] = field(default_factory=dict)
    banned_user: set[str] = field(default_factory=set)
    defriended_user: set[str] = field(default_factory=set)

    # runtime only
    runtime_ignored_tid: set[int] = field(default_factory=set)
    runtime_ignored_pid: set[int] = field(default_factory=set)
    runtime_ignored_lzl_id: set[int] = field(default_factory=set)
    deleted_tid: set[int] = field(default_factory=set)
    temp_ignore_rules: list[tuple[str, str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.reset_runtime()

    def reset_runtime(self) -> None:
        self.runtime_ignored_tid = set(self.ignored_tid)
        self.runtime_ignored_pid = set(self.ignored_pid)
        self.runtime_ignored_lzl_id = set(self.ignored_lzl_id)
        self.deleted_tid = set()
        self.temp_ignore_rules = []

    @classmethod
    def _read_set_int(cls, root: ET.Element, name: str) -> set[int]:
        return {int(v) for v in xs.find_item_values(root.find(name)) if _is_int(v)}

    @classmethod
    def _read_set_str(cls, root: ET.Element, name: str) -> set[str]:
        return set(xs.find_item_values(root.find(name)))

    @classmethod
    def _read_map_int_int(cls, root: ET.Element, name: str) -> dict[int, int]:
        result: dict[int, int] = {}
        node = root.find(name)
        if node is None:
            return result
        for item in node.findall("item"):
            k = item.find("key")
            v = item.find("value")
            if k is None or v is None:
                continue
            if _is_int(k.text or "") and _is_int(v.text or ""):
                result[int(k.text)] = int(v.text)
        return result

    @classmethod
    def _read_map_int_str(cls, root: ET.Element, name: str) -> dict[int, str]:
        result: dict[int, str] = {}
        node = root.find(name)
        if node is None:
            return result
        for item in node.findall("item"):
            k = item.find("key")
            v = item.find("value")
            if k is None or v is None:
                continue
            if _is_int(k.text or ""):
                result[int(k.text)] = v.text or ""
        return result

    @classmethod
    def _read_map_str_int(cls, root: ET.Element, name: str) -> dict[str, int]:
        result: dict[str, int] = {}
        node = root.find(name)
        if node is None:
            return result
        for item in node.findall("item"):
            k = item.find("key")
            v = item.find("value")
            if k is None or v is None:
                continue
            if _is_int(v.text or ""):
                result[k.text or ""] = int(v.text)
        return result

    @classmethod
    def load(cls, path: str | os.PathLike[str]) -> "UserCache":
        cache = cls()
        root = xs.load_root(path, "Cache")
        if root is None:
            return cache
        cache.ignored_tid = cls._read_set_int(root, "IgnoredTID")
        cache.ignored_pid = cls._read_set_int(root, "IgnoredPID")
        cache.ignored_lzl_id = cls._read_set_int(root, "IgnoredLZLID")
        cache.reply = cls._read_map_int_int(root, "Reply")
        cache.last_author = cls._read_map_int_str(root, "LastAuthor")
        cache.user_trig_count = cls._read_map_str_int(root, "TrigCount")
        cache.banned_user = cls._read_set_str(root, "BannedUser")
        cache.defriended_user = cls._read_set_str(root, "DefriendedUser")
        cache.reset_runtime()
        return cache

    @staticmethod
    def _write_set(parent: ET.Element, name: str, values) -> None:
        node = ET.SubElement(parent, name)
        for v in sorted(values):
            xs.write_set_item(node, v)

    @staticmethod
    def _write_map(parent: ET.Element, name: str, mapping: dict, key_is_int: bool) -> None:
        node = ET.SubElement(parent, name)
        try:
            keys = sorted(mapping.keys())
        except TypeError:
            keys = sorted(mapping.items())
        for k in keys:
            item = ET.SubElement(node, "item")
            xs.write_str(item, "key", str(k))
            xs.write_str(item, "value", str(mapping[k]))

    def save(self, path: str | os.PathLike[str]) -> bool:
        root = xs.new_document("Cache")
        self._write_set(root, "IgnoredTID", self.ignored_tid)
        self._write_set(root, "IgnoredPID", self.ignored_pid)
        self._write_set(root, "IgnoredLZLID", self.ignored_lzl_id)
        self._write_map(root, "Reply", self.reply, True)
        self._write_map(root, "LastAuthor", self.last_author, True)
        self._write_map(root, "TrigCount", self.user_trig_count, False)
        self._write_set(root, "BannedUser", self.banned_user)
        self._write_set(root, "DefriendedUser", self.defriended_user)
        return xs.save_root(root, path)

    def clear_scan_cache(self) -> None:
        """Clear ignored/reply caches but keep violated-count and banned history."""
        self.ignored_tid.clear()
        self.ignored_pid.clear()
        self.ignored_lzl_id.clear()
        self.reply.clear()
        self.last_author.clear()
        self.reset_runtime()


def _is_int(text: str) -> bool:
    try:
        int(text)
        return True
    except (TypeError, ValueError):
        return False


# ==========================================================================
# Black list rule XML (CUserInfo)
# ==========================================================================
def _read_blacklist_rules(root: ET.Element, name: str) -> list[UserInfo]:
    result: list[UserInfo] = []
    node = root.find(name)
    if node is None:
        return result
    for item in node.findall("item"):
        value = item.find("value")
        if value is None:
            continue
        result.append(
            UserInfo(
                uid=xs.read_str(value, "uid", ""),
                portrait=xs.read_str(value, "portrait", ""),
                trig_count=xs.read_int(value, "trigCount", 0),
                note=xs.read_str(value, "note", ""),
                day2_free=xs.read_str(value, "d2f", ""),
            )
        )
    return result


def _write_blacklist_rules(parent: ET.Element, name: str, rules: list[UserInfo]) -> None:
    node = ET.SubElement(parent, name)
    for rule in rules:
        item = ET.SubElement(node, "item")
        value = ET.SubElement(item, "value")
        xs.write_str(value, "uid", rule.uid)
        xs.write_str(value, "portrait", rule.portrait)
        xs.write_int(value, "trigCount", rule.trig_count)
        xs.write_str(value, "note", rule.note)
        xs.write_str(value, "d2f", rule.day2_free)


# ==========================================================================
# Plan config (root <Plan>)
# ==========================================================================
@dataclass
class PlanConfig:
    # ---- scan ----
    auto_save_log: bool = False
    auto_verify: bool = False
    auto_scan: bool = False
    scan_interval: int = 30
    only_scan_title: bool = False
    scan_page_count: int = 1
    brief_log: bool = False
    thread_count: int = 1
    clawer_interface: int = 0
    nick_name_interface: bool = True

    # ---- operate ----
    delete: bool = True
    ban_id: bool = False
    defriend: bool = False
    delete_interval: float = 2.5
    ban_duration: int = 1
    ban_reason: str = ""
    ban_trig_count: int = 1
    defriend_trig_count: int = 5
    confirm: bool = True
    window_pro: bool = False
    play_sound: bool = True
    show_name: bool = True
    rule_double_click: bool = False
    hidden_function: bool = False
    ban_client_interface: bool = False

    # ---- black list ----
    black_list_enable: bool = True
    black_list_confirm: bool = False
    black_list_delete: bool = False
    black_list_ban: bool = False
    black_list_recheck: bool = False

    # ---- advanced / tools ----
    aced_enhanced_lzl: bool = False
    aced_black_check_ban: bool = False
    info_no_ace_del: bool = False
    tools_debug: bool = False

    # ---- rules ----
    illegal_rules: list["IllegalRule"] = field(default_factory=list)
    trusted_rules: list["Rule"] = field(default_factory=list)
    trusted_threads: set[str] = field(default_factory=set)
    black_list_rules: list[UserInfo] = field(default_factory=list)

    # ------------------------------------------------------------------
    @classmethod
    def load(cls, path: str | os.PathLike[str]) -> "PlanConfig":
        from ..core.rules import IllegalRule, Rule, read_rule_list

        cfg = cls()
        root = xs.load_root(path, "Plan")
        if root is None:
            return cfg
        cfg.auto_save_log = xs.read_bool(root, "AutoSaveLog", False)
        cfg.auto_verify = xs.read_bool(root, "AutoVerify", False)
        cfg.auto_scan = xs.read_bool(root, "AutoScan", False)
        cfg.scan_interval = xs.read_int(root, "ScanInterval", 30, min_value=0, max_value=600)
        cfg.only_scan_title = xs.read_bool(root, "OnlyScanTitle", False)
        cfg.scan_page_count = xs.read_int(root, "ScanPageCount", 1, min_value=1)
        cfg.brief_log = xs.read_bool(root, "BriefLog", False)
        cfg.thread_count = xs.read_int(root, "ThreadCount", 1, min_value=1, max_value=16)
        cfg.clawer_interface = xs.read_int(root, "ClawerInterface", 0, min_value=0, max_value=1)
        cfg.nick_name_interface = xs.read_bool(root, "NickNameInterface", True)

        cfg.delete = xs.read_bool(root, "Delete", True)
        cfg.ban_id = xs.read_bool(root, "BanID", False)
        cfg.defriend = xs.read_bool(root, "Defriend", False)
        cfg.delete_interval = _read_delete_interval(root)
        cfg.ban_duration = _read_ban_duration(root)
        cfg.ban_reason = xs.read_str(root, "BanReason", "")
        cfg.ban_trig_count = xs.read_int(root, "BanTrigCount", 1, min_value=1)
        cfg.defriend_trig_count = xs.read_int(root, "DefriendTrigCount", 5, min_value=1)
        cfg.confirm = xs.read_bool(root, "Confirm", True)
        cfg.window_pro = xs.read_bool(root, "WindowPro", False)
        cfg.play_sound = xs.read_bool(root, "PlaySound", True)
        cfg.show_name = xs.read_bool(root, "ShowName", True)
        cfg.rule_double_click = xs.read_bool(root, "RuleDoubleClick", False)
        cfg.hidden_function = xs.read_bool(root, "HiddenFunction", False)
        cfg.ban_client_interface = xs.read_bool(root, "ClientBanInterface", False)

        cfg.black_list_enable = xs.read_bool(root, "BlackListEnable", True)
        cfg.black_list_confirm = xs.read_bool(root, "BlackListConfirm", False)
        cfg.black_list_delete = xs.read_bool(root, "BlackListDelete", False)
        cfg.black_list_ban = xs.read_bool(root, "BlackListBan", False)
        cfg.black_list_recheck = xs.read_bool(root, "BlackListRecheck", False)

        cfg.aced_enhanced_lzl = xs.read_bool(root, "AcedEnhancedLzl", False)
        cfg.aced_black_check_ban = xs.read_bool(root, "AcedBlackCB", False)
        cfg.info_no_ace_del = xs.read_bool(root, "iNoAceDel", False)
        cfg.tools_debug = xs.read_bool(root, "toolsDebug", False)

        cfg.illegal_rules = read_rule_list(root.find("IllegalRules"), IllegalRule)
        cfg.trusted_rules = read_rule_list(root.find("TrustedRules"), Rule)
        cfg.trusted_threads = set(xs.find_item_values(root.find("TrustedThreads")))
        cfg.black_list_rules = _read_blacklist_rules(root, "BlackListRules")
        return cfg

    def save(self, path: str | os.PathLike[str]) -> bool:
        from ..core.rules import write_rule_list

        root = xs.new_document("Plan")
        xs.write_bool(root, "AutoSaveLog", self.auto_save_log)
        xs.write_bool(root, "AutoVerify", self.auto_verify)
        xs.write_bool(root, "AutoScan", self.auto_scan)
        xs.write_int(root, "ScanInterval", self.scan_interval)
        xs.write_bool(root, "OnlyScanTitle", self.only_scan_title)
        xs.write_int(root, "ScanPageCount", self.scan_page_count)
        xs.write_bool(root, "BriefLog", self.brief_log)
        xs.write_int(root, "ThreadCount", self.thread_count)
        xs.write_int(root, "ClawerInterface", self.clawer_interface)
        xs.write_bool(root, "NickNameInterface", self.nick_name_interface)

        xs.write_bool(root, "Delete", self.delete)
        xs.write_bool(root, "BanID", self.ban_id)
        xs.write_bool(root, "Defriend", self.defriend)
        xs.write_float(root, "DeleteInterval", self.delete_interval)
        xs.write_int(root, "BanDuration", self.ban_duration)
        xs.write_str(root, "BanReason", self.ban_reason)
        xs.write_int(root, "BanTrigCount", self.ban_trig_count)
        xs.write_int(root, "DefriendTrigCount", self.defriend_trig_count)
        xs.write_bool(root, "Confirm", self.confirm)
        xs.write_bool(root, "WindowPro", self.window_pro)
        xs.write_bool(root, "PlaySound", self.play_sound)
        xs.write_bool(root, "ShowName", self.show_name)
        xs.write_bool(root, "RuleDoubleClick", self.rule_double_click)
        xs.write_bool(root, "HiddenFunction", self.hidden_function)
        xs.write_bool(root, "ClientBanInterface", self.ban_client_interface)

        xs.write_bool(root, "BlackListEnable", self.black_list_enable)
        xs.write_bool(root, "BlackListConfirm", self.black_list_confirm)
        xs.write_bool(root, "BlackListDelete", self.black_list_delete)
        xs.write_bool(root, "BlackListBan", self.black_list_ban)
        xs.write_bool(root, "BlackListRecheck", self.black_list_recheck)

        xs.write_bool(root, "AcedEnhancedLzl", self.aced_enhanced_lzl)
        xs.write_bool(root, "AcedBlackCB", self.aced_black_check_ban)
        xs.write_bool(root, "iNoAceDel", self.info_no_ace_del)
        xs.write_bool(root, "toolsDebug", self.tools_debug)

        write_rule_list(root, "IllegalRules", self.illegal_rules)
        write_rule_list(root, "TrustedRules", self.trusted_rules)
        tt_node = ET.SubElement(root, "TrustedThreads")
        for tid in sorted(self.trusted_threads):
            xs.write_set_item(tt_node, tid)
        _write_blacklist_rules(root, "BlackListRules", self.black_list_rules)
        return xs.save_root(root, path)

    def clone(self) -> "PlanConfig":
        return copy.deepcopy(self)


def _read_delete_interval(root: ET.Element) -> float:
    value = xs.read_float(root, "DeleteInterval", 2.5)
    if 0.0 <= value <= 60.0:
        return value
    return 2.5


def _read_ban_duration(root: ET.Element) -> int:
    value = xs.read_int(root, "BanDuration", 1)
    if value in (1, 3, 10):
        return value
    return 1
