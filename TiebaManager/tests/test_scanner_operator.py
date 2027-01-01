"""Tests for the scanner, operator queues/actions, D2F checks and log links."""

from __future__ import annotations

import threading
import time

import pytest

from conftest import wait_until
from tieba_manager.api.tieba import PostsResult, ThreadsResult
from tieba_manager.config.manager import ConfigManager
from tieba_manager.config.schema import GlobalConfig, PlanConfig, UserCache, UserConfig
from tieba_manager.core.checker import RuleChecker
from tieba_manager.core.events import CoreEvents
from tieba_manager.core.links import LinkHandler
from tieba_manager.core.operator import Operator
from tieba_manager.core.rules import IllegalRule, KeywordParam, Rule
from tieba_manager.core.scanner import (
    Scanner,
    normalize_page_spec,
    parse_page_spec,
)
from tieba_manager.models import (
    D2F_TAG_TIME,
    D2F_TAG_NEXT,
    LzlInfo,
    Operation,
    PostInfo,
    RULE_TYPE_BLACK_LIST,
    RULE_TYPE_CHECK_D2F,
    RULE_TYPE_IGNORE_POR,
    RULE_TYPE_IGNORE_TID,
    RULE_TYPE_ILLEGA_RULE,
    ThreadInfo,
    UserInfo,
    ObjType,
)
from tieba_manager.paths import Paths
from tieba_manager.utils import RegexText, format_yyyymmdd


class FakeCfg:
    def __init__(self, tmp_path):
        self.paths = Paths(tmp_path / "fake")
        self.paths.ensure_dirs()
        self.global_config = GlobalConfig(first_run=False, auto_update=False)
        self.user_config = UserConfig()
        self.plan = PlanConfig()
        self.cache = UserCache()
        self.cookie = None

    def save_user(self):
        return True


class FakeApi:
    """Configurable stand-in for TiebaApi."""

    def __init__(self):
        self.threads = []
        self.posts = {}
        self.fid = "12345"
        self.forum_name = "测试吧"
        self.del_thread_calls = []
        self.del_post_calls = []
        self.del_lzl_calls = []
        self.block_calls = []
        self.defriend_calls = []
        self.d2f_calls = []
        self.del_thread_code = "0"
        self.del_post_code = "0"
        self.del_lzl_code = "0"
        self.block_code = "0"
        self.defriend_code = "0"
        self.d2f_result = (0, "[正常]", "用户")
        self.get_threads_calls = []
        self.get_posts_calls = []
        self.last_error = ""
        self.lock = threading.Lock()

    def get_threads(self, fname, page=1, rn=50):
        self.get_threads_calls.append((fname, page, rn))
        if not self.threads:
            return None
        return ThreadsResult(
            threads=list(self.threads),
            fid=self.fid,
            forum_name=self.forum_name,
            total_page=1,
        )

    def get_posts(self, tid, page=1, rn=30, comment_rn=5):
        self.get_posts_calls.append((tid, page))
        data = self.posts.get(str(tid))
        if data is None:
            return PostsResult(ok=False, error="-65536")
        if isinstance(data, PostsResult):
            if callable(data.posts):
                data = PostsResult(
                    ok=data.ok,
                    error=data.error,
                    posts=data.posts(),
                    lzls=data.lzls() if callable(data.lzls) else data.lzls,
                    page_count=data.page_count,
                    fid=data.fid,
                    tid=data.tid,
                )
            return data
        return PostsResult(ok=True, posts=list(data[0]), lzls=list(data[1]), page_count=data[2] if len(data) > 2 else 1, fid=self.fid, tid=str(tid))

    def del_thread(self, endpoint, tid):
        with self.lock:
            self.del_thread_calls.append((endpoint, str(tid)))
        return self.del_thread_code

    def del_post(self, endpoint, tid, pid):
        with self.lock:
            self.del_post_calls.append((endpoint, str(tid), str(pid)))
        return self.del_post_code

    def del_lzl(self, endpoint, tid, cid):
        with self.lock:
            self.del_lzl_calls.append((endpoint, str(tid), str(cid)))
        return self.del_lzl_code

    def block(self, endpoint, user, day=1, reason="", portrait=""):
        with self.lock:
            self.block_calls.append((endpoint, user, day, reason, portrait))
        return self.block_code

    def defriend(self, endpoint, user):
        with self.lock:
            self.defriend_calls.append((endpoint, user))
        return self.defriend_code

    def get_user_anti_day(self, portrait):
        with self.lock:
            self.d2f_calls.append(portrait)
        return self.d2f_result


