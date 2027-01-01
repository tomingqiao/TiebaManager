"""Tests for XML configuration compatibility and ConfigManager persistence."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from tieba_manager.config.manager import DEFAULT_PLAN, DEFAULT_USER, ConfigManager
from tieba_manager.config.schema import (
    CookieConfig,
    GlobalConfig,
    PlanConfig,
    UserCache,
    UserConfig,
)
from tieba_manager.core.rules import IllegalRule, KeywordParam, Rule
from tieba_manager.models import ForumCache, UserInfo
from tieba_manager.paths import Paths
from tieba_manager.utils import RegexText


def test_global_config_roundtrip(tmp_path):
    path = tmp_path / "options.xml"
    g = GlobalConfig(first_run=False, current_user="alice", auto_update=False, scan_page="1-3", theme="dark")
    g.put_forum_cache("12345", "测试吧", "alice")
    # updating an existing entry refreshes instead of duplicating
    g.put_forum_cache("54321", "测试吧", "alice")
    assert len(g.forum_cache) == 1
    assert g.find_forum_cache("alice", "测试吧").forum_id == "54321"
    assert g.save(path)

    loaded = GlobalConfig.load(path)
    assert loaded.first_run is False
    assert loaded.current_user == "alice"
    assert loaded.auto_update is False
    assert loaded.scan_page == "1-3"
    assert loaded.theme == "dark"
    assert len(loaded.forum_cache) == 1
    fc = loaded.forum_cache[0]
    assert (fc.forum_id, fc.forum_name, fc.user_name) == ("54321", "测试吧", "alice")

    # Missing file falls back to defaults.
    defaults = GlobalConfig.load(tmp_path / "missing.xml")
    assert defaults.first_run is True
    assert defaults.auto_update is True
    assert defaults.scan_page == "1"
    assert defaults.theme == "light"


def test_user_cache_roundtrip():
    cache = UserCache()
    cache.ignored_tid = {10, 20}
    cache.ignored_pid = {101}
    cache.ignored_lzl_id = {1001}
    cache.reply = {10: 3, 20: 0}
    cache.last_author = {10: "u1", 20: "u2"}
    cache.user_trig_count = {"u1": 4}
    cache.banned_user = {"u1"}
    cache.defriended_user = {"u2"}
    cache.deleted_tid.add(99)  # runtime only, never persisted
    cache.runtime_ignored_tid.add(777)

    import tempfile
    from pathlib import Path

    path = Path(tempfile.mkdtemp()) / "cache.xml"
    assert cache.save(path)

    loaded = UserCache.load(path)
    assert loaded.ignored_tid == {10, 20}
    assert loaded.ignored_pid == {101}
    assert loaded.ignored_lzl_id == {1001}
    assert loaded.reply == {10: 3, 20: 0}
    assert loaded.last_author == {10: "u1", 20: "u2"}
    assert loaded.user_trig_count == {"u1": 4}
    assert loaded.banned_user == {"u1"}
    assert loaded.defriended_user == {"u2"}
    # runtime-only state is reset
    assert loaded.deleted_tid == set()
    assert loaded.runtime_ignored_tid == {10, 20}
    assert loaded.runtime_ignored_pid == {101}

    loaded.clear_scan_cache()
    assert loaded.ignored_tid == set() and loaded.reply == {}
    assert loaded.user_trig_count == {"u1": 4}
    assert loaded.banned_user == {"u1"}


def test_plan_config_roundtrip_with_rules(tmp_path):
    kw = KeywordParam(
        range=KeywordParam.RANGE_ALL_CONTENT,
        keyword=RegexText("广告", is_regex=False, ignore_case=True),
    )
    plan = PlanConfig(
        auto_save_log=True,
        auto_verify=True,
        auto_scan=False,
        scan_interval=12,
        only_scan_title=True,
        scan_page_count=3,
        brief_log=True,
        thread_count=4,
        clawer_interface=1,
        nick_name_interface=False,
        delete=False,
        ban_id=True,
        defriend=True,
        delete_interval=1.25,
        ban_duration=10,
        ban_reason="违规",
        ban_trig_count=2,
        defriend_trig_count=7,
        confirm=False,
        window_pro=True,
        play_sound=False,
        show_name=False,
        black_list_confirm=True,
        black_list_ban=True,
        black_list_delete=True,
        black_list_recheck=True,
        aced_black_check_ban=True,
        tools_debug=True,
    )
    plan.illegal_rules = [
        IllegalRule(
            "广告规则",
            [kw],
            force_to_confirm=True,
            delete_if_is_lz=True,
            trig_count=9,
        )
    ]
    plan.trusted_rules = [Rule("白名单", [KeywordParam(keyword=RegexText("好人"))])]
    plan.trusted_threads = {"100", "200"}
    plan.black_list_rules = [
        UserInfo(uid="u1", portrait="p1", trig_count=3, note="备注", day2_free="[校验中]")
    ]

    path = tmp_path / "plan.xml"
    assert plan.save(path)

    loaded = PlanConfig.load(path)
    assert loaded.auto_save_log is True
    assert loaded.auto_verify is True
    assert loaded.auto_scan is False
    assert loaded.scan_interval == 12
    assert loaded.only_scan_title is True
    assert loaded.scan_page_count == 3
    assert loaded.brief_log is True
    assert loaded.thread_count == 4
    assert loaded.clawer_interface == 1
    assert loaded.nick_name_interface is False
    assert loaded.delete is False
    assert loaded.ban_id is True
    assert loaded.defriend is True
    assert loaded.delete_interval == 1.25
    assert loaded.ban_duration == 10
    assert loaded.ban_reason == "违规"
    assert loaded.ban_trig_count == 2
    assert loaded.defriend_trig_count == 7
    assert loaded.confirm is False
    assert loaded.window_pro is True
    assert loaded.play_sound is False
    assert loaded.show_name is False
    assert loaded.black_list_confirm is True
    assert loaded.black_list_ban is True
    assert loaded.black_list_delete is True
    assert loaded.black_list_recheck is True
    assert loaded.aced_black_check_ban is True
    assert loaded.tools_debug is True

    assert len(loaded.illegal_rules) == 1
    r = loaded.illegal_rules[0]
    assert r.name == "广告规则"
    assert r.force_to_confirm is True
    assert r.delete_if_is_lz is True
    assert r.trig_count == 9
    assert len(r.conditions) == 1
    cond = r.conditions[0]
    assert isinstance(cond, KeywordParam)
    assert cond.keyword.text == "广告"
    assert cond.keyword.ignore_case is True

    assert len(loaded.trusted_rules) == 1 and loaded.trusted_rules[0].name == "白名单"
    assert loaded.trusted_threads == {"100", "200"}
    assert len(loaded.black_list_rules) == 1
    bl = loaded.black_list_rules[0]
    assert (bl.uid, bl.portrait, bl.trig_count, bl.note, bl.day2_free) == (
        "u1",
        "p1",
        3,
        "备注",
        "[校验中]",
    )


def test_plan_xml_uses_cpp_element_names(tmp_path):
    plan = PlanConfig()
    plan.illegal_rules = [IllegalRule("r", [KeywordParam(keyword=RegexText("x"))])]
    path = tmp_path / "plan.xml"
    assert plan.save(path)
    root = ET.parse(path).getroot()
    assert root.tag == "Plan"
    for tag in (
        "ScanInterval",
        "OnlyScanTitle",
        "ScanPageCount",
        "ThreadCount",
        "DeleteInterval",
        "BanDuration",
        "BanTrigCount",
        "Confirm",
        "WindowPro",
        "BlackListEnable",
        "IllegalRules",
        "TrustedRules",
        "TrustedThreads",
        "BlackListRules",
    ):
        assert root.find(tag) is not None, tag
    rule_value = root.find("IllegalRules/item/value")
    assert rule_value is not None
    assert rule_value.findtext("Name") == "r"
    cond_value = rule_value.find("Conditions/item/value")
    assert cond_value.findtext("Name") == "关键词条件"
    assert cond_value.find("Keyword").findtext("Text") == "x"


def test_config_manager_default_user_and_user_switching(paths):
    mgr = ConfigManager(paths)
    events: list[str] = []
    mgr.add_user_switched_listener(events.append)

    # No options.xml yet -> default user, listeners still notified.
    mgr.load_all()
    assert mgr.user_name == DEFAULT_USER
    assert mgr.global_config.current_user == DEFAULT_USER
    assert mgr.has_user() is False
    assert events == [DEFAULT_USER]
    assert mgr.save_user() is False
    assert mgr.save_plan() is False

    # Create user "alice".
    assert mgr.create_user("alice", cookie="BDUSS=abc") is True
    assert mgr.user_name == "alice"
    assert mgr.has_user() is True
    assert mgr.cookie.cookie == "BDUSS=abc"
    assert events[-1] == "alice"

    mgr.user_config.plan = "自定义"
    mgr.user_config.forum_name = "测试吧"
    mgr.plan.ban_reason = "hello"
    mgr.cache.ignored_tid.add(42)
    mgr.save_all()
    assert paths.plan_path("自定义").is_file()

    # Reload from disk.
    mgr2 = ConfigManager(paths)
    mgr2.load_all()
    assert mgr2.user_name == "alice"
    assert mgr2.user_config.plan == "自定义"
    assert mgr2.user_config.forum_name == "测试吧"
    assert mgr2.plan.ban_reason == "hello"
    assert mgr2.cache.ignored_tid == {42}
    assert mgr2.cookie.cookie == "BDUSS=abc"

    # Invalid user names are rejected.
    assert mgr2.create_user("bad/name") is False
    assert mgr2.switch_user("does-not-exist") is False

    # Switching to default resets config objects and notifies.
    events2: list[str] = []
    mgr2.add_user_switched_listener(events2.append)
    assert mgr2.switch_user(DEFAULT_USER) is True
    assert mgr2.user_name == DEFAULT_USER
    assert mgr2.user_config.forum_name == ""
    assert events2 == [DEFAULT_USER]

    # Switching back loads the saved state.
    assert mgr2.switch_user("alice") is True
    assert mgr2.user_config.forum_name == "测试吧"
    assert mgr2.plan.ban_reason == "hello"


def test_config_manager_plans_and_cookie(paths):
    mgr = ConfigManager(paths)
    mgr.load_all()
    mgr.create_user("bob")
    assert mgr.list_users() == ["bob"]

    plan = PlanConfig()
    plan.ban_reason = "custom"
    assert mgr.save_plan_as("方案A", plan) is True
    assert "方案A" in mgr.list_plans()
    assert mgr.rename_plan("方案A", "方案B") is True
    assert "方案B" in mgr.list_plans() and "方案A" not in mgr.list_plans()
    mgr.apply_plan("方案B")
    assert mgr.user_config.plan == "方案B"
    assert mgr.plan.ban_reason == "custom"
    assert mgr.delete_plan("方案B") is True
    assert mgr.delete_user("bob") is False  # current user cannot be deleted

    mgr.set_cookie("  BDUSS=xyz  ")
    assert mgr.cookie.cookie == "BDUSS=xyz"
    mgr.switch_user(DEFAULT_USER)
    assert mgr.delete_user("bob") is True
    assert "bob" not in mgr.list_users()


def test_config_manager_default_plan_constant():
    assert DEFAULT_PLAN == "默认"
    assert DEFAULT_USER == "[NULL]"
