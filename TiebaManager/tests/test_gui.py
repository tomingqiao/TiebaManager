"""Integration tests for MainWindow (offscreen Qt)."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from tieba_manager import VERSION
from tieba_manager.config.schema import GlobalConfig
from tieba_manager.models import (
    RULE_TYPE_IGNORE_POR,
    RULE_TYPE_IGNORE_TID,
    RULE_TYPE_ILLEGA_RULE,
    Operation,
    PostInfo,
    ThreadInfo,
)
from tieba_manager.ui import main_window as mw
from tieba_manager.ui.main_window import MainWindow
from tieba_manager.update import (
    UPDATE_FAILED_TO_GET_INFO,
    UPDATE_HAS_UPDATE,
    UPDATE_NEED_RESTART,
    UPDATE_NO_UPDATE,
    FileInfo,
)


def pump_until(qapp, predicate, timeout=3.0, interval=0.01):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if predicate():
            return True
        time.sleep(interval)
    qapp.processEvents()
    return bool(predicate())


def safe_update_check(silent=False):
    return UPDATE_NO_UPDATE, []


def patch_messages(monkeypatch):
    infos, errors, warns, asks = [], [], [], []
    monkeypatch.setattr(mw, "info", lambda parent, text: infos.append(text))
    monkeypatch.setattr(mw, "error", lambda parent, text: errors.append(text))
    monkeypatch.setattr(mw, "warn", lambda parent, text: warns.append(text))
    monkeypatch.setattr(mw, "ask_yes_no", lambda parent, text: asks.append(text) or False)
    return infos, errors, warns, asks


def test_create_application_name_and_version(qapp):
    from tieba_manager import VERSION
    from tieba_manager.app import create_application

    app = create_application(["tieba-manager-tests"])
    assert app.applicationName() == "贴吧管理器"
    assert app.applicationVersion() == VERSION


def test_main_window_startup_and_config_sync(core, qapp):
    cfg = core.cfg
    cfg.user_config.forum_name = "测试吧"
    cfg.global_config.scan_page = "2"

    win = MainWindow(core, update_check=safe_update_check)
    try:
        assert win.windowTitle() == f"贴吧管理器-{VERSION}"
        assert win.forum_name_edit.text() == "测试吧"
        assert win.page_edit.text() == "2"
        assert win.m_pageEdit is win.page_edit
        assert win.confirm_button.isEnabled() is True
        assert win.confirm_button.isDefault() is True
        assert win.start_button.isEnabled() is False
        assert win.stop_button.isEnabled() is False
        assert win.page_edit.isEnabled() is False
        assert win.explorer_button.isEnabled() is False
        assert win.page_edit.maximumWidth() == 50 or win.page_edit.width() == 50
        assert win.state_list.maximumHeight() == 70
        assert win.state_label.text() == "待机中"

        log_html = win.m_log.log_html
        assert "免费" in log_html
        assert "交流群" not in log_html
        assert "278662447" not in log_html

        # C++ OnInitDialog defaults applied after config load
        assert cfg.plan.black_list_enable is True
        assert cfg.plan.nick_name_interface is True
        assert cfg.plan.clawer_interface == 0
        # core started and hooks installed
        assert core._started is True
        assert core.events.on_confirm == win._on_confirm_hook
        assert core.events.on_log == win._on_log_hook
        assert core.events.on_state == win._on_state_hook
        assert core.events.on_check_d2f is not None
        # not confirmed yet -> timer skips maintenance
        assert core.is_forum_confirmed() is False

        # user switch notifies the window and refreshes the forum name edit
        assert cfg.create_user("alice") is True
        cfg.user_config.forum_name = "吧A"
        assert cfg.switch_user("[NULL]") is True
        assert win.forum_name_edit.text() == ""
        assert cfg.switch_user("alice") is True
        assert win.forum_name_edit.text() == "吧A"
        cfg.user_config.forum_name = "吧B"
        cfg.switch_user("[NULL]")
        assert win.forum_name_edit.text() == ""
    finally:
        win.close()
    assert win._disposed is True
    assert win.m_isClosing is True
    assert core._started is False


def test_main_window_first_run_opens_about(core, monkeypatch, qapp):
    infos, errors, warns, asks = patch_messages(monkeypatch)
    core.cfg.global_config.first_run = True

    shown = {"show": 0, "show_about": 0}

    class FakeSettings:
        def __init__(self, *args, **kwargs):
            self.about_page = SimpleNamespace()

        def show(self):
            shown["show"] += 1

        def raise_(self):
            pass

        def activateWindow(self):
            pass

        def show_about(self):
            shown["show_about"] += 1

    win = MainWindow(
        core,
        update_check=safe_update_check,
        settings_factory=lambda *a, **k: FakeSettings(),
    )
    try:
        assert "本软件免费" in infos[0]
        assert shown == {"show": 1, "show_about": 1}
        assert core.cfg.global_config.first_run is False
        assert GlobalConfig.load(core.paths.global_config).first_run is False
        assert win.m_settingDlg is not None
    finally:
        win.close()


def test_confirm_forum_success_cache_veto_and_errors(core, monkeypatch, qapp):
    infos, errors, warns, asks = patch_messages(monkeypatch)
    api = core.api
    calls = {"get_forum": 0, "bawu": 0, "tbs": 0, "apply_cookie": 0, "tbs_value": "tbs123"}

    def get_forum(name):
        calls["get_forum"] += 1
        if name == "测试吧":
            return {"fid": "12345", "fname": "测试吧"}
        return None

    def get_bawu_info(fid):
        calls["bawu"] += 1
        return {"fid": fid}

    def get_tbs():
        calls["tbs"] += 1
        return calls["tbs_value"], "1"

    monkeypatch.setattr(api, "get_forum", get_forum)
    monkeypatch.setattr(api, "get_bawu_info", get_bawu_info)
    monkeypatch.setattr(api, "has_bawu_power", lambda info: True)
    monkeypatch.setattr(api, "get_tbs", get_tbs)
    core.apply_cookie = lambda: calls.__setitem__("apply_cookie", calls["apply_cookie"] + 1)
    monkeypatch.setattr(core.operator, "get_forum_name", lambda: core.operator._forum_name)
    monkeypatch.setattr(core.operator, "get_forum_id", lambda: core.operator._forum_id)
    monkeypatch.setattr(core.operator, "get_user_name", lambda: core.operator._user_name)

    win = MainWindow(core, update_check=safe_update_check)
    calls["apply_cookie"] = 0  # MainWindow startup (core.start) applies the cookie once
    events = core.events
    pre_calls, post_calls = [], []
    allow = {"value": False}

    def on_pre(name):
        pre_calls.append(name)
        return allow["value"]

    events.add_listener("pre_set_tieba", on_pre)
    events.add_listener("post_set_tieba", post_calls.append)
    try:
        # empty forum name
        win.forum_name_edit.setText("")
        win.OnBnClickedButton1()
        assert errors[-1] == "请输入贴吧名！"

        # pre_set_tieba veto prevents any API call
        win.forum_name_edit.setText("测试吧")
        win.OnBnClickedButton1()
        assert pre_calls == ["测试吧"]
        assert calls["get_forum"] == 0
        assert win.confirm_button.isEnabled() is True
        assert win.forum_name_edit.isEnabled() is True
        assert post_calls == []

        allow["value"] = True
        win.OnBnClickedButton1()
        assert pre_calls == ["测试吧", "测试吧"]
        assert calls["get_forum"] == 1
        assert calls["bawu"] == 1
        assert calls["tbs"] == 1
        assert calls["apply_cookie"] == 1
        assert core.operator.get_forum_id() == "12345"
        assert core.operator.get_forum_name() == "测试吧"
        assert post_calls == ["测试吧"]
        assert errors == ["请输入贴吧名！"] and warns == []

        assert win.confirm_button.isEnabled() is False
        assert win.forum_name_edit.isEnabled() is False
        assert win.start_button.isEnabled() is True
        assert win.page_edit.isEnabled() is True
        assert win.explorer_button.isEnabled() is True
        assert win.state_label.text().startswith("待机中 ")
        assert "确认监控贴吧：" in win.m_log.log_html
        assert "使用账号：" in win.m_log.log_html
        assert core.is_forum_confirmed() is True
        assert win.cfg.user_config.forum_name == "测试吧"
        assert win.windowTitle() == (
            f"测试吧 - {core.operator.get_user_name()} - 贴吧管理器-{VERSION}"
        )

        cache = core.cfg.global_config.forum_cache
        assert len(cache) == 1
        assert (cache[0].forum_name, cache[0].forum_id) == ("测试吧", "12345")
        assert cache[0].cache_time > 0

        # second confirmation uses the cached forum entry (within 1 hour)
        win.OnBnClickedButton1()
        assert calls["get_forum"] == 1
        assert calls["tbs"] == 2
        assert "使用贴吧信息缓存：" in win.m_log.log_html
        assert post_calls == ["测试吧", "测试吧"]

        # forum cache update path when cache is stale -> fetch + update
        cache[0].cache_time = 0
        win.OnBnClickedButton1()
        assert calls["get_forum"] == 2
        assert "更新贴吧信息缓存：" in win.m_log.log_html
        assert cache[0].cache_time > 0
        assert len(cache) == 1
    finally:
        win.close()


def test_confirm_forum_failure_paths_and_no_power(core, monkeypatch, qapp):
    infos, errors, warns, asks = patch_messages(monkeypatch)
    api = core.api
    state = {"forum": None, "last_error": "", "fid": "", "tbs": ("tbs", "1"), "power": True}
    monkeypatch.setattr(api, "get_forum", lambda name: state["forum"])
    monkeypatch.setattr(api, "get_fid", lambda name: state["fid"])
    monkeypatch.setattr(api, "get_bawu_info", lambda fid: {"fid": fid})
    monkeypatch.setattr(api, "has_bawu_power", lambda info: state["power"])
    monkeypatch.setattr(api, "get_tbs", lambda: state["tbs"])
    core.apply_cookie = lambda: None

    win = MainWindow(core, update_check=safe_update_check)
    try:
        win.forum_name_edit.setText("不存在吧")

        # timeout
        state["last_error"] = "-65536"
        # TiebaApi.last_error is a property backed by thread-local; set directly
        api.last_error = "-65536"
        win.OnBnClickedButton1()
        assert errors[-1] == "连接超时..."
        assert win.confirm_button.isEnabled() is True
        assert win.forum_name_edit.isEnabled() is True
        assert win.state_label.text().startswith("待机中 ")

        # not found and API cannot resolve fid
        api.last_error = ""
        state["fid"] = ""
        win.OnBnClickedButton1()
        assert "贴吧不存在" in errors[-1]
        assert win.confirm_button.isEnabled() is True

        # API resolves fid but account is empty
        state["fid"] = "777"
        win.OnBnClickedButton1()
        assert errors[-1] == "当前账号 为空"
        assert win.confirm_button.isEnabled() is True

        # forum resolution succeeds but user has no moderator power -> warning only
        state["forum"] = {"fid": "888", "fname": "无权限吧"}
        state["power"] = False
        win.OnBnClickedButton1()
        assert warns == ["您不是吧主或小吧主或语音小编，无法删帖封号！"]
        assert win.start_button.isEnabled() is True
        assert win.explorer_button.isEnabled() is True
        assert core.operator.get_forum_id() == "888"

        # not logged in via cached path or tbs empty
        win._confirm_error_reset()
        win.forum_name_edit.setEnabled(True)
        win.forum_name_edit.setText("无权限吧")
        state["tbs"] = ("", "0")
        api.get_threads = lambda *a, **k: None
        # remove cache so API path is used
        core.cfg.global_config.forum_cache.clear()
        win.OnBnClickedButton1()
        assert errors[-1] == "获取口令号失败！"
        assert win.confirm_button.isEnabled() is True
    finally:
        win.close()


def test_start_stop_validation_and_dialog_factories(core, monkeypatch, qapp):
    infos, errors, warns, asks = patch_messages(monkeypatch)
    shown = []
    settings_objs = []
    explorer_objs = []
    plugin_objs = []

    class FakeBase:
        def __init__(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs
            self.shows = 0
            self.on_open_blacklist = None
            self.on_open_rule = None

        def show(self):
            self.shows += 1
            shown.append(self)

        def raise_(self):
            pass

        def activateWindow(self):
            pass

    def settings_factory(*args, **kwargs):
        obj = FakeBase(*args, **kwargs)
        obj.about_page = SimpleNamespace()
        settings_objs.append(obj)
        return obj

    def explorer_factory(*args, **kwargs):
        obj = FakeBase(*args, **kwargs)
        explorer_objs.append(obj)
        return obj

    def plugin_factory(*args, **kwargs):
        obj = FakeBase(*args, **kwargs)
        plugin_objs.append(obj)
        return obj

    core.plugin_manager = SimpleNamespace(name="pm")
    win = MainWindow(
        core,
        update_check=safe_update_check,
        settings_factory=settings_factory,
        explorer_factory=explorer_factory,
        plugin_factory=plugin_factory,
    )
    try:
        # empty rules -> error + open settings
        assert core.cfg.plan.illegal_rules == []
        win.OnBnClickedButton2()
        assert errors[-1] == "至少设置一个违规规则！"
        assert len(settings_objs) == 1
        sd = settings_objs[0]
        assert win.m_settingDlg is sd
        assert sd.shows == 1
        assert callable(sd.about_page.update_checker)
        # reopening returns same dialog
        assert win.open_settings() is sd
        assert sd.shows == 2

        # settings closed resets instance
        win._on_settings_closed()
        assert win.m_settingDlg is None
        assert win.open_settings() is not sd
        assert len(settings_objs) == 2

        # scan start validation + saved page spec
        from tieba_manager.core.rules import IllegalRule

        core.cfg.plan.illegal_rules = [IllegalRule("r")]
        scans, stops = [], []
        core.start_scan = lambda spec: scans.append(spec)
        core.stop_scan = lambda: stops.append(1)
        win.page_edit.setText("3-5")
        win.on_start_scan()
        assert scans == ["3-5"]
        assert win.page_edit.text() == "3-5"
        assert GlobalConfig.load(core.paths.global_config).scan_page == "3-5"
        assert core.cfg.global_config.scan_page == "3-5"

        win.page_edit.setText("5-2")
        win.on_start_scan()
        assert scans[-1] == "1" and win.page_edit.text() == "1"
        win.page_edit.setText("0")
        win.on_start_scan()
        assert scans[-1] == "1"
        win.page_edit.setText("abc")
        win.on_start_scan()
        assert scans[-1] == "1" and win.page_edit.text() == "1"

        win.on_stop_scan()
        assert stops == [1]

        # explorer factory
        ed = win.open_explorer()
        assert ed is explorer_objs[0]
        assert ed.args == (win, core)
        assert ed.kwargs["auto_load"] is False
        assert ed.kwargs["on_open_blacklist"] == win._open_blacklist_from_explorer
        assert ed.kwargs["on_open_rule"] == win._open_rule_page
        assert ed.shows == 1
        assert win.open_explorer() is ed and ed.shows == 2
        win._on_explorer_closed(ed)
        assert win.m_explorerDlg is None
        win._on_explorer_closed(ed)  # stale close is ignored

        # plugin factory
        pd = win.open_plugin()
        assert pd is plugin_objs[0]
        assert pd.args == (core.plugin_manager, win)
        assert pd.shows == 1
        assert win.open_plugin() is pd and pd.shows == 2
        win._on_plugin_closed(pd)
        assert win.m_pluginDlg is None
    finally:
        win.close()


def test_scan_ui_hooks_and_queue_labels(core, qapp):
    win = MainWindow(core, update_check=safe_update_check)
    try:
        plan = core.cfg.plan
        plan.brief_log = False
        plan.thread_count = 3
        plan.window_pro = False
        win.on_pro_win_check_change()
        assert win.m_StaticConQueneCount.isHidden() is True
        assert win.m_StaticOpeQueneCount.isHidden() is True
        plan.window_pro = True
        win.on_pro_win_check_change()
        assert win.m_StaticConQueneCount.isHidden() is False
        assert win.m_StaticOpeQueneCount.isHidden() is False
        win._set_confirm_queue_size(3)
        win._set_operate_queue_size("7")
        assert win.m_StaticConQueneCount.text() == "确认队列: 3"
        assert win.m_StaticOpeQueneCount.text() == "操作队列: 7"
        win._set_confirm_queue_size("bad")
        assert win.m_StaticConQueneCount.text() == "确认队列: bad"

        # start/stop buttons and state
        assert win._on_scan_thread_start_hook() is True
        assert win.start_button.isEnabled() is False
        assert win.stop_button.isEnabled() is True
        assert win.page_edit.isEnabled() is False
        win._on_scan_thread_end_hook()  # on GUI thread executes immediately
        assert win.start_button.isEnabled() is True
        assert win.stop_button.isEnabled() is False
        assert win.page_edit.isEnabled() is True
        assert win.state_label.text().startswith("待机中 ")

        assert win._on_scan_once_start_hook() is True
        assert win.state_label.text() == "扫描主题中"
        assert "本轮扫描开始，使用方案：" in win.m_log.log_html
        win._on_scan_once_end_hook()
        assert win.state_label.text().startswith("延时中 ")

        assert win._on_pre_scan_all_threads_hook() is True
        assert win.state_label.text() == "扫描帖子中"
        assert win.state_list.count() == 3
        win._on_thread_state_hook(1, "运行中")
        assert win.state_list.item(1).text() == "运行中"
        win._on_reset_thread_states_hook(2)
        assert win.state_list.count() == 2
        thread = ThreadInfo(tid="123", title="主题标题")
        assert win._on_pre_scan_thread_hook(0, thread) is True
        assert win.state_list.item(0).text() == "123 主题标题"
        assert win._on_scan_post_page_hook(0, thread, 4) is True
        assert win.state_list.item(0).text() == "123:4 主题标题"
        win._on_thread_state_hook(-5, "ignored")
        assert win.state_list.count() == 2
        win._on_scan_thread_state_clear_hook()
        assert win.state_list.count() == 0

        # _call_in_ui on GUI thread runs directly
        assert win._call_in_ui(lambda: 42, default=0) == 42
        assert win._post_ui(lambda: None) is None

        # play sound hook (patched to avoid audio device)
        sounds = []
        import tieba_manager.ui.main_window as mw_mod

        original = mw_mod.play_sound
        mw_mod.play_sound = sounds.append
        try:
            win._on_play_sound_hook("封号.wav")
            assert sounds == ["封号.wav"]
        finally:
            mw_mod.play_sound = original
    finally:
        win.close()


def test_thread_marshalling_confirm_and_log(core, qapp):
    runner_threads = []

    def runner(op, rule_type):
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QThread

        runner_threads.append(QThread.currentThread() is QApplication.instance().thread())
        return True, RULE_TYPE_IGNORE_TID

    win = MainWindow(core, update_check=safe_update_check, confirm_runner=runner)
    try:
        op = Operation(obj=ThreadInfo(tid="1"), rule_name="r", rule_type=RULE_TYPE_ILLEGA_RULE)
        # GUI thread direct call
        assert core.events.on_confirm(op, RULE_TYPE_ILLEGA_RULE) == (True, RULE_TYPE_IGNORE_TID)
        assert runner_threads == [True]

        # Worker thread call is marshalled to the GUI thread
        box = {}
        runner_threads.clear()

        def worker():
            box["confirm"] = win._on_confirm_hook(op, 3)
            core.events.log("来自后台线程的日志")

        t = threading.Thread(target=worker)
        t.start()
        assert pump_until(
            qapp,
            lambda: not t.is_alive() and "来自后台线程的日志" in win.m_log.log_html,
            timeout=5.0,
        )
        t.join(timeout=1.0)
        assert box["confirm"] == (True, RULE_TYPE_IGNORE_TID)
        assert runner_threads == [True]
        assert "来自后台线程的日志" in win.m_log.log_html

        # Closing state short-circuits blocking confirm without touching the runner
        win.m_isClosing = True
        assert win._on_confirm_hook(op, 5) == (False, 5)
        assert len(runner_threads) == 1
        win.m_isClosing = False
    finally:
        win.close()


def test_close_events_veto_autosave_and_destroy_once(core, monkeypatch, qapp):
    monkeypatch.setattr(mw, "info", lambda *a: None)
    monkeypatch.setattr(mw, "error", lambda *a: None)
    monkeypatch.setattr(mw, "warn", lambda *a: None)
    core.cfg.plan.auto_save_log = True
    events = core.events
    post_init, close_calls, destroy_calls = [], [], []
    allow_close = {"value": False}

    events.add_listener("main_dialog_post_init", lambda: post_init.append(1))
    # window fires post_init once during construction
    win = MainWindow(core, update_check=safe_update_check)
    try:
        assert post_init == [1]
        win._fire_main_dialog_post_init()
        assert post_init == [1]

        def on_close():
            close_calls.append(1)
            return allow_close["value"]

        events.add_listener("main_dialog_close", on_close)
        events.add_listener("main_dialog_destroy", lambda: destroy_calls.append(1))

        win.show()
        qapp.processEvents()
        # close vetoed
        assert win.close() is False
        assert win.m_isClosing is False
        assert win._disposed is False
        assert close_calls == [1] and destroy_calls == []
        import re

        plain_log = re.sub(r"<[^>]+>", "", win.m_log.log_html)
        assert "软件免费下载" in plain_log

        allow_close["value"] = True
        assert win.close() is True
        assert win.m_isClosing is True
        assert win._disposed is True
        assert close_calls == [1, 1]
        assert destroy_calls == [1]

        # auto saved log (HTML) exists
        log_dir = Path(core.paths.root) / "Log"
        files = list(log_dir.glob("*.html"))
        assert files, "auto-save log file was not created"
        content = files[0].read_text(encoding="utf-8")
        assert "免费" in content
        assert "交流群" not in content

        # closing again is accepted and does not fire destroy twice
        win.close()
        qapp.processEvents()
        assert destroy_calls == [1]
        assert post_init == [1]
    finally:
        if not win._disposed:
            allow_close["value"] = True
            win.close()


def test_update_info_title_and_auto_update_result(core, qapp):
    win = MainWindow(core, update_check=safe_update_check)
    try:
        core.operator.set_user("user1")
        core.operator._forum_name = "测试吧"
        core.operator._forum_id = "123"
        win.explorer_button.setEnabled(True)
        win.on_pro_win_check_change()
        assert core.cfg.plan.show_name is True
        assert win.windowTitle() == f"测试吧 - user1 - 贴吧管理器-{VERSION}"

        deps = [
            SimpleNamespace(name="libcurl.dll", version="8.1"),
            FileInfo(dir="", name="curl.exe", url="", md5="", version="8.2"),
            {"name": "7za.exe", "version": "23.0"},
        ]
        win.set_update_info("has_update", deps)
        assert win.m_hasUpdate == "-有新版本"
        assert (win.m_libcurlV, win.m_curlV, win.m_7zaV) == ("8.1", "8.2", "23.0")
        assert win.windowTitle() == f"测试吧 - user1 - 贴吧管理器-{VERSION}-有新版本"

        core.cfg.plan.show_name = False
        win.on_pro_win_check_change()
        assert win.windowTitle() == f"测试吧 - 贴吧管理器-{VERSION}-有新版本"
        core.cfg.user_config.plan = "方案A"
        win.on_pro_win_check_change()
        assert win.windowTitle() == f"方案A - 贴吧管理器-{VERSION}-有新版本"
        core.cfg.plan.show_name = True
        win.on_pro_win_check_change()
        assert win.windowTitle() == f"方案A - user1 - 贴吧管理器-{VERSION}-有新版本"
        core.cfg.user_config.plan = "默认"

        win.set_update_info("need_restart")
        assert win.m_hasUpdate == "-更新完毕，请重启"
        win.set_update_info("UPDATE_NO_UPDATE", deps)
        assert win.m_hasUpdate == ""
        win.set_update_info("failed", deps)
        assert win.m_hasUpdate == ""
        win.set_update_info("custom-suffix")
        assert win.m_hasUpdate == "custom-suffix"

        # _normalize_update_status aliases
        for value in ("has_update", "UPDATE_HAS_UPDATE", "-有新版本", "有新版本"):
            assert MainWindow._normalize_update_status(value) == UPDATE_HAS_UPDATE
        for value in ("need_restart", "UPDATE_NEED_RESTART", "-更新完毕，请重启", "更新完毕，请重启"):
            assert MainWindow._normalize_update_status(value) == UPDATE_NEED_RESTART
        for value in ("", None, "no_update", "UPDATE_NO_UPDATE", "none", "false"):
            assert MainWindow._normalize_update_status(value) == UPDATE_NO_UPDATE
        for value in ("failed", "failed_to_get_info", "UPDATE_FAILED_TO_GET_INFO", "error", "wat"):
            assert MainWindow._normalize_update_status(value) == UPDATE_FAILED_TO_GET_INFO

        # auto update results
        win._apply_auto_update_result(("UPDATE_HAS_UPDATE", []))
        assert win.m_hasUpdate == "-有新版本"
        assert win.state_label.text() == "待机中 有新版本"
        win._apply_auto_update_result((UPDATE_NO_UPDATE, []))
        assert win.m_hasUpdate == ""
        assert win.state_label.text().startswith("待机中 ")
        win._apply_auto_update_result((UPDATE_FAILED_TO_GET_INFO, []))
        assert win.m_hasUpdate == ""
        assert win.state_label.text() == "检查更新失败：获取文件信息失败，在设置里手动检查更新"
        win._apply_auto_update_result((UPDATE_NEED_RESTART, []))
        assert win.m_hasUpdate == "-更新完毕，请重启"
    finally:
        win.close()


def test_core_update_checker_and_chained_callback(core, qapp):
    chained = []
    core.update_info_callback = lambda status, deps: chained.append((status, deps))
    win = MainWindow(core, update_check=safe_update_check)
    try:
        deps = [FileInfo(dir="", name="libcurl.dll", url="", md5="", version="9.9")]
        win._update_check = lambda silent: (UPDATE_HAS_UPDATE, deps)
        assert core.update_checker(True) == ("has_update", deps)
        win._update_check = lambda silent: (UPDATE_NEED_RESTART, [])
        assert core.update_checker(False) == ("need_restart", [])
        win._update_check = lambda silent: (UPDATE_NO_UPDATE, [])
        assert core.update_checker(True) == ("", [])

        # _on_core_update_info posts to UI; called on GUI thread applies immediately
        win._on_core_update_info("has_update", deps)
        assert win.m_hasUpdate == "-有新版本"
        assert win.m_libcurlV == "9.9"
        assert chained == [("has_update", deps)]

        # exception in checker -> failed status
        def boom(silent):
            raise RuntimeError("network down")

        win._update_check = boom
        assert core.update_checker(True) == ("", [])
        assert win._raw_update_check(True) == (UPDATE_FAILED_TO_GET_INFO, [])
    finally:
        win.close()


def test_default_update_check_seams(core, monkeypatch, qapp):
    _, _, _, asks = patch_messages(monkeypatch)
    win = MainWindow(core, update_check=safe_update_check)
    try:
        # 0-arg checker
        monkeypatch.setattr(mw, "check_update", lambda: (UPDATE_NO_UPDATE, []))
        assert win._default_update_check(True) == (UPDATE_NO_UPDATE, [])

        # 1-arg checker
        seen = []

        def check1(silent):
            seen.append(silent)
            return (UPDATE_HAS_UPDATE, ["dep"])

        monkeypatch.setattr(mw, "check_update", check1)
        assert win._default_update_check(True) == (UPDATE_HAS_UPDATE, ["dep"])
        assert win._default_update_check(False) == (UPDATE_HAS_UPDATE, ["dep"])
        assert seen == [True, False]

        # 2-arg checker receiving ask callback for interactive checks
        seen.clear()

        def check2(silent, ask=None):
            seen.append((silent, ask))
            return (UPDATE_NEED_RESTART, [])

        monkeypatch.setattr(mw, "check_update", check2)
        assert win._default_update_check(False) == (UPDATE_NEED_RESTART, [])
        assert seen[0][0] is False and callable(seen[0][1])
        assert win._default_update_check(True) == (UPDATE_NEED_RESTART, [])
        assert seen[1][0] is True

        # ask callback marshals ask_yes_no (patched to False)
        assert win._ask_update_prompt("update?") is False
        assert asks == ["update?"]
    finally:
        win.close()


def test_auto_update_worker_posts_to_ui(core, qapp):
    deps = [FileInfo(dir="", name="curl.exe", url="", md5="", version="9.0")]
    calls = []

    def check(silent):
        calls.append(silent)
        return (UPDATE_HAS_UPDATE, deps)

    win = MainWindow(core, update_check=check)
    try:
        assert calls == []  # auto_update disabled in test fixture
        win._start_auto_update_thread()
        t = win._auto_update_thread
        assert t is not None
        assert pump_until(qapp, lambda: not t.is_alive() and win.m_hasUpdate == "-有新版本", timeout=5.0)
        t.join(timeout=1.0)
        assert calls == [False]
        assert win.m_stateStatic.text() == "待机中 有新版本"
        assert win.m_curlV == "9.0"
    finally:
        win.close()


def test_main_window_with_plugin_post_init_and_close_veto(core, monkeypatch, qapp):
    from tieba_manager.plugins import PluginManager

    plugin_dir = core.paths.plugin_dir
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "life.py").write_text(
        "from tieba_manager.plugins import PluginBase\n"
        "class Life(PluginBase):\n"
        "    def on_load(self, ctx):\n"
        "        self.ctx = ctx\n"
        "        c = ctx.core\n"
        "        c.__dict__['life_events'] = []\n"
        "        ctx.hook('main_dialog_post_init', lambda: c.life_events.append('post_init'))\n"
        "        ctx.hook('main_dialog_close', self.on_close)\n"
        "        ctx.hook('main_dialog_destroy', lambda: c.life_events.append('destroy'))\n"
        "        ctx.hook('post_set_tieba', lambda name: c.life_events.append(('set', name)))\n"
        "    def on_close(self):\n"
        "        self.ctx.core.life_events.append('close')\n"
        "        return self.ctx.core.__dict__.get('allow_close', False)\n"
        "PLUGIN = Life()\n",
        encoding="utf-8",
    )
    win = MainWindow(core, update_check=safe_update_check, fire_post_init=False)
    mgr = PluginManager(core, plugin_dir)
    try:
        assert mgr.load_all()[0].loaded
        win._fire_main_dialog_post_init()
        win._fire_main_dialog_post_init()
        assert core.life_events == ["post_init"]

        core.allow_close = False
        assert win.close() is False
        assert core.life_events == ["post_init", "close"]
        assert win._disposed is False

        core.allow_close = True
        assert win.close() is True
        assert core.life_events == ["post_init", "close", "close", "destroy"]
    finally:
        if not win._disposed:
            core.allow_close = True
            win.close()
        mgr.shutdown()


def test_frame_auto_verify_schedules_confirm(core, qapp):
    """auto_verify with a configured forum schedules OnBnClickedButton1."""
    core.cfg.plan.auto_verify = True
    core.cfg.plan.auto_scan = False
    core.cfg.user_config.forum_name = "自动吧"
    errors = []
    import tieba_manager.ui.main_window as mw_mod

    orig = mw_mod.error
    mw_mod.error = lambda parent, text: errors.append(text)
    win = None
    try:
        win = MainWindow(core, update_check=safe_update_check)
        # QTimer.singleShot(0) fires once the event loop is pumped
        pump_until(qapp, lambda: bool(errors), timeout=1.0)
        # API not mocked -> likely fails or times out; just ensure the click was scheduled and handled
        assert errors, "auto verify did not invoke the confirm handler"
    finally:
        mw_mod.error = orig
        if win is not None:
            win.close()


def test_no_group_advertisement_tips():
    from tieba_manager.ui.common import RANDOM_TIPS

    for tip in RANDOM_TIPS:
        assert "发布群" not in tip
        assert "977128054" not in tip
        assert "交流群" not in tip
        assert "278662447" not in tip