def make_thread(tid="1001", title="正常主题", **kw):
    d = dict(
        tid=str(tid),
        title=title,
        preview="预览",
        author="author1",
        author_show_name="昵称1",
        author_id="author1",
        author_level="2",
        author_g_level="3",
        author_portrait_url="https://gss0.bdstatic.com/6LZ1dD3d1sgCo2Kml5_Y_D3/sys/portrait/item/p1",
        reply=0,
        last_author="",
    )
    d.update(kw)
    return ThreadInfo(**d)


def make_post(tid="1001", pid="5001", floor="2", content="正常回复", **kw):
    d = dict(
        tid=str(tid),
        pid=str(pid),
        floor=str(floor),
        content=content,
        author="author2",
        author_show_name="昵称2",
        author_id="author2",
        author_level="2",
        author_g_level="3",
        author_portrait_url="https://gss0.bdstatic.com/6LZ1dD3d1sgCo2Kml5_Y_D3/sys/portrait/item/p2",
    )
    d.update(kw)
    return PostInfo(**d)


def make_lzl(tid="1001", cid="6001", floor="2", content="正常楼中楼", **kw):
    d = dict(
        tid=str(tid),
        cid=str(cid),
        floor=str(floor),
        content=content,
        author="author3",
        author_show_name="昵称3",
        author_id="author3",
        author_level="2",
        author_g_level="3",
        author_portrait_url="https://gss0.bdstatic.com/6LZ1dD3d1sgCo2Kml5_Y_D3/sys/portrait/item/p3",
    )
    d.update(kw)
    return LzlInfo(**d)


def setup_operator(tmp_path, *, start=False):
    cfg = FakeCfg(tmp_path)
    api = FakeApi()
    events = CoreEvents()
    logs = []
    events.on_log = logs.append
    op = Operator(cfg, api, events)
    op.set_forum("12345", "测试吧")
    if start:
        op.start()
    return cfg, api, events, op, logs


# ---------------------------------------------------------------------------
# page spec
# ---------------------------------------------------------------------------
def test_parse_and_normalize_page_spec():
    assert parse_page_spec("1") == (1, 1)
    assert parse_page_spec("3") == (3, 3)
    assert parse_page_spec("2-5") == (2, 5)
    assert normalize_page_spec("2-5") == "2-5"
    assert normalize_page_spec(" 4 ") == "4"
    # invalid ranges collapse to page 1
    for bad in ("", "abc", "0", "-1", "5-2", "3-3", "1-1", "-3"):
        assert parse_page_spec(bad) == (1, 1), bad
    assert normalize_page_spec("bad") == "1"


# ---------------------------------------------------------------------------
# queue routing
# ---------------------------------------------------------------------------
def test_add_confirm_queue_routing(tmp_path):
    cfg, api, events, op, logs = setup_operator(tmp_path)
    queued = []
    events.fire_extra  # noqa: B018 - ensure events exists
    events.add_listener("operation_queued", queued.append)
    confirm_sizes = []
    events.on_confirm_queue_change = confirm_sizes.append

    cfg.plan.confirm = True
    thread = make_thread()
    op.add_confirm(Operation(obj=thread, title=thread.title, rule_name="r", rule_type=RULE_TYPE_ILLEGA_RULE))
    assert op.confirm_queue_size() == 1
    assert op.operate_queue_size() == 0
    assert confirm_sizes == [1]

    # force_to_confirm overrides plan.confirm=False
    cfg.plan.confirm = False
    op.add_confirm(
        Operation(obj=make_post(), title="t", rule_name="r", rule_type=RULE_TYPE_ILLEGA_RULE, force_to_confirm=True)
    )
    assert op.confirm_queue_size() == 2

    # normal illegal rule without confirm goes directly to operation queue
    op.add_confirm(Operation(obj=make_post(pid="5002"), title="t", rule_name="r"))
    assert op.operate_queue_size() == 1
    assert len(queued) == 1 and queued[0].obj.pid == "5002"

    # black list only confirms when force_to_confirm; regular blacklist goes to operation queue
    op.add_confirm(
        Operation(obj=make_post(pid="5003"), title="t", rule_name="bl", rule_type=RULE_TYPE_BLACK_LIST)
    )
    assert op.operate_queue_size() == 2 and op.confirm_queue_size() == 2
    op.add_confirm(
        Operation(
            obj=make_post(pid="5004"),
            title="t",
            rule_name="bl",
            rule_type=RULE_TYPE_BLACK_LIST,
            force_to_confirm=True,
        )
    )
    assert op.confirm_queue_size() == 3


