"""Tests for rule conditions, Rule/IllegalRule evaluation and rule XML files."""

from __future__ import annotations

import time

from tieba_manager.core.rules import (
    ConditionParam,
    FloorParam,
    IllegalRule,
    KeywordParam,
    LevelParam,
    Rule,
    TimeParam,
    UnknownCondition,
    condition_from_xml,
)
from tieba_manager.models import (
    LzlInfo,
    PostInfo,
    RULE_TYPE_ILLEGA_RULE,
    RULE_TYPE_ILLEGA_RULE_DEL_LZ,
    ThreadInfo,
    UserInfo,
)
from tieba_manager.ui import xml_files
from tieba_manager.utils import RegexText


def make_thread(**kw):
    defaults = dict(
        tid="1001",
        title="出售低价广告",
        preview="预览内容 <img class=\"BDE_Image\" src=\"http://img/1.jpg\">",
        author="user_a",
        author_show_name="昵称A",
        author_level="3",
        author_g_level="5",
        author_portrait_url="https://gss0.bdstatic.com/6LZ1dD3d1sgCo2Kml5_Y_D3/sys/portrait/item/abc123",
        custom_state="开心",
        timestamp=1_700_000_000,
        reply=0,
    )
    defaults.update(kw)
    return ThreadInfo(**defaults)


def make_post(**kw):
    defaults = dict(
        tid="1001",
        pid="2001",
        floor="2",
        content="这是回复内容",
        author="user_b",
        author_show_name="昵称B",
        author_level="1",
        author_g_level="2",
        author_portrait_url="https://gss0.bdstatic.com/6LZ1dD3d1sgCo2Kml5_Y_D3/sys/portrait/item/def456",
        ip_address="1.2.3.4",
        custom_state="",
        timestamp=1_700_000_100,
    )
    defaults.update(kw)
    return PostInfo(**defaults)


def make_lzl(**kw):
    defaults = dict(
        tid="1001",
        cid="3001",
        floor="2",
        content="楼中楼回复",
        author="user_c",
        author_show_name="昵称C",
        author_level="2",
        author_g_level="3",
        author_portrait_url="https://gss0.bdstatic.com/6LZ1dD3d1sgCo2Kml5_Y_D3/sys/portrait/item/ghi789",
        ip_address="5.6.7.8",
        timestamp=1_700_000_200,
    )
    defaults.update(kw)
    return LzlInfo(**defaults)