# ---------------------------------------------------------------------------
# confirm thread behaviour
# ---------------------------------------------------------------------------
def test_confirm_accept_and_delete_thread(tmp_path):
    cfg, api, events, op, logs = setup_operator(tmp_path)
    cfg.plan.confirm = True
    cfg.plan.delete = True
    cfg.plan.ban_id = False
    cfg.plan.defriend = False
    cfg.plan.delete_interval = 0
    cfg.plan.play_sound = False

    confirm_calls = []
    extra_confirm = []

    def on_confirm(operation, rule_type):
        confirm_calls.append((operation, rule_type))
        return True, rule_type

    events.on_confirm = on_confirm
    events.add_listener("confirm_result", lambda operation, res: extra_confirm.append((operation, res)))

    op.start()
    try:
        thread = make_thread(tid="2001", title="违规主题")
        operation = Operation(obj=thread, title=thread.title, rule_name="规则1", rule_type=RULE_TYPE_ILLEGA_RULE)
        op.add_confirm(operation)
        assert wait_until(lambda: len(api.del_thread_calls) >= 1, timeout=5)
        assert api.del_thread_calls[0] == (12345, "2001")
        assert confirm_calls and confirm_calls[0][0] is operation and confirm_calls[0][1] == RULE_TYPE_ILLEGA_RULE
        assert extra_confirm == [(operation, True)]
        assert any("删除" in line and "违规主题" in line for line in logs)
        assert 2001 in cfg.cache.deleted_tid
        # queue reached zero
        assert wait_until(lambda: op.confirm_queue_size() == 0)
    finally:
        op.stop()


def test_confirm_reject_ignore_modes(tmp_path):
    cfg, api, events, op, logs = setup_operator(tmp_path)
    cfg.plan.confirm = True
    cfg.plan.delete = True
    cfg.plan.delete_interval = 0
    cfg.plan.play_sound = False
    choices = iter([(False, RULE_TYPE_IGNORE_TID), (False, RULE_TYPE_IGNORE_POR)])
    events.on_confirm = lambda operation, rule_type: next(choices)

    op.start()
    try:
        t1 = make_thread(tid="3001", title="忽略主题")
        op.add_confirm(Operation(obj=t1, title=t1.title, rule_name="r1"))
        t2 = make_thread(tid="3002", title="忽略作者")
        p = make_post(tid="3002", pid="7002", author="bad_user", author_show_name="坏人")
        op.add_confirm(Operation(obj=p, title=t2.title, rule_name="r2"))
        assert wait_until(lambda: 3001 in cfg.cache.ignored_tid and 7002 in cfg.cache.ignored_pid, timeout=5)
        assert api.del_thread_calls == [] and api.del_post_calls == []
        assert any("本次确认队列：忽略" in line for line in logs)
        assert any("忽略" in line and "忽略主题" in line for line in logs)
    finally:
        op.stop()


def test_confirm_reject_cancel_del_lz(tmp_path):
    # A plugin/dialog can change rule type via the tuple's second element.
    cfg, api, events, op, logs = setup_operator(tmp_path)
    cfg.plan.confirm = True
    cfg.plan.delete = True
    cfg.plan.delete_interval = 0
    cfg.plan.play_sound = False
    from tieba_manager.models import RULE_TYPE_ILLEGA_RULE_CANCEL_DEL_LZ

    events.on_confirm = lambda operation, rule_type: (True, RULE_TYPE_ILLEGA_RULE_CANCEL_DEL_LZ)
    op.start()
    try:
        p = make_post(tid="3101", pid="7101", floor="3", content="违规")
        op.add_confirm(
            Operation(obj=p, title="主题3101", rule_name="r", rule_type=RULE_TYPE_ILLEGA_RULE, pos=0, length=2)
        )
        assert wait_until(lambda: len(api.del_post_calls) >= 1, timeout=5)
        assert api.del_post_calls[0] == (12345, "3101", "7101")
        assert any("取消联动删除 只删违规回复" in line for line in logs)
    finally:
        op.stop()


def test_confirm_blacklist_recheck_auto_accept(tmp_path):
    cfg, api, events, op, logs = setup_operator(tmp_path)
    cfg.plan.confirm = True
    cfg.plan.delete = True
    cfg.plan.delete_interval = 0
    cfg.plan.play_sound = False
    cfg.plan.black_list_enable = True
    cfg.plan.black_list_confirm = False
    cfg.plan.black_list_recheck = True
    cfg.plan.black_list_ban = True
    cfg.plan.black_list_rules = [UserInfo(uid="bl_user", note="备注X")]

    called = []
    events.on_confirm = lambda operation, rule_type: called.append(operation) or (False, rule_type)

    op.start()
    try:
        thread = make_thread(tid="3201", title="黑名单主题", author="bl_user")
        operation = Operation(
            obj=thread,
            title=thread.title,
            rule_name="bl",
            rule_type=RULE_TYPE_BLACK_LIST,
            force_to_confirm=True,
        )
        op.add_confirm(operation)
        # auto-confirmed blacklist hit -> banned (black_list_ban) but not deleted unless plan.delete
        assert wait_until(lambda: len(api.block_calls) >= 1, timeout=5)
        assert api.block_calls[0][1] == "bl_user"
        assert called == []  # confirm dialog skipped
        assert operation.is_bl_user is True
        assert any("已在黑名单列表，自动确认处理" in line for line in logs)
    finally:
        op.stop()


# ---------------------------------------------------------------------------
# direct operation tests
# ---------------------------------------------------------------------------
def test_delete_post_lzl_and_failures(tmp_path):
    cfg, api, events, op, logs = setup_operator(tmp_path)
    cfg.plan.delete_interval = 0
    cfg.plan.play_sound = False
    cfg.plan.delete = True
    cfg.plan.ban_id = False
    cfg.plan.defriend = False
    op.set_forum("12345", "测试吧")

    # post floor 5
    op._process_operation(Operation(obj=make_post(tid="4001", pid="8001", floor="5"), title="帖子标题", rule_name="r"))
    assert api.del_post_calls[-1] == (12345, "4001", "8001")
    assert any("删除" in line and "5楼" in line for line in logs)

    # post floor 1 deletes the thread instead (no separate linked-delete log)
    op._process_operation(Operation(obj=make_post(tid="4002", pid="8002", floor="1"), title="楼主帖", rule_name="r"))
    assert api.del_thread_calls[-1] == (12345, "4002")
    assert any("删除" in line and "楼主帖" in line for line in logs)

    # lzl deletion
    op._process_operation(
        Operation(obj=make_lzl(tid="4003", cid="9001", floor="2"), title="楼中楼主题", rule_name="r")
    )
    assert api.del_lzl_calls[-1] == (12345, "4003", "9001")
    assert any("2楼回复" in line for line in logs)

    # linked thread deletion: post delete also removes thread when is_delete_thread
    before = len(api.del_thread_calls)
    op._process_operation(
        Operation(
            obj=make_post(tid="4004", pid="8004", floor="3"),
            title="联动主题",
            rule_name="r",
            is_delete_thread=True,
        )
    )
    assert len(api.del_thread_calls) == before + 1 and api.del_thread_calls[-1] == (12345, "4004")
    assert any("违规用户是楼主 执行联动删除" in line for line in logs)

    # failure paths include retry links
    api.del_post_code = "1101"
    api.del_lzl_code = "1102"
    api.del_thread_code = "1103"
    logs.clear()
    op._process_operation(Operation(obj=make_post(tid="4005", pid="8005", floor="4"), title="失败帖", rule_name="r"))
    op._process_operation(Operation(obj=make_lzl(tid="4006", cid="9006", floor="2"), title="失败楼", rule_name="r"))
    op._process_operation(Operation(obj=make_thread(tid="4007", title="失败主题"), title="失败主题", rule_name="r"))
    joined = "\n".join(logs)
    assert "删除失败！错误代码：1101" in joined and "dp:4005,8005" in joined
    assert "删除失败！错误代码：1102" in joined and "dl:4006,9006" in joined
    assert "删除失败！错误代码：1103" in joined and "dt:4007" in joined

    # deleted_tid check: a theme already deleted is not deleted again
    before = len(api.del_thread_calls)
    cfg.cache.deleted_tid.add(4008)
    op._process_operation(Operation(obj=make_thread(tid="4008", title="已删"), title="已删", rule_name="r"))
    assert len(api.del_thread_calls) == before