def test_keyword_condition_plain_and_regex():
    thread = make_thread()
    post = make_post()
    lzl = make_lzl()

    kw = KeywordParam(keyword=RegexText("广告"))
    ok, pos, length = kw.match_thread(thread, 0, 0)
    assert ok is True
    # default range RANGE_ALL_CONTENT -> thread content is title + "\r\n" + preview
    assert (pos, length) == (4, 2)
    assert kw.match_thread(thread, 0, 0)[0] is True

    # title only range
    title_kw = KeywordParam(range=KeywordParam.RANGE_TITLE, keyword=RegexText("低价"))
    assert title_kw.match_thread(thread, 0, 0) == (True, 2, 2)
    # preview only range (offset starts after title + \r\n)
    preview_kw = KeywordParam(range=KeywordParam.RANGE_PREVIEW, keyword=RegexText("预览"))
    ok, pos, _ = preview_kw.match_thread(thread, 0, 0)
    assert ok is True and pos == len(thread.title) + 2

    # not_ inverts result
    not_kw = KeywordParam(not_=True, keyword=RegexText("不存在"))
    ok, pos, length = not_kw.match_thread(thread, 7, 8)
    assert ok is True and (pos, length) == (7, 8)
    assert KeywordParam(not_=True, keyword=RegexText("广告")).match_thread(thread, 0, 0)[0] is False

    # include=False uses full match of the selected range
    full_kw = KeywordParam(range=KeywordParam.RANGE_TITLE, include=False, keyword=RegexText("出售低价广告"))
    assert full_kw.match_thread(thread, 0, 0)[0] is True
    assert KeywordParam(range=KeywordParam.RANGE_TITLE, include=False, keyword=RegexText("出售")).match_thread(thread, 0, 0)[0] is False

    # ignore case (plain text)
    ic_kw = KeywordParam(range=KeywordParam.RANGE_TITLE, keyword=RegexText("HELLO", ignore_case=True))
    assert ic_kw.match_thread(make_thread(title="hello world"), 0, 0)[0] is True

    # regex
    rx = KeywordParam(keyword=RegexText(r"广告\d+", is_regex=True))
    ok, pos, length = rx.match_thread(make_thread(title="广告123"), 0, 0)
    assert ok is True and (pos, length) == (0, 5)
    # invalid regex never matches
    assert KeywordParam(keyword=RegexText("(", is_regex=True)).match_thread(thread, 0, 0)[0] is False

    # author range offsets start after content
    author_kw = KeywordParam(range=KeywordParam.RANGE_AUTHOR, keyword=RegexText("昵称A"))
    ok, pos, length = author_kw.match_thread(thread, 0, 0)
    assert ok is True and pos >= len(thread.get_content())

    # post ranges: content, author, ip, tid, portrait
    assert KeywordParam(range=KeywordParam.RANGE_POST_CONTENT, keyword=RegexText("回复")).match_post(post, 0, 0)[0]
    assert KeywordParam(range=KeywordParam.RANGE_AUTHOR, keyword=RegexText("昵称B")).match_post(post, 0, 0)[0]
    assert KeywordParam(range=KeywordParam.RANGE_IP_ADDRESS, keyword=RegexText("1.2.3.4")).match_post(post, 0, 0)[0]
    assert KeywordParam(range=KeywordParam.RANGE_TID, keyword=RegexText("1001")).match_post(post, 0, 0)[0]
    assert KeywordParam(range=KeywordParam.RANGE_PORTRAIT, keyword=RegexText("def456")).match_post(post, 0, 0)[0]

    # lzl ranges
    assert KeywordParam(range=KeywordParam.RANGE_LZL_CONTENT, keyword=RegexText("楼中楼")).match_lzl(lzl, 0, 0)[0]
    assert KeywordParam(range=KeywordParam.RANGE_AUTHOR, keyword=RegexText("昵称C")).match_lzl(lzl, 0, 0)[0]
    assert KeywordParam(range=KeywordParam.RANGE_UID, keyword=RegexText("user_c")).match_lzl(lzl, 0, 0)[0]
    assert KeywordParam(range=KeywordParam.RANGE_IP_ADDRESS, keyword=RegexText("5.6.7.8")).match_lzl(lzl, 0, 0)[0]
    assert KeywordParam(range=KeywordParam.RANGE_TID, keyword=RegexText("1001")).match_lzl(lzl, 0, 0)[0]


def test_level_floor_and_time_conditions():
    post = make_post(author_level="3", author_g_level="7", floor="5")
    thread = make_thread(author_level="2", author_g_level="10")
    lzl = make_lzl(author_level="4", author_g_level="", floor="3")

    assert LevelParam(LevelParam.LESS, 3).match_post(post, 0, 0)[0] is True
    assert LevelParam(LevelParam.LESS, 2).match_post(post, 0, 0)[0] is False
    assert LevelParam(LevelParam.GREATER, 3).match_post(post, 0, 0)[0] is True
    assert LevelParam(LevelParam.GREATER, 4).match_post(post, 0, 0)[0] is False
    assert LevelParam(LevelParam.LESS, 8, LevelParam.G_LEVEL).match_post(post, 0, 0)[0] is True
    assert LevelParam(LevelParam.GREATER, 7, LevelParam.G_LEVEL).match_post(post, 0, 0)[0] is True
    assert LevelParam(LevelParam.GREATER, 1, LevelParam.G_LEVEL).match_lzl(lzl, 0, 0)[0] is False
    assert LevelParam(LevelParam.LESS, 2).match_thread(thread, 0, 0)[0] is True
    # empty level never matches
    assert LevelParam(LevelParam.LESS, 18).match_post(make_post(author_level=""), 0, 0)[0] is False

    assert FloorParam(FloorParam.LESS, 5).match_post(post, 0, 0)[0] is True
    assert FloorParam(FloorParam.LESS, 4).match_post(post, 0, 0)[0] is False
    assert FloorParam(FloorParam.EQUAL, 5).match_post(post, 0, 0)[0] is True
    assert FloorParam(FloorParam.EQUAL, 5).match_lzl(lzl, 0, 0)[0] is False
    assert FloorParam(FloorParam.GREATER, 3).match_lzl(lzl, 0, 0)[0] is True
    assert FloorParam(FloorParam.LESS, 99).match_thread(thread, 0, 0)[0] is False
    assert FloorParam(FloorParam.LESS, 99).match_post(make_post(floor=""), 0, 0)[0] is False

    ts = post.timestamp
    assert TimeParam(TimeParam.GREATER, ts - 10, TimeParam.DATE_TIME).match_post(post, 0, 0)[0] is True
    assert TimeParam(TimeParam.GREATER, ts + 10, TimeParam.DATE_TIME).match_post(post, 0, 0)[0] is False
    assert TimeParam(TimeParam.LESS, ts + 10, TimeParam.DATE_TIME).match_post(post, 0, 0)[0] is True
    assert TimeParam(TimeParam.GREATER, ts, TimeParam.DATE_TIME).match_thread(make_thread(timestamp=0), 0, 0)[0] is False

    # clock/time-of-day comparison: only the time of day is compared.
    # GetTimeDiffInS returns param_clock - obj_clock, so LESS means obj <= param.
    from datetime import datetime

    noon = datetime(2024, 1, 1, 12, 0, 0).timestamp()
    at_noon = make_post(timestamp=int(noon))
    assert TimeParam(TimeParam.LESS, int(noon) + 60, TimeParam.TIME).match_post(at_noon, 0, 0)[0] is True
    assert TimeParam(TimeParam.LESS, int(noon) - 60, TimeParam.TIME).match_post(at_noon, 0, 0)[0] is False
    assert TimeParam(TimeParam.GREATER, int(noon) - 60, TimeParam.TIME).match_post(at_noon, 0, 0)[0] is True
    assert TimeParam(TimeParam.GREATER, int(noon) + 60, TimeParam.TIME).match_post(at_noon, 0, 0)[0] is False