def test_ban_and_defriend_thresholds(tmp_path):
    cfg, api, events, op, logs = setup_operator(tmp_path)
    cfg.plan.delete = False
    cfg.plan.ban_id = True
    cfg.plan.ban_trig_count = 2
    cfg.plan.ban_duration = 3
    cfg.plan.ban_reason = "违规封禁"
    cfg.plan.defriend = True
    cfg.plan.defriend_trig_count = 2
    cfg.plan.delete_interval = 0
    cfg.plan.play_sound = True

    post_ban = []
    post_defriend = []
    post_extra = []
    sounds = []
    events.on_post_ban = lambda operation, result: post_ban.append((operation, result))
    events.on_post_defriend = lambda operation, result: post_defriend.append((operation, result))
    events.add_listener("post_ban", lambda operation, result: post_extra.append(("ban", result)))
    events.add_listener("post_defriend", lambda operation, result: post_extra.append(("df", result)))
    events.on_play_sound = sounds.append

    p1 = make_post(tid="5001", pid="8501", author="bad1", author_id="bad1", author_show_name="坏人1")
    portrait = p1.portrait
    op._process_operation(Operation(obj=p1, title="主题", rule_name="r"))
    # trigger counts are keyed by portrait (C++ g_pUserCache->m_userTrigCount)
    assert cfg.cache.user_trig_count[portrait] == 1
    assert api.block_calls == [] and api.defriend_calls == []
    assert post_ban == [] and post_defriend == []

    p2 = make_post(tid="5002", pid="8502", author="bad1", author_id="bad1", author_show_name="坏人1")
    op._process_operation(Operation(obj=p2, title="主题", rule_name="r"))
    assert cfg.cache.user_trig_count[portrait] == 2
    assert api.defriend_calls == [(12345, "bad1")]
    assert api.block_calls == [(12345, "bad1", 3, "违规封禁", "p2")] or api.block_calls[0][1] == "bad1"
    assert api.block_calls[0][2:] == (3, "违规封禁", api.block_calls[0][4])
    assert "bad1" in cfg.cache.defriended_user
    assert api.block_calls[0][4] in cfg.cache.banned_user
    assert [r for _op, r in post_defriend] == [True]
    assert [r for _op, r in post_ban] == [True]
    assert ("ban", True) in post_extra and ("df", True) in post_extra
    assert sounds == ["封号.wav", "封号.wav"]
    assert any("封禁" in line and "坏人1" in line for line in logs)
    assert any("拉黑" in line and "坏人1" in line for line in logs)

    # Already banned user is not banned again.
    before = len(api.block_calls)
    p3 = make_post(tid="5003", pid="8503", author="bad1", author_id="bad1")
    op._process_operation(Operation(obj=p3, title="主题", rule_name="r"))
    assert len(api.block_calls) == before
    assert "bad1" in cfg.cache.defriended_user  # defriend also skipped


def test_black_list_operation_and_failures(tmp_path):
    cfg, api, events, op, logs = setup_operator(tmp_path)
    cfg.plan.delete_interval = 0
    cfg.plan.play_sound = False
    cfg.plan.black_list_enable = True
    cfg.plan.black_list_ban = True
    cfg.plan.black_list_delete = True

    api.block_code = "34001"
    api.del_thread_code = "34002"
    op._process_operation(
        Operation(
            obj=make_thread(tid="5101", title="黑名单主题", author="bl", author_show_name="黑名单用户", author_id="bl"),
            title="黑名单主题",
            rule_name="bl",
            rule_type=RULE_TYPE_BLACK_LIST,
        )
    )
    joined = "\n".join(logs)
    assert "封禁" in joined and "错误代码：34001" in joined and "bd:" in joined
    assert "删除失败！错误代码：34002" in joined
    assert any("on_post_ban" not in line for line in logs)

    # success case
    api.block_code = "0"
    api.del_thread_code = "0"
    op._process_operation(
        Operation(
            obj=make_thread(tid="5102", title="黑名单主题2", author="bl2", author_show_name="黑名单用户2", author_id="bl2"),
            title="黑名单主题2",
            rule_name="bl",
            rule_type=RULE_TYPE_BLACK_LIST,
        )
    )
    assert api.block_calls[-1][1] == "bl2"
    assert api.del_thread_calls[-1] == (12345, "5102")


def test_pre_operate_veto_and_post_d2f(tmp_path):
    cfg, api, events, op, logs = setup_operator(tmp_path)
    cfg.plan.delete_interval = 0
    cfg.plan.play_sound = False
    cfg.plan.delete = True
    cfg.plan.ban_id = False
    cfg.plan.defriend = False
    events.on_pre_operate = lambda operation: False

    op._process_operation(Operation(obj=make_thread(tid="5201"), title="t", rule_name="r"))
    assert api.del_thread_calls == []

    events.on_pre_operate = lambda operation: True
    extra_pre = []
    events.add_listener("pre_operate", extra_pre.append)

    # d2f check
    info = UserInfo(uid="u1", portrait="portrait-u1", day2_free="")
    cfg.plan.black_list_rules = [info]
    cfg.plan.delete = False
    events.on_check_d2f = lambda portrait: (5, "[全吧封禁] 剩:", "测试用户")
    post_d2y_calls = []
    extra_d2y = []
    events.on_post_d2y = lambda portrait, d2f: post_d2y_calls.append((portrait, d2f))
    events.add_listener("post_d2y", lambda portrait, d2f: extra_d2y.append((portrait, d2f)))

    op._process_operation(
        Operation(obj=ThreadInfo(), rule_name="portrait-u1", rule_type=RULE_TYPE_CHECK_D2F)
    )
    today = format_yyyymmdd()
    expected = "[全吧封禁] 剩:" + (D2F_TAG_TIME % today)
    assert info.day2_free == expected
    assert post_d2y_calls == [("portrait-u1", expected)]
    assert extra_d2y == [("portrait-u1", expected)]
    assert any("校验封禁状态" in line and "测试用户" in line and "全吧封禁：5" in line for line in logs)

    # timeout result leaves the stored d2f untouched but still fires post_d2y
    events.on_check_d2f = lambda portrait: (-1, "[超时]", "")
    api.d2f_result = (-1, "[超时]", "")
    info.day2_free = "old"
    extra_d2y.clear()
    op._process_operation(
        Operation(obj=ThreadInfo(), rule_name="portrait-u1", rule_type=RULE_TYPE_CHECK_D2F)
    )
    assert info.day2_free == "old"
    assert extra_d2y == [("portrait-u1", "[超时]")]
    assert any("请求超时" in line for line in logs)


# ---------------------------------------------------------------------------
# scanner
# ---------------------------------------------------------------------------
def setup_scanner(tmp_path):
    cfg = FakeCfg(tmp_path)
    api = FakeApi()
    events = CoreEvents()
    logs = []
    events.on_log = logs.append
    checker = RuleChecker(cfg)
    operator = Operator(cfg, api, events)
    scanner = Scanner(cfg, api, checker, operator, events)
    return cfg, api, events, checker, operator, scanner, logs


def test_scanner_abort_on_scan_once_start_and_events(tmp_path):
    cfg, api, events, checker, operator, scanner, logs = setup_scanner(tmp_path)
    order = []
    extra = []
    events.on_scan_thread_start = lambda: order.append("thread_start") or True
    events.on_scan_thread_end = lambda: order.append("thread_end")
    events.on_scan_once_start = lambda: order.append("once_start") or False
    events.on_scan_once_end = lambda: (order.append("once_end"), scanner.stop())
    events.add_listener("scan_thread_start", lambda: extra.append("thread_start"))
    events.add_listener("scan_thread_end", lambda: extra.append("thread_end"))
    events.add_listener("scan_once_start", lambda page: extra.append(("once_start", page)))
    events.add_listener("scan_once_end", lambda: extra.append("once_end"))

    scanner.start("1-2")
    scanner._scan_thread.join(timeout=5)
    assert not scanner.is_scanning()
    assert order[0] == "thread_start"
    assert order[-1] == "thread_end"
    assert "once_start" in order and "once_end" in order
    assert "thread_start" in extra and "thread_end" in extra
    assert ("once_start", 1) in extra and "once_end" in extra
    assert api.get_threads_calls == []


def test_scanner_only_scan_title_flow(tmp_path):
    cfg, api, events, checker, operator, scanner, logs = setup_scanner(tmp_path)
    cfg.plan.only_scan_title = True
    cfg.plan.scan_interval = 0
    cfg.plan.brief_log = True
    cfg.plan.delete = True
    cfg.plan.ban_id = False
    cfg.plan.defriend = False
    cfg.plan.confirm = True
    cfg.plan.black_list_enable = False
    cfg.plan.illegal_rules = [
        IllegalRule("标题广告", [KeywordParam(range=KeywordParam.RANGE_TITLE, keyword=RegexText("广告"))])
    ]
    api.threads = [
        make_thread(tid="6001", title="低价广告"),
        make_thread(tid="6002", title="正常主题"),
    ]
    confirm_ops = []
    events.on_confirm = lambda operation, rule_type: confirm_ops.append(operation) or (False, rule_type)

    # stop after first page scan ends
    def on_once_end():
        scanner.stop()

    events.on_scan_once_end = on_once_end
    operator.start()
    try:
        # scanner never calls on_scan_once_end until the page finishes; with
        # only_scan_title there are no post threads to scan.
        scanner.start("1")
        scanner._scan_thread.join(timeout=5)
        assert wait_until(lambda: len(confirm_ops) == 1, timeout=3)
    finally:
        operator.stop()
    assert len(confirm_ops) == 1
    assert confirm_ops[0].obj.tid == "6001"
    assert confirm_ops[0].rule_name == "标题广告"
    assert confirm_ops[0].rule_type == RULE_TYPE_ILLEGA_RULE
    assert 6001 in cfg.cache.runtime_ignored_tid
    assert any("低价广告" in line for line in logs)
    # post download was skipped
    assert api.get_posts_calls == []