def test_rule_and_illegal_rule_matching():
    thread = make_thread()
    rule = Rule("r", [])
    assert rule.match(thread) == (False, 0, 0)  # empty rule never matches

    rule.conditions = [
        KeywordParam(range=KeywordParam.RANGE_TITLE, keyword=RegexText("广告")),
        LevelParam(LevelParam.LESS, 5),
    ]
    ok, pos, length = rule.match(thread)
    assert ok is True and pos == 4 and length == 2

    # second condition failing makes the whole rule fail
    rule.conditions.append(FloorParam(FloorParam.LESS, 2))  # threads never match floor
    assert rule.match(thread)[0] is False

    # IllegalRule clone is independent
    illegal = IllegalRule("bad", [KeywordParam(keyword=RegexText("广告"))], force_to_confirm=True)
    clone = illegal.clone()
    clone.name = "other"
    assert illegal.name == "bad" and clone.name == "other"


def test_rule_xml_roundtrip_includes_all_condition_types(tmp_path):
    rule = IllegalRule(
        "复合规则",
        [
            KeywordParam(range=KeywordParam.RANGE_TITLE, keyword=RegexText(r"\d+", is_regex=True, ignore_case=True)),
            LevelParam(LevelParam.GREATER, 4, LevelParam.G_LEVEL),
            TimeParam(TimeParam.LESS, 1_700_000_000, TimeParam.DATE_TIME),
            FloorParam(FloorParam.EQUAL, 3),
        ],
        force_to_confirm=True,
        delete_if_is_lz=True,
        trig_count=5,
    )
    path = tmp_path / "rule.xml"
    assert xml_files.write_rule_file(path, rule)
    loaded = xml_files.read_rule_file(path, IllegalRule)
    assert isinstance(loaded, IllegalRule)
    assert loaded.name == "复合规则"
    assert loaded.force_to_confirm and loaded.delete_if_is_lz and loaded.trig_count == 5
    assert len(loaded.conditions) == 4
    assert isinstance(loaded.conditions[0], KeywordParam)
    assert loaded.conditions[0].keyword.is_regex is True
    assert loaded.conditions[0].keyword.ignore_case is True
    assert isinstance(loaded.conditions[1], LevelParam) and loaded.conditions[1].level == 4
    assert isinstance(loaded.conditions[2], TimeParam) and loaded.conditions[2].time == 1_700_000_000
    assert isinstance(loaded.conditions[3], FloorParam) and loaded.conditions[3].operator == FloorParam.EQUAL

    # rule list file
    list_path = tmp_path / "rules.xml"
    assert xml_files.write_rule_list_file(list_path, [rule, IllegalRule("empty")])
    rules = xml_files.read_rule_list_file(list_path, IllegalRule)
    assert [r.name for r in rules] == ["复合规则", "empty"]

    # black list + txt list files
    bl_path = tmp_path / "bl.xml"
    entries = [UserInfo(uid="u1", portrait="p1", trig_count=2, note="备注", day2_free="[正常]")]
    assert xml_files.write_blacklist_file(bl_path, entries)
    loaded_bl = xml_files.read_blacklist_file(bl_path)
    assert loaded_bl == entries

    txt_path = tmp_path / "threads.txt"
    assert xml_files.write_text_list(txt_path, ["123", "456"])
    assert xml_files.read_text_list(txt_path) == ["123", "456"]

    # invalid XML returns None
    bad = tmp_path / "bad.xml"
    bad.write_text("<not-xml>", encoding="utf-8")
    assert xml_files.read_rule_file(bad) is None
    assert xml_files.read_rule_list_file(bad) is None
    assert xml_files.read_blacklist_file(bad) is None