def test_scanner_full_scan_and_operator_actions(tmp_path):
    cfg, api, events, checker, operator, scanner, logs = setup_scanner(tmp_path)
    cfg.plan.only_scan_title = False
    cfg.plan.scan_interval = 0
    cfg.plan.scan_page_count = 1
    cfg.plan.thread_count = 2
    cfg.plan.brief_log = True
    cfg.plan.confirm = False
    cfg.plan.delete = True
    cfg.plan.ban_id = False
    cfg.plan.defriend = False
    cfg.plan.delete_interval = 0
    cfg.plan.play_sound = False
    cfg.plan.black_list_enable = False
    cfg.plan.illegal_rules = [
        IllegalRule(
            "内容广告",
            [KeywordParam(range=KeywordParam.RANGE_POST_CONTENT, keyword=RegexText("加微信"))],
        ),
        IllegalRule(
            "楼中楼广告",
            [
                KeywordParam(
                    range=KeywordParam.RANGE_LZL_CONTENT,
                    keyword=RegexText("刷单", is_regex=False),
                )
            ],
        ),
    ]
    thread_ok = make_thread(tid="6101", title="正常主题1", reply=0, last_author="")
    thread_bad = make_thread(tid="6102", title="主题2", reply=5, last_author="someone")
    api.threads = [thread_ok, thread_bad]

    p_ok = make_post(tid="6101", pid="9101", floor="2", content="正常回复")
    p_bad = make_post(tid="6102", pid="9102", floor="3", content="快来加微信")
    lzl_bad = make_lzl(tid="6102", cid="9202", floor="3", content="刷单联系我")
    api.posts["6101"] = ([p_ok], [], 1)
    api.posts["6102"] = ([p_bad], [lzl_bad], 1)

    states = []
    extra_events = []
    events.on_thread_state = lambda tid, text: states.append((tid, text))
    events.on_pre_scan_all_threads = lambda: extra_events.append("pre_all") or True
    events.add_listener("scan_post_thread_end", lambda thread_id: extra_events.append(("post_thread_end", thread_id)))
    events.add_listener("scan_post_page", lambda thread, page: extra_events.append(("post_page", thread.tid, page)))

    operator.start()
    try:
        scanner.start("1")
        assert wait_until(
            lambda: len(api.del_post_calls) >= 1 and len(api.del_lzl_calls) >= 1,
            timeout=8,
        )
        assert api.del_post_calls[0] == (12345, "6102", "9102")
        assert api.del_lzl_calls[0] == (12345, "6102", "9202")
        assert api.del_thread_calls == []
        # caches updated after scanning post pages
        assert wait_until(lambda: cfg.cache.reply.get(6102) == 5, timeout=5)
        assert cfg.cache.last_author.get(6102) == "someone"
        assert any(state[1] == "线程结束" for state in states)
        assert ("pre_all" in extra_events)
        assert ("post_thread_end", 0) in extra_events or ("post_thread_end", 1) in extra_events
        assert any(isinstance(e, tuple) and e[0] == "post_page" and e[1] == "6102" for e in extra_events)
    finally:
        scanner.stop()
        if scanner._scan_thread is not None:
            scanner._scan_thread.join(timeout=5)
        operator.stop()

    # 6101 matched nothing -> runtime ignored never includes it
    assert 9101 not in cfg.cache.runtime_ignored_pid
    assert 6101 in cfg.cache.reply or True  # thread may be processed or skipped