def test_unknown_condition_preserved_on_roundtrip():
    import xml.etree.ElementTree as ET

    item = ET.Element("item")
    value = ET.SubElement(item, "value")
    ET.SubElement(value, "Name").text = "未来条件"
    ET.SubElement(value, "Foo").text = "bar"
    cond = condition_from_xml(item)
    assert isinstance(cond, UnknownCondition)
    assert cond.name == "未来条件"
    assert cond.describe()

    out_item = ET.Element("item")
    cond.write_xml(out_item)
    assert out_item.find("value/Name").text == "未来条件"


def test_parameter_descriptions():
    assert "关键词条件" not in KeywordParam(keyword=RegexText("abc")).describe()
    assert '"abc"' in KeywordParam(keyword=RegexText("abc")).describe()
    assert '正则表达式"a+"' in KeywordParam(keyword=RegexText(r"a+", is_regex=True)).describe()
    assert "等级 <= " in LevelParam().describe()
    assert "楼层 = " in FloorParam(FloorParam.EQUAL, 2).describe()
    assert "时间" in TimeParam().describe()


def test_checker_priority_trusted_blacklist_illegal(core):
    from tieba_manager.core.checker import RuleChecker

    plan = core.cfg.plan
    plan.trusted_threads = {"999"}
    plan.trusted_rules = [Rule("trusted", [KeywordParam(range=KeywordParam.RANGE_TITLE, keyword=RegexText("白名单"))])]
    plan.black_list_rules = [UserInfo(uid="user_b", portrait="", trig_count=0, note="黑名单备注")]
    plan.black_list_ban = True
    plan.illegal_rules = [
        IllegalRule(
            "illegal",
            [KeywordParam(range=KeywordParam.RANGE_POST_CONTENT, keyword=RegexText("回复"))],
            delete_if_is_lz=True,
        )
    ]
    plan.delete = True
    checker = RuleChecker(core.cfg)

    # trusted thread id
    assert checker.check_thread(make_thread(tid="999")) is None
    # trusted rule
    assert checker.check_thread(make_thread(title="白名单用户")) is None
    # blacklist hit increments trig_count
    res = checker.check_post(make_post())
    assert res is not None
    assert res.rule_type == 1  # RULE_TYPE_BLACK_LIST
    assert "黑名单" in res.msg
    assert plan.black_list_rules[0].trig_count == 1
    # blacklist uses uid when portrait is empty
    plan.black_list_ban = False
    plan.black_list_delete = False
    # illegal rule
    res = checker.check_post(make_post())
    assert res is not None
    assert res.rule_type == RULE_TYPE_ILLEGA_RULE
    assert res.rule_name == "illegal"
    assert "illegal" in res.msg
    assert plan.illegal_rules[0].trig_count == 1
    # delete_if_is_lz only applies when the author is the thread author
    res = checker.check_post(make_post(is_tid_author=True))
    assert res is not None and res.rule_type == RULE_TYPE_ILLEGA_RULE_DEL_LZ
    # no match
    assert checker.check_post(make_post(content="正常内容")) is None
    # pre_scan_thread skips trusted threads
    assert checker.pre_scan_thread(make_thread(tid="999")) is False
    assert checker.pre_scan_thread(make_thread(tid="1000")) is True