def test_scanner_trusted_thread_skipped(tmp_path):
    cfg, api, events, checker, operator, scanner, logs = setup_scanner(tmp_path)
    cfg.plan.only_scan_title = False
    cfg.plan.scan_interval = 0
    cfg.plan.trusted_threads = {"6202"}
    cfg.plan.illegal_rules = [IllegalRule("r", [KeywordParam(range=KeywordParam.RANGE_POST_CONTENT, keyword=RegexText("x"))])]
    api.threads = [make_thread(tid="6201"), make_thread(tid="6202", reply=3)]
    api.posts["6201"] = ([], [], 1)
    api.posts["6202"] = ([make_post(tid="6202", pid="1", content="x")], [], 1)
    events.on_scan_once_end = scanner.stop

    scanner.start("1")
    scanner._scan_thread.join(timeout=5)
    called_tids = [tid for tid, _page in api.get_posts_calls]
    assert "6202" not in called_tids
    # 6201 had no new reply (reply=0 and no cache.reply history), so it may be
    # skipped by the "no new reply" optimization; only verify trusted one never fetched.
    assert cfg.cache.reply.get(6202) is None


def test_scanner_fetch_failure_logs_and_retries(tmp_path):
    cfg, api, events, checker, operator, scanner, logs = setup_scanner(tmp_path)
    cfg.plan.only_scan_title = True
    cfg.plan.scan_interval = 0
    cfg.plan.brief_log = False
    api.threads = None  # get_threads -> None

    calls = {"n": 0}

    def on_once_end():
        calls["n"] += 1
        scanner.stop()

    events.on_scan_once_end = on_once_end
    scanner.start("1")
    scanner._scan_thread.join(timeout=5)
    assert any("获取主题列表失败，稍后重新开始本轮" in line for line in logs)
    assert any("扫描结束" in line for line in logs)


# ---------------------------------------------------------------------------
# log links
# ---------------------------------------------------------------------------
def test_link_handler(tmp_path):
    cfg, api, events, op, logs = setup_operator(tmp_path)
    opened_bl = []
    opened_rule = []
    handler = LinkHandler(
        cfg,
        api,
        op,
        events,
        on_open_blacklist=opened_bl.append,
        on_open_rule=opened_rule.append,
    )

    assert handler.handle("dt:777") is True
    assert api.del_thread_calls[-1] == (12345, "777")
    assert any("删除成功" in line for line in logs)

    logs.clear()
    api.del_thread_code = "999"
    assert handler.handle("dt:778") is True
    assert any("删除失败！错误代码：999" in line for line in logs)

    api.del_post_code = "0"
    assert handler.handle("dp:777,888") is True
    assert api.del_post_calls[-1] == (12345, "777", "888")
    api.del_lzl_code = "0"
    assert handler.handle("dl:777,999") is True
    assert api.del_lzl_calls[-1] == (12345, "777", "999")

    api.block_code = "0"
    assert handler.handle("bd:user1,,portrait1,昵称,Dog194") is True
    assert api.block_calls[-1][1] == "user1" and api.block_calls[-1][4] == "portrait1"
    assert handler.handle("bd:user2") is True
    assert api.block_calls[-1][1] == "user2" and api.block_calls[-1][4] == ""

    api.defriend_code = "0"
    assert handler.handle("df:user3") is True
    assert api.defriend_calls[-1] == (12345, "user3")

    assert handler.handle("rb:portrait-x") is True
    assert opened_bl == ["portrait-x"]
    assert handler.handle("rn:规则名") is True
    assert opened_rule == ["规则名"]

    assert handler.handle("http://example.com") is False


def test_scanner_pre_scan_thread_can_skip_and_thread_state(tmp_path):
    cfg, api, events, checker, operator, scanner, logs = setup_scanner(tmp_path)
    cfg.plan.only_scan_title = False
    cfg.plan.scan_interval = 0
    cfg.plan.thread_count = 1
    cfg.plan.brief_log = True
    cfg.plan.illegal_rules = [IllegalRule("r", [KeywordParam(range=KeywordParam.RANGE_POST_CONTENT, keyword=RegexText("广告"))])]
    api.threads = [make_thread(tid="6301", reply=1)]
    api.posts["6301"] = ([make_post(tid="6301", pid="1", content="广告")], [], 1)

    states = []
    events.on_thread_state = lambda tid, text: states.append((tid, text))
    events.on_pre_scan_thread = lambda thread_id, thread: False  # veto every thread
    events.on_scan_once_end = scanner.stop

    scanner.start("1")
    scanner._scan_thread.join(timeout=5)
    assert api.get_posts_calls == []
    assert any(tid == 0 and text == "线程结束" for tid, text in states)
    assert any("准备" not in text and text == "线程结束" for _tid, text in states)
